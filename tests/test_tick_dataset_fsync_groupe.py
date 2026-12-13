"""Un lot partitionné force ses écritures sur le disque EN PARALLÈLE, avec la même garantie (12/12/2026).

Mesure du 12/12/2026 12:44, sur ce disque, 300 partitions : écrire sans forcer prend 0,1 s ; forcer
partition par partition (`os.fsync` en série) prend 1,1 à 2,6 s ; forcer 8 à la fois prend 0,4 à 0,5 s.
Le collecteur natif touche des centaines de partitions par lot ; ses fsync en série le rendaient trop lent
dès que le disque était chargé (4,3 millions de ticks jetés le 12/12 au matin).

Garanties INCHANGÉES, verrouillées ici :
- `append_batch` ne rend la main qu'une fois TOUTES les partitions du lot forcées sur le disque ;
- une partition est forcée sur le disque AVANT d'être fermée en morceau immuable ;
- l'index d'une partition n'est jamais réécrit avant que ses données le soient ;
- un écrivain seul (hors lot partitionné) force toujours chaque écriture tout de suite.
"""

from __future__ import annotations

import json
import os
import threading

from hl_observer.collection import tick_dataset as TD
from hl_observer.collection.partitioned_tick_dataset import PartitionedTickDatasetWriter
from hl_observer.collection.tick_dataset import TickDatasetWriter, TickEnvelope


def _enveloppe(instrument: str, ts: int, *, canal: str = "trades") -> TickEnvelope:
    return TickEnvelope(
        source_id="bybit_public_ws", channel=canal, instrument=instrument, event_kind="UPDATE",
        raw_payload={"ts": ts, "instrument": instrument}, exchange_ts_ms=ts, received_ts_ms=ts + 5,
        local_monotonic_ns=ts * 1_000, connection_id="c1", sequence=ts,
        provenance={"access": "read_only", "authenticated": False},
    )


def _espionner(monkeypatch, journal: list):
    vrai_fsync, vrai_remplacer = os.fsync, TD.remplacer_avec_reprises

    def fsync(fd):
        journal.append(("fsync", threading.get_ident()))
        return vrai_fsync(fd)

    def remplacer(source, cible, *a, **k):
        journal.append(("remplacer", str(cible)))
        return vrai_remplacer(source, cible, *a, **k)

    monkeypatch.setattr(TD.os, "fsync", fsync)
    monkeypatch.setattr(TD, "remplacer_avec_reprises", remplacer)


def test_un_lot_force_chaque_partition_une_fois_apres_toutes_les_ecritures(tmp_path, monkeypatch):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    ecrivain.append_batch([_enveloppe("AAA", 1)])                 # partitions créées hors de la mesure
    lot = [_enveloppe(f"C{i:02d}", 100 + j) for i in range(24) for j in range(3)]
    ecrivain.append_batch([_enveloppe(f"C{i:02d}", 50) for i in range(24)])
    journal: list = []
    _espionner(monkeypatch, journal)

    assert ecrivain.append_batch(lot) == len(lot)

    forcages = [e for e in journal if e[0] == "fsync"]
    assert len(forcages) == 24                                    # une fois par partition touchée, pas par ligne
    assert len({fil for _, fil in forcages}) > 1                  # en parallèle
    for i in range(24):
        chemin = next(tmp_path.glob(f"*/*/C{i:02d}/ticks.current.jsonl"))
        assert len(chemin.read_text(encoding="utf-8").splitlines()) == 4


def test_un_ecrivain_seul_force_chaque_ecriture_tout_de_suite(tmp_path, monkeypatch):
    ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000)
    journal: list = []
    _espionner(monkeypatch, journal)

    ecrivain.append_batch([_enveloppe("AAA", 1)])

    assert [e[0] for e in journal].count("fsync") == 1


def test_differe_l_index_n_est_jamais_reecrit_avant_les_donnees(tmp_path, monkeypatch):
    ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=10_000_000, flush_every=1)
    journal: list = []
    _espionner(monkeypatch, journal)
    ecrivain._fsync_differe = True

    ecrivain.append_batch([_enveloppe("AAA", 1)])                  # flush_every=1 : l'index est dû...
    assert [e[0] for e in journal] == []                           # ... mais reporté à la fin du lot
    ecrivain._ecrire_l_index_s_il_est_du()                         # fin du lot sans le forçage parallèle

    evenements = [e[0] for e in journal]
    assert "remplacer" in evenements
    assert evenements.index("fsync") < evenements.index("remplacer")


def test_differe_la_fermeture_en_morceau_force_d_abord_les_donnees(tmp_path, monkeypatch):
    ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks", rotate_bytes=1, flush_every=10**9)
    journal: list = []
    _espionner(monkeypatch, journal)
    ecrivain._fsync_differe = True

    ecrivain.append_batch([_enveloppe("AAA", 1)])                  # rotate_bytes=1 : fermeture immédiate

    evenements = [e[0] for e in journal]
    assert evenements and evenements[0] == "fsync"                 # avant le morceau .gz et son manifeste
    morceaux = list((tmp_path / "shards").glob("*.jsonl.gz"))
    assert len(morceaux) == 1


def test_apres_un_lot_les_ecrivains_reviennent_a_l_ecriture_immediate(tmp_path, monkeypatch):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    ecrivain.append_batch([_enveloppe("AAA", 1), _enveloppe("BBB", 2)])

    assert all(not w._fsync_differe and not w._fsync_en_attente for w in ecrivain._writers.values())


def test_les_octets_ecrits_sont_les_memes_qu_avant(tmp_path, monkeypatch):
    monkeypatch.setattr("hl_observer.collection.tick_dataset.time.time", lambda: 1_700_000_000)
    lot = [_enveloppe(f"C{i}", 10 + j) for i in range(5) for j in range(4)]
    ecrivain = PartitionedTickDatasetWriter(tmp_path / "lot", rotate_bytes=10_000_000)
    ecrivain.append_batch(lot)
    for i in range(5):
        seul = TickDatasetWriter(tmp_path / "seul" / f"C{i}", stream_name="ticks", rotate_bytes=10_000_000)
        seul.append_batch([e for e in lot if e.instrument == f"C{i}"])
        attendu = (tmp_path / "seul" / f"C{i}" / "ticks.current.jsonl").read_bytes()
        obtenu = next((tmp_path / "lot").glob(f"*/*/C{i}/ticks.current.jsonl")).read_bytes()
        assert obtenu == attendu
        assert [json.loads(x)["instrument"] for x in obtenu.decode().splitlines()] == [f"C{i}"] * 4


# ───────── 12/12/2026 13:20 : démarrage du natif, 1,17 M de ticks jetés en 9 min ─────────
# Chaque réécriture d'index relisait DEUX fois le dossier de morceaux (~18 000 fichiers par partition,
# 1 011 partitions) ; au démarrage, à froid, l'écrivain ne suivait plus. Une seule lecture, mêmes listes ;
# et les index dus en fin de lot se réécrivent en parallèle, toujours APRÈS le forçage des données.

def _listes_par_glob(ecrivain):
    """La relecture d'avant le 12/12, gardée ici comme référence exacte."""
    d, s = ecrivain.shards_directory, ecrivain.stream_name
    return ([p.name for p in sorted(d.glob(f"{s}.*.jsonl.gz"))],
            [p.name for p in sorted(d.glob(f"{s}.*.jsonl.gz.manifest.json"))])


def test_une_seule_lecture_du_dossier_donne_les_memes_listes(tmp_path):
    ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks")
    noms = ["ticks.1-2.10.jsonl.gz", "ticks.1-2.10.jsonl.gz.manifest.json", "ticks.3-4.9.jsonl.gz",
            "ticks.3-4.9.jsonl.gz.manifest.json", "ticks.5-6.8.jsonl.gz.tmp", "ticks.5-6.8.jsonl.gz.manifest.json.tmp",
            "autre.1-2.3.jsonl.gz", "ticks.jsonl.gz", "ticks..jsonl.gz", "TICKS.7-8.1.JSONL.GZ", "ticks.x.jsonl",
            "ticks.10-20.100.jsonl.gz", "ticks.2-3.11.jsonl.gz", "xticks.1.jsonl.gz", "ticks.9.jsonl.gz.manifest.json",
            "ticks.jsonl.gz.manifest.json", "ticks..jsonl.gz.manifest.json", "Ticks.4-5.6.jsonl.gz.Manifest.json"]
    for nom in noms:
        (ecrivain.shards_directory / nom).write_bytes(b"x")
    (ecrivain.shards_directory / "ticks.dossier.jsonl.gz").mkdir()
    ecrivain._cache_morceaux = None

    assert ecrivain._morceaux_immuables() == _listes_par_glob(ecrivain)


def test_le_dossier_n_est_lu_qu_une_fois_par_releve(tmp_path, monkeypatch):
    ecrivain = TickDatasetWriter(tmp_path, stream_name="ticks")
    (ecrivain.shards_directory / "ticks.1-2.3.jsonl.gz").write_bytes(b"x")
    lectures = []
    vrai = TD.os.scandir
    monkeypatch.setattr(TD.os, "scandir", lambda chemin: lectures.append(chemin) or vrai(chemin))
    ecrivain._cache_morceaux = None

    ecrivain._morceaux_immuables()

    assert len(lectures) == 1


def test_les_index_dus_en_fin_de_lot_se_reecrivent_en_parallele_apres_le_forcage(tmp_path, monkeypatch):
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000, flush_every=1)
    ecrivain.append_batch([_enveloppe(f"C{i:02d}", 1) for i in range(16)])
    journal: list = []
    _espionner(monkeypatch, journal)
    fils_des_index = set()
    vrai = TickDatasetWriter._write_manifest

    def index(self, *a, **k):
        fils_des_index.add(threading.get_ident())
        return vrai(self, *a, **k)

    monkeypatch.setattr(TickDatasetWriter, "_write_manifest", index)

    ecrivain.append_batch([_enveloppe(f"C{i:02d}", 2) for i in range(16)])

    evenements = [e[0] for e in journal]
    assert evenements.count("fsync") == 16 and evenements.count("remplacer") == 16
    assert max(i for i, e in enumerate(evenements) if e == "fsync") < evenements.index("remplacer")
    assert len(fils_des_index) > 1


def test_un_gros_lot_force_64_partitions_a_la_fois(tmp_path, monkeypatch):
    """12/12/2026 17:35 - mesure en direct sur l'enfant Bitget du collecteur natif : son ecrivain est occupe 86 %
    du temps, dont 55 % a ATTENDRE les forcages de fin de lot, faits 8 a la fois. Sur ce disque charge (passe du
    Certificateur), 250 forcages : 354 ms en mediane a 8 a la fois, 91 ms a 32, 70 ms a 64 (128 : pire cas
    degrade). Garantie inchangee : le lot ne rend la main qu'une fois TOUTES ses partitions forcees.

    Le forcage ne passe ici que si 64 forcages attendent ENSEMBLE ; a 8 a la fois, la barriere casse."""
    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    ecrivain.append_batch([_enveloppe(f"C{i:02d}", 1) for i in range(64)])      # partitions creees hors de la mesure
    barriere = threading.Barrier(64, timeout=5)
    vrai_fsync = os.fsync

    def fsync(fd):
        barriere.wait()
        return vrai_fsync(fd)

    monkeypatch.setattr(TD.os, "fsync", fsync)

    ecrivain.append_batch([_enveloppe(f"C{i:02d}", 2) for i in range(64)])

    assert not barriere.broken
    assert len(ecrivain._writers) == 64
    for partition in ecrivain._writers.values():
        assert len(partition.current_path.read_text(encoding="utf-8").splitlines()) == 2


def test_une_reconnexion_au_milieu_d_un_lot_force_toutes_les_partitions_ensemble(tmp_path, monkeypatch):
    """12/12/2026 17:40 - fin de session de l'enfant Bitget (17:33:45, sans rafraichissement d'univers) : lot de 7 613
    ticks bloque 44 s, 25 000 ticks jetes. A la fin de session, chaque partition recoit dans le MEME lot la fin de
    l'ancienne connexion puis le debut de la nouvelle ; la rotation qui separe les deux forcait alors la partition sur
    le disque SEULE, l'une apres l'autre (~250 forcages en serie sur un disque charge).

    Garantie inchangee : une partition est forcee AVANT d'etre fermee en morceau immuable ; un morceau ne melange
    jamais deux connexions ; l'ordre des ticks d'une partition est conserve. Le forcage ne passe ici que si 64
    forcages attendent ENSEMBLE ; un forcage en serie dans la rotation casse la barriere."""
    import gzip

    def tick(i: int, ts: int, connexion: str) -> TickEnvelope:
        e = _enveloppe(f"C{i:02d}", ts)
        e.connection_id = connexion
        return e

    ecrivain = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    ecrivain.append_batch([tick(i, 1, "ancienne") for i in range(64)])        # partitions creees hors de la mesure
    barriere = threading.Barrier(64, timeout=5)
    vrai_fsync = os.fsync

    def fsync(fd):
        barriere.wait()
        return vrai_fsync(fd)

    monkeypatch.setattr(TD.os, "fsync", fsync)
    lot = [tick(i, 2, "ancienne") for i in range(64)] + [tick(i, 3, "nouvelle") for i in range(64)]

    rendus = ecrivain.append_batch_records(lot)

    assert not barriere.broken
    assert [(r["instrument"], r["exchange_ts_ms"]) for r in rendus] == [(e.instrument, e.exchange_ts_ms) for e in lot]
    monkeypatch.setattr(TD.os, "fsync", vrai_fsync)
    for partition in ecrivain._writers.values():
        morceaux = sorted(partition.shards_directory.glob("ticks.*.jsonl.gz"))
        assert len(morceaux) == 1
        with gzip.open(morceaux[0], "rt", encoding="utf-8") as f:
            scelles = [json.loads(ligne) for ligne in f]
        assert [(r["exchange_ts_ms"], r["connection_id"]) for r in scelles] == [(1, "ancienne"), (2, "ancienne")]
        courant = [json.loads(ligne) for ligne in partition.current_path.read_text(encoding="utf-8").splitlines()]
        assert [(r["exchange_ts_ms"], r["connection_id"]) for r in courant] == [(3, "nouvelle")]


def _livre_okx(instrument: str, ts: int, seq: int, prec: int, *, connexion: str, instantane: bool = False) -> TickEnvelope:
    e = TickEnvelope(
        source_id="okx_public_ws", channel="l2Book", instrument=instrument,
        event_kind="SNAPSHOT" if instantane else "UPDATE",
        raw_payload={"ts": ts, "seq": seq, "instrument": instrument}, exchange_ts_ms=ts, received_ts_ms=ts + 5,
        local_monotonic_ns=ts * 1_000, connection_id=connexion, sequence=seq,
        provenance={"access": "read_only", "authenticated": False},
    )
    e.parsed_summary = {"prev_sequence": prec, "depth_curve_replay_ready": True, "bid_levels": 1, "ask_levels": 1}
    return e


def _lots_melanges() -> list[list[TickEnvelope]]:
    """Trois lots sur 24 partitions : carnets natifs (instantane, trou, re-ancrage, regression, doublon) et echanges,
    avec des reconnexions au milieu des lots. Construit a neuf a chaque appel (l'ecrivain annote les enveloppes)."""
    lots: list[list[TickEnvelope]] = [[], [], []]
    for i in range(12):
        nom = f"L{i:02d}"
        lots[0] += [_livre_okx(nom, 1000, 10, -1, connexion="a", instantane=True), _livre_okx(nom, 1001, 11, 10, connexion="a")]
        if i % 3 == 0:
            lots[0].append(_livre_okx(nom, 1002, 15, 13, connexion="a"))                       # trou authentifie
        lots[1] += [_livre_okx(nom, 1003, 12 if i % 3 else 16, 11 if i % 3 else 15, connexion="a")]
        if i % 2 == 0:                                                                          # reconnexion en plein lot
            lots[1] += [_livre_okx(nom, 1004, 30, -1, connexion="b", instantane=True), _livre_okx(nom, 1005, 31, 30, connexion="b")]
        lots[2] += [_livre_okx(nom, 1006, 9, 8, connexion="b" if i % 2 == 0 else "a")]          # regression
        lots[2] += [_livre_okx(nom, 1007, 40, -1, connexion="b" if i % 2 == 0 else "a", instantane=True)]
        lots[2] += [_livre_okx(nom, 1007, 40, -1, connexion="b" if i % 2 == 0 else "a", instantane=True)]  # doublon
    for i in range(12):
        nom = f"T{i:02d}"
        for n, ts in enumerate(range(2000, 2009)):
            e = _enveloppe(nom, ts)
            e.connection_id = "x" if n < 3 + i % 4 else "y"
            lots[n // 3].append(e)
    return lots


def _contenu(racine) -> dict:
    import gzip

    def propre(ligne: str) -> dict:
        r = json.loads(ligne)
        return {k: v for k, v in r.items() if "writ" not in k}

    contenu = {}
    for courant in sorted(racine.rglob("ticks.current.jsonl")):
        partition = courant.parent
        morceaux = sorted(partition.glob("shards/ticks.*.jsonl.gz"), key=lambda p: int(p.name.split(".")[2]))
        scelles = []
        for m in morceaux:
            with gzip.open(m, "rt", encoding="utf-8") as f:
                scelles.append([propre(ligne) for ligne in f])
        contenu[partition.relative_to(racine).as_posix()] = (
            scelles, [propre(ligne) for ligne in courant.read_text(encoding="utf-8").splitlines()])
    return contenu


def test_ecrire_les_partitions_en_parallele_donne_exactement_les_memes_fichiers(tmp_path, monkeypatch):
    """Garde : partitions traitees une par une (1 a la fois) ou 64 a la fois, memes morceaux scelles, memes fichiers
    courants, memes enregistrements rendus dans le meme ordre, memes marques DESYNC."""
    from hl_observer.collection import partitioned_tick_dataset as PTD

    resultats = []
    for largeur, dossier in ((1, tmp_path / "un_par_un"), (64, tmp_path / "en_parallele")):
        monkeypatch.setattr(PTD, "FSYNC_PARALLELES", largeur)
        ecrivain = PartitionedTickDatasetWriter(dossier, rotate_bytes=10_000_000)
        rendus = [[{k: v for k, v in r.items() if "writ" not in k} for r in ecrivain.append_batch_records(lot)]
                  for lot in _lots_melanges()]
        resultats.append((rendus, _contenu(dossier)))

    assert resultats[0] == resultats[1]
    rendus, contenu = resultats[0]
    assert len(contenu) == 24 and sum(len(r) for r in rendus) > 0
    assert any(r["parsed_summary"].get("quality") == "DESYNC" for lot in rendus for r in lot)
    assert any(len(scelles) >= 2 for scelles, _courant in contenu.values())
