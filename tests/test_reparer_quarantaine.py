"""Réparation de la quarantaine (23/11/2026) : ne casser rien, ne jeter aucune donnée viable, ne rien doubler.

Verrouille :
- une ligne écartée par une ANCIENNE règle, acceptée aujourd'hui et absente du coffre, entre UNE fois (même si
  deux lots l'ont mise en quarantaine), marquée ``repare_depuis_quarantaine`` ;
- une ligne déjà au coffre n'est jamais redéposée ; une ligne encore refusée reste en quarantaine ;
- une réception antérieure à la bourse (au-delà de 5 s) n'est jamais « réparée » ;
- ``--plan`` n'écrit rien ; les fichiers de quarantaine ne sont jamais modifiés.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import reparer_quarantaine as RQ  # noqa: E402

NOW = 1_795_000_000_000


def _trade(tid: int, ex: int, recu: int | None = None) -> dict:
    return {"schema_version": "hypersmart.copy_vault_trades.v1", "coin": "ZEC", "exchange_ts_ms": ex,
            "received_at_ms": ex + 108 if recu is None else recu, "price": 954.39, "size": 0.02,
            "aggressor_side": "BUY", "hash": f"0x{tid:04x}", "tid": tid, "source": "HYPERLIQUID_TRADES_WS"}


def _quarantaine(root: Path, lot: str, lignes: list[dict]) -> Path:
    f = root / RQ.QUARANTAINE / lot / "trades_marche__copy_vault_trades_lane.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    return f


def _coffre(root: Path, lignes: list[dict]) -> None:
    rel = "runtime/coffre_certifie/local/shards/trades_marche/lot__copy_vault_trades_lane.jsonl.gz"
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as g:
        g.writelines(json.dumps(x) + "\n" for x in lignes)
    (root / RQ.INDEX).write_text(json.dumps({"shards": [{
        "famille": "trades_marche", "shard": rel, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        "deposes": len(lignes), "ts_min_ms": NOW - 3_600_000, "ts_max_ms": NOW, "coins": ["ZEC"]}]}), encoding="utf-8")


def _deposes(root: Path) -> list[dict]:
    idx = json.loads((root / RQ.INDEX).read_text(encoding="utf-8"))
    out = []
    for s in idx["shards"]:
        with gzip.open(root / s["shard"], "rt", encoding="utf-8") as g:
            out += [json.loads(x) for x in g]
    return out


def _certificateur(root: Path) -> None:
    """Ce que fait l'ÉTAPE de scellement du Certificateur pour les rubans versés (5/12/2026, Florent : « tout doit
    passer par certificateur » : la réparation ne scelle plus elle-même, elle prépare ; le Certificateur scelle)."""
    import subprocess

    noms = sorted(x.name for x in (root / RQ.HISTOIRE).glob("*.jsonl.gz"))
    if noms:
        cmd = [sys.executable, str(RACINE / "tools" / "sceller_coffre_local.py"), "--root", str(root)]
        for n in noms:
            cmd += ["--nom", n]
        assert subprocess.run(cmd, stdin=subprocess.DEVNULL, check=False).returncode == 0


def test_repare_une_fois_ce_qui_manque_et_ne_touche_ni_au_coffre_ni_a_la_quarantaine(tmp_path):
    deja = _trade(1, NOW - 60_000)
    manque = _trade(2, NOW - 50_000)
    refuse = {**_trade(3, NOW - 40_000), "price": -1}
    triche = _trade(4, NOW - 30_000, recu=NOW - 90_000)                       # reçu 60 s AVANT la bourse
    q1 = _quarantaine(tmp_path, "20261113T000000Z_a", [{"raison": "timestamp_futur", "record": r}
                                                        for r in (deja, manque, refuse, triche)])
    q2 = _quarantaine(tmp_path, "20261114T000000Z_b", [{"raison": "timestamp_futur", "record": manque}])
    avant = (q1.read_bytes(), q2.read_bytes())
    _coffre(tmp_path, [{**deja, "tier": "LOCAL"}])

    assert RQ.main(["--racine", str(tmp_path), "--plan", "--now-ms", str(NOW)]) == 0
    assert not list((tmp_path / RQ.HISTOIRE).glob("*.jsonl.gz")) and len(_deposes(tmp_path)) == 1   # plan : rien
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    _certificateur(tmp_path)
    deposes = _deposes(tmp_path)
    repares = [x for x in deposes if x.get("repare_depuis_quarantaine")]
    assert [x["tid"] for x in repares] == [2]                                  # une seule fois, malgré deux lots
    rubans = list((tmp_path / RQ.HISTOIRE).glob("*.jsonl.gz"))
    assert len(rubans) == 1 and sum(1 for _ in gzip.open(rubans[0], "rt", encoding="utf-8")) == 1  # pas même en transit
    assert repares[0]["repare_depuis_quarantaine"]["raison_initiale"] == "timestamp_futur"
    assert sorted(x["tid"] for x in deposes) == [1, 2]                        # le déjà-là n'est pas doublé
    assert (q1.read_bytes(), q2.read_bytes()) == avant                         # quarantaine intacte
    bilan = json.loads((tmp_path / RQ.RAPPORT).read_text(encoding="utf-8"))["passages"][-1]["bilan"]
    assert bilan["reception_avant_la_bourse"] == 1 and bilan["toujours_refusee:px_invalide"] == 1
    assert bilan["deja_au_coffre:trades_marche"] == 1 and bilan["doublon_dans_la_quarantaine"] == 1


def test_un_enregistrement_a_checksum_est_repare_sans_etre_modifie_et_une_rotation_garde_son_nom(tmp_path):
    """23/11/2026, deux défauts vus en réel : (1) une étiquette ajoutée cassait le checksum des flux de microstructure
    (550 227 lignes remises en quarantaine) ; (2) une source déjà tournée (``bbo_tape_<chiffres>``) donnait un ruban
    au nom que le certificateur ne reconnaissait pas (3,86 M lignes BBO non versées)."""
    import hashlib as H

    micro = {"flux": "bbo", "coin": "ETH", "ts_ex": NOW - 50_000, "bid": 2016.3, "bid_sz": 3.5, "bid_n": 4,
             "ask": 2016.4, "ask_sz": 2.9, "ask_n": 5, "ts_wall_ms": NOW - 49_900, "ts_mono_ns": 1, "seq": 1,
             "gap": None, "schema_version": 2, "source": "hl_ws_public", "read_only": True, "real_execution": False}
    micro["checksum"] = H.sha256(json.dumps(micro, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    bbo = {"venue": "HL", "coin": "BTC", "mid": 76049.5, "bid": 76049.0, "ask": 76050.0, "bid_sz": 4.9, "ask_sz": 4.2,
           "ts_wall_ms": NOW - 40_000, "recv_wall_ts_ms": NOW - 40_000, "connection_id": "hl-1", "sequence": 1,
           "event_id": "e1", "recu_ns": 1}
    q = tmp_path / RQ.QUARANTAINE / "20261108T000000Z_a"
    q.mkdir(parents=True)
    (q / "micro_bbo__micro_bbo.jsonl").write_text(json.dumps({"raison": "timestamp_futur", "record": micro}) + "\n",
                                                  encoding="utf-8")
    (q / "bbo__bbo_tape_1793153839884838400.jsonl").write_text(
        json.dumps({"raison": "px_invalide", "record": bbo}) + "\n", encoding="utf-8")
    _coffre(tmp_path, [])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    _certificateur(tmp_path)
    deposes = _deposes(tmp_path)
    micros = [x for x in deposes if x.get("flux") == "bbo"]
    assert len(micros) == 1 and micros[0]["checksum"] == micro["checksum"]         # entré, checksum intact
    assert "repare_depuis_quarantaine" not in micros[0]
    assert any(x.get("venue") == "HL" and x.get("repare_depuis_quarantaine") for x in deposes)  # la rotation aussi


def test_un_second_passage_ne_repare_plus_rien(tmp_path):
    _quarantaine(tmp_path, "20261113T000000Z_a", [{"raison": "timestamp_futur", "record": _trade(2, NOW - 50_000)}])
    _coffre(tmp_path, [])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    _certificateur(tmp_path)
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    _certificateur(tmp_path)
    assert [x["tid"] for x in _deposes(tmp_path)] == [2]


def test_la_reparation_ne_scelle_jamais_elle_meme(tmp_path, monkeypatch):
    """5/12/2026, Florent : « tout doit passer par certificateur ». La réparation verse dans runtime/history ; c'est
    l'étape de scellement du Certificateur, dans le même passage, qui dépose au coffre."""
    import subprocess

    import pytest

    _quarantaine(tmp_path, "20261113T000000Z_a", [{"raison": "timestamp_futur", "record": _trade(2, NOW - 50_000)}])
    _coffre(tmp_path, [])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("la réparation a lancé un scellement"))
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert len(list((tmp_path / RQ.HISTOIRE).glob("*.jsonl.gz"))) == 1 and _deposes(tmp_path) == []


def test_deux_passages_avant_le_certificateur_ne_versent_qu_une_fois(tmp_path, monkeypatch):
    """Si le scellement n'a pas eu lieu entre deux réparations (fenêtre fermée, panne), la seconde ne reverse pas ce
    qui attend déjà le Certificateur dans runtime/history : jamais une ligne en double, même en transit."""
    _quarantaine(tmp_path, "20261113T000000Z_a", [{"raison": "timestamp_futur", "record": _trade(2, NOW - 50_000)}])
    _coffre(tmp_path, [])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    plus_tard = RQ.time.time() + 3600.0                     # un autre passage : un autre nom de ruban
    monkeypatch.setattr(RQ.time, "time", lambda: plus_tard)
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    rubans = list((tmp_path / RQ.HISTOIRE).glob("*.jsonl.gz"))
    lignes = 0
    for r in rubans:
        with gzip.open(r, "rt", encoding="utf-8") as g:
            lignes += sum(1 for _ in g)
    assert lignes == 1
    _certificateur(tmp_path)
    assert [x["tid"] for x in _deposes(tmp_path)] == [2]


def test_une_quarantaine_inchangee_sans_rien_a_verser_n_est_pas_relue(tmp_path, monkeypatch):
    """6/12/2026 (« Améliore la vitesse […] toutes les étapes ») : 7 millions de lignes relues à chaque passage pour
    ne rien verser. Même quarantaine, mêmes règles, et le passage précédent n'avait plus rien à verser : rien à relire.
    Une quarantaine qui change est relue."""
    import pytest

    deja = _trade(1, NOW - 60_000)
    _quarantaine(tmp_path, "20261113T000000Z_a", [{"raison": "timestamp_futur", "record": deja}])
    _coffre(tmp_path, [{**deja, "tier": "LOCAL"}])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0          # rien à verser
    monkeypatch.setattr(RQ, "candidats", lambda *a, **k: pytest.fail("quarantaine relue alors que rien n'a changé"))
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    monkeypatch.undo()
    _quarantaine(tmp_path, "20261114T000000Z_b", [{"raison": "timestamp_futur", "record": _trade(2, NOW - 50_000)}])
    vus = []
    vrai = RQ.candidats
    monkeypatch.setattr(RQ, "candidats", lambda *a, **k: (vus.append(1), vrai(*a, **k))[1])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert vus == [1], "un nouveau lot de quarantaine est relu"


def test_une_ligne_etiquetee_par_une_ancienne_reparation_est_rendue_exacte_par_son_checksum(tmp_path):
    """6/12/2026 (Florent : « Le certificateur doit réparer ce qu'il y a dans quarantaine ») : ~550 000 lignes BBO de
    microstructure portaient l'étiquette `repare_depuis_quarantaine` ajoutée par une ancienne version, qui cassait
    leur checksum. Mesuré : 300/300 redeviennent EXACTES sans cette seule clé. Rendue telle quelle (le checksum le
    prouve) ; une ligne dont le checksum reste faux sans l'étiquette n'est PAS réparée."""
    import hashlib as H

    def somme(r):
        return H.sha256(json.dumps(r, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]

    micro = {"flux": "bbo", "coin": "ETH", "ts_ex": NOW - 50_000, "bid": 2016.3, "bid_sz": 3.5, "bid_n": 4,
             "ask": 2016.4, "ask_sz": 2.9, "ask_n": 5, "ts_wall_ms": NOW - 49_900, "ts_mono_ns": 1, "seq": 1,
             "gap": None, "schema_version": 2, "source": "hl_ws_public", "read_only": True, "real_execution": False}
    micro["checksum"] = somme(micro)
    etiquetee = {**micro, "repare_depuis_quarantaine": {"lot": "x", "raison_initiale": "timestamp_futur"}}
    fausse = {**etiquetee, "bid": 9999.0}                     # checksum faux même sans l'étiquette
    q = tmp_path / RQ.QUARANTAINE / "20261123T171100Z_a"
    q.mkdir(parents=True)
    (q / "micro_bbo__micro_bbo.jsonl").write_text(
        json.dumps({"raison": "checksum_invalide", "record": etiquetee}) + "\n"
        + json.dumps({"raison": "checksum_invalide", "record": fausse}) + "\n", encoding="utf-8")
    _coffre(tmp_path, [])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    _certificateur(tmp_path)
    micros = [x for x in _deposes(tmp_path) if x.get("flux") == "bbo"]
    assert len(micros) == 1, "la ligne réparée seulement ; celle au checksum faux reste en quarantaine"
    assert "repare_depuis_quarantaine" not in micros[0] and micros[0]["checksum"] == micro["checksum"]
    assert all(micros[0][k] == v for k, v in micro.items()), "chaque champ d'origine intact"


def test_seuls_les_morceaux_des_jours_de_la_quarantaine_sont_relus(tmp_path):
    """7/12/2026 (Florent : « certification aussi » ultra rapide, « sans casser les données ») — mesuré dans la passe
    du 7/12 : la réparation relisait TOUS les morceaux d'une famille entre la plus ancienne et la plus récente ligne de
    quarantaine (bbo : 4 752 morceaux, 38 Go) alors que ses lignes tiennent sur 4 jours. Une ligne du coffre de même
    identité est à ± 1 jour de la ligne de quarantaine (même règle qu'avant) : seuls les morceaux qui recouvrent ces
    jours (± 1 jour) peuvent la contenir. Un morceau d'un autre jour n'est plus ouvert ; le résultat est le même."""
    from collections import Counter

    C, J, famille = RQ.C, RQ.JOUR, "trades_marche"
    present, absent = _trade(1, NOW - 40 * J), _trade(2, NOW)

    def morceau(nom: str, lignes: list[dict], debut: int, fin: int, *, ecrit: bool = True) -> dict:
        rel = f"runtime/coffre_certifie/local/shards/{famille}/{nom}.jsonl.gz"
        if ecrit:
            p = tmp_path / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(p, "wt", encoding="utf-8") as g:
                g.writelines(json.dumps(x) + "\n" for x in lignes)
        return {"famille": famille, "shard": rel, "ts_min_ms": debut, "ts_max_ms": fin}

    index = {"shards": [morceau("jour_moins_40", [present], NOW - 40 * J - 3_600_000, NOW - 40 * J + 3_600_000),
                        morceau("jour_moins_20", [], NOW - 20 * J, NOW - 20 * J + 3_600_000, ecrit=False),
                        morceau("aujourd_hui", [], NOW - 3_600_000, NOW)]}
    (tmp_path / RQ.INDEX).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / RQ.INDEX).write_text(json.dumps(index), encoding="utf-8")
    par = {famille: {RQ._empreinte(C.identite(x, famille)): (x["exchange_ts_ms"], "lane") for x in (present, absent)}}
    bilan: Counter = Counter()
    RQ.retirer_ce_que_le_coffre_a(tmp_path, par, bilan)
    assert list(par[famille].values()) == [(NOW, "lane")], "même résultat : la ligne déjà au coffre est retirée"
    assert bilan[f"shard_illisible:{famille}"] == 0, "le morceau d'un jour sans quarantaine n'est jamais ouvert"
    assert bilan[f"shards_lus:{famille}"] == 2


def test_une_amelioration_du_scelleur_sans_rapport_ne_fait_pas_tout_relire(tmp_path, monkeypatch):
    """8/12/2026 — mesuré : l'étape quarantaine (1 h 19, 0 ligne à verser) était refaite à chaque passe parce que son
    empreinte d'entrée prenait le fichier ENTIER du scelleur, modifié à chaque amélioration. Elle ne dépend que de deux
    fonctions du scelleur (`_ts_primaire`, `_tronc`) : une modification ailleurs ne fait plus tout relire ; une
    modification de ces fonctions, si."""
    import shutil

    import pytest
    import sceller_coffre_local as S

    deja = _trade(1, NOW - 60_000)
    _quarantaine(tmp_path, "20261113T000000Z_a", [{"raison": "timestamp_futur", "record": deja}])
    _coffre(tmp_path, [{**deja, "tier": "LOCAL"}])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0          # rien à verser
    copie = tmp_path / "sceller_coffre_local.py"
    shutil.copyfile(S.__file__, copie)
    with copie.open("a", encoding="utf-8") as f:
        f.write("\n# amélioration sans rapport avec la quarantaine\n")
    monkeypatch.setattr(S, "__file__", str(copie))
    monkeypatch.setattr(RQ, "candidats", lambda *a, **k: pytest.fail("tout relu pour une modification sans rapport"))
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    monkeypatch.undo()

    def autre_horloge(record, famille):
        return record.get("received_at_ms")

    monkeypatch.setattr(S, "_ts_primaire", autre_horloge)
    vus = []
    vrai = RQ.candidats
    monkeypatch.setattr(RQ, "candidats", lambda *a, **k: (vus.append(1), vrai(*a, **k))[1])
    assert RQ.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert vus == [1], "l'horloge qui date une ligne a changé : la quarantaine est relue"


def test_la_relecture_de_la_quarantaine_dit_ou_elle_en_est_au_moins_chaque_minute(tmp_path, monkeypatch, capsys):
    """10/12/2026 — « Aucun écran ne doit bug » : la relecture de la quarantaine a duré 47 min SANS UNE LIGNE, l'écran du
    Certificateur semblait figé. Elle dit désormais où elle en est, au plus toutes les 60 s (horloge simulée ici)."""
    for k in range(3):
        _quarantaine(tmp_path, f"lot{k}", [{"record": _trade(100 * k + i, NOW - 60_000 * (i + 1)), "raison": "x"}
                                           for i in range(5)])
    horloge = iter(range(0, 10_000, 31))                 # chaque appel avance de 31 s
    monkeypatch.setattr(RQ.time, "monotonic", lambda: float(next(horloge)))
    par, bilan = RQ.candidats(tmp_path, None, NOW)
    sortie = capsys.readouterr().out
    lignes = [x for x in sortie.splitlines() if "quarantaine relue" in x]
    assert bilan["lues"] == 15 and len(lignes) >= 3, sortie
    assert "ligne(s)" in lignes[-1] and "acceptée(s)" in lignes[-1] and lignes[-1].endswith("fichier(s) 3/3")
    assert "fichier(s) 1/3" in lignes[0], "le compte des fichiers avance"
