"""9/12/2026 — Florent : « il ne doit plus rester aucune erreur dans le coffre fort ». 264 687 morceaux du magasin de
ticks (Bybit 261 438, Bitget 2 726, Gate 523 ; 3,08 Go) étaient refusés ``PAYLOAD_INVALID`` : une ligne à
``received_ts_ms`` = 0 fait rejeter TOUT le morceau, ses lignes valides comprises.

Cause : ``envelope_from_snapshot`` (``tools/collecter_native_venues.py``) date l'enregistrement normalisé avec l'heure du
CARNET ; quand le carnet se désynchronise, ``_desync`` remet cette heure à 0 et l'enregistrement « carnet
désynchronisé » part avec 0. Le message qui l'a déclenché porte pourtant sa vraie heure de réception
(``raw_payload._alina_transport.receive_wall_ts_ms``).

Mesuré en lecture seule (1 923 morceaux tirés au hasard sur les 3 plateformes, 1 923 sur 1 923) : empreinte SHA-256 et
taille conformes ; chaque ligne à heure nulle est un état DESYNC/UNMEASURABLE SANS carnet, avec l'heure du message ; le
manifeste décrit exactement les D dernières lignes (D = toutes, ou moins après une relance de l'écrivain).

(1) le collecteur date l'état désynchronisé avec l'heure du message qui l'a déclenché ;
(2) le vérificateur accepte EXACTEMENT ce schéma — heure du message, compte et bornes MESURÉS, marque visible,
    manifeste jamais réécrit ; tout autre écart reste refusé.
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

import verifier_store_ticks as V  # noqa: E402

HEURE_MESSAGE = 1_795_586_204_422


def _reel(recu: int) -> dict:
    return {"schema_version": V.TICK_RECORD_SCHEMA, "channel": "native_market", "received_ts_ms": recu,
            "parsed_summary": {"quality": "EXPLOITABLE", "bids": [[1.0, 2.0]], "asks": [[1.1, 2.0]]}}


def _desync(heure=HEURE_MESSAGE, *, qualite="DESYNC", bids=(), canal="native_market", recu=0,
            brut_en_texte=True) -> dict:
    brut = {"_alina_transport": {"receive_wall_ts_ms": heure}, "topic": "orderbook.50.XUSDT"}
    if heure is None:
        brut = {"topic": "orderbook.50.XUSDT"}
    return {"schema_version": V.TICK_RECORD_SCHEMA, "channel": canal, "received_ts_ms": recu,
            "raw_payload": json.dumps(brut) if brut_en_texte else brut,
            "parsed_summary": {"quality": qualite, "reason": "DELTA_BEFORE_SNAPSHOT", "bids": list(bids), "asks": [],
                               "receive_ts_ms": 0}}


def _morceau(dossier: Path, lignes: list[dict], *, compte: int | None = None, premier: int | None = None,
             dernier: int | None = None) -> Path:
    """Manifeste écrit comme l'écrivain : sur les ``compte`` DERNIÈRES lignes, heures brutes (0 compris)."""
    chemin = dossier / "ticks.0-0.001.jsonl.gz"
    chemin.write_bytes(gzip.compress("".join(json.dumps(x) + "\n" for x in lignes).encode("utf-8")))
    compte = len(lignes) if compte is None else compte
    queue = [x["received_ts_ms"] for x in lignes[len(lignes) - compte:]]
    chemin.with_name(chemin.name + ".manifest.json").write_text(json.dumps({
        "bytes": chemin.stat().st_size, "event_count": compte, "file_name": chemin.name,
        "first_received_ts_ms": min(queue) if premier is None else premier,
        "last_received_ts_ms": max(queue) if dernier is None else dernier,
        "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(), "schema_version": "alina.tick_shard_manifest.v2",
        "stream_name": "ticks", "read_only": True, "real_execution": False}), encoding="utf-8")
    return chemin


def test_les_regles_changent_donc_les_verdicts_invalides_sont_relus() -> None:
    assert V.REGLES_VERIFICATION != "2026-12-08.2"


def test_un_etat_desynchronise_sans_heure_est_date_par_son_message(tmp_path: Path) -> None:
    morceau = _morceau(tmp_path, [_reel(HEURE_MESSAGE - 5_000), _desync(), _reel(HEURE_MESSAGE + 3_000)])
    avant = morceau.with_name(morceau.name + ".manifest.json").read_bytes()
    statut, infos = V.verifier_shard(morceau)
    assert statut == V.OK, infos
    assert infos["integrite_sha256"] == "OK"
    assert (infos["evenements"], infos["premier_ms"], infos["dernier_ms"]) == (
        3, HEURE_MESSAGE - 5_000, HEURE_MESSAGE + 3_000), "compte et bornes MESURÉS (heure du message)"
    assert V.DESYNC_HEURE_DU_MESSAGE in infos["metadata_issues"], "la correction reste visible"
    assert V.MANIFESTE_SOUS_COMPTE not in infos["metadata_issues"]
    assert morceau.with_name(morceau.name + ".manifest.json").read_bytes() == avant, "manifeste jamais réécrit"


def test_un_morceau_fait_seulement_d_etats_desynchronises_est_accepte(tmp_path: Path) -> None:
    morceau = _morceau(tmp_path, [_desync(HEURE_MESSAGE), _desync(HEURE_MESSAGE + 7, brut_en_texte=False)])
    statut, infos = V.verifier_shard(morceau)
    assert statut == V.OK, infos
    assert (infos["premier_ms"], infos["dernier_ms"]) == (HEURE_MESSAGE, HEURE_MESSAGE + 7)


def test_avec_une_relance_de_l_ecrivain_les_deux_marques_restent_visibles(tmp_path: Path) -> None:
    lignes = [_reel(HEURE_MESSAGE - 9_000), _reel(HEURE_MESSAGE - 8_000), _desync(), _reel(HEURE_MESSAGE + 1_000)]
    morceau = _morceau(tmp_path, lignes, compte=2)       # le dernier processus n'a déclaré que ses 2 lignes
    statut, infos = V.verifier_shard(morceau)
    assert statut == V.OK, infos
    assert infos["evenements"] == 4
    assert (infos["premier_ms"], infos["dernier_ms"]) == (HEURE_MESSAGE - 9_000, HEURE_MESSAGE + 1_000)
    assert {V.DESYNC_HEURE_DU_MESSAGE, V.MANIFESTE_SOUS_COMPTE} <= set(infos["metadata_issues"])


def test_tout_autre_ecart_reste_refuse(tmp_path: Path) -> None:
    refus_de_ligne = {
        "heure nulle AVEC un carnet": _desync(bids=[[1.0, 2.0]]),
        "heure nulle sans heure de message": _desync(None),
        "heure nulle d'un carnet EXPLOITABLE": _desync(qualite="EXPLOITABLE"),
        "heure nulle hors native_market": _desync(canal="bbo"),
        "heure NÉGATIVE": _desync(recu=-1),
        "heure du message nulle": _desync(0),
    }
    for nom, ligne in refus_de_ligne.items():
        dossier = tmp_path / nom.replace(" ", "_").replace("'", "")
        dossier.mkdir()
        statut, _ = V.verifier_shard(_morceau(dossier, [_reel(HEURE_MESSAGE), ligne]))
        assert statut == V.PAYLOAD_INVALID, nom
    refus_de_manifeste = {
        "manifeste qui ne décrit pas la queue": dict(premier=HEURE_MESSAGE),
        "dernière réception déclarée fausse": dict(dernier=HEURE_MESSAGE + 1),
        "compte déclaré supérieur aux lignes": dict(compte=None, premier=0, dernier=HEURE_MESSAGE),
    }
    for nom, faux in refus_de_manifeste.items():
        dossier = tmp_path / nom.replace(" ", "_")
        dossier.mkdir()
        lignes = [_reel(HEURE_MESSAGE), _desync()]
        if nom == "compte déclaré supérieur aux lignes":
            morceau = _morceau(dossier, lignes)
            m = morceau.with_name(morceau.name + ".manifest.json")
            meta = json.loads(m.read_text(encoding="utf-8"))
            meta["event_count"] = 3
            m.write_text(json.dumps(meta), encoding="utf-8")
        else:
            morceau = _morceau(dossier, lignes, **faux)
        statut, _ = V.verifier_shard(morceau)
        assert statut != V.OK, nom


def test_le_collecteur_date_l_etat_desynchronise_avec_l_heure_du_message() -> None:
    import collecter_native_venues as C

    from hl_observer.collection.bybit_market_data import BybitMarketState

    etat = BybitMarketState(symbol="XUSDT")
    message = {"topic": "orderbook.50.XUSDT", "type": "delta", "ts": HEURE_MESSAGE - 30,
               "data": {"s": "XUSDT", "b": [], "a": [], "u": 5, "seq": 9},
               "_alina_transport": {"receive_wall_ts_ms": HEURE_MESSAGE, "receive_mono_ns": 123_456_789,
                                    "connection_id": "c1"}}
    assert etat.apply_orderbook(message) == "DESYNC"      # delta avant tout snapshot
    instantane = etat.snapshot(now_ms=HEURE_MESSAGE)
    assert instantane.receive_ts_ms == 0, "le carnet n'a pas d'heure : honnête, inchangé"
    env = C.envelope_from_snapshot(instantane, message, clock_domain_id="d")
    assert env.received_ts_ms == HEURE_MESSAGE, "l'heure de réception du message, pas 0"
    assert env.local_monotonic_ns == 123_456_789, "le couple horloge murale / monotone vient du même message"
    assert env.parsed_summary["receive_ts_ms"] == 0, "le résumé du carnet reste sans heure"


# --- Lots SANS manifeste : écrivain coupé entre le lot et son manifeste, puis relancé sur le même fichier en cours.
# Mesuré (3 sur 3) : le lot sans manifeste est le DÉBUT EXACT du lot suivant du même dossier, qui a son manifeste et
# son empreinte. Aucune donnée perdue : c'est une COPIE, classée comme telle (ni donnée lue deux fois, ni anomalie).

def _lot_brut(dossier: Path, nom: str, recus: list[int], *, manifeste: bool) -> Path:
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / nom
    chemin.write_bytes(gzip.compress("".join(json.dumps(_reel(r)) + "\n" for r in recus).encode("utf-8")))
    if manifeste:
        chemin.with_name(nom + ".manifest.json").write_text(json.dumps({
            "bytes": chemin.stat().st_size, "event_count": len(recus), "file_name": nom,
            "first_received_ts_ms": min(recus), "last_received_ts_ms": max(recus),
            "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(), "schema_version": "alina.tick_shard_manifest.v2",
            "stream_name": "ticks", "read_only": True, "real_execution": False}), encoding="utf-8")
    return chemin


def test_un_lot_sans_manifeste_copie_exacte_du_debut_du_suivant_est_classe_copie(tmp_path: Path) -> None:
    d = tmp_path / "shards"
    orphelin = _lot_brut(d, "ticks.10-20.100.jsonl.gz", [10, 20], manifeste=False)
    _lot_brut(d, "ticks.10-40.200.jsonl.gz", [10, 20, 30, 40], manifeste=True)
    _lot_brut(d, "ticks.50-60.300.jsonl.gz", [50, 60], manifeste=True)
    statut, infos = V.verifier_shard(orphelin)
    assert statut == V.COPIE_EN_TETE_DU_SUIVANT, infos
    assert infos["evenements"] == 2
    assert any("ticks.10-40.200.jsonl.gz" in m for m in infos["metadata_issues"]), "la preuve dit OÙ est la copie"
    assert not orphelin.with_name(orphelin.name + ".manifest.json").exists(), "aucun manifeste fabriqué"


def test_sans_copie_exacte_le_lot_reste_manifeste_absent(tmp_path: Path) -> None:
    cas = {
        "pas un début": ([10, 20], [(200, [10, 25, 30], True)]),
        "suivant sans manifeste": ([10, 20], [(200, [10, 20, 30], False)]),
        "aucun suivant": ([10, 20], []),
        "copie dans un lot PRÉCÉDENT seulement": ([10, 20], [(50, [10, 20, 30], True)]),
    }
    for nom, (lignes, autres) in cas.items():
        d = tmp_path / nom.replace(" ", "_")
        orphelin = _lot_brut(d, "ticks.10-20.100.jsonl.gz", lignes, manifeste=False)
        for rot, recus, man in autres:
            _lot_brut(d, f"ticks.{min(recus)}-{max(recus)}.{rot}.jsonl.gz", recus, manifeste=man)
        assert V.verifier_shard(orphelin)[0] == V.MANIFESTE_ABSENT, nom
    d = tmp_path / "suivant_altere"
    orphelin = _lot_brut(d, "ticks.10-20.100.jsonl.gz", [10, 20], manifeste=False)
    suivant = _lot_brut(d, "ticks.10-30.200.jsonl.gz", [10, 20, 30], manifeste=True)
    m = suivant.with_name(suivant.name + ".manifest.json")
    meta = json.loads(m.read_text(encoding="utf-8"))
    meta["sha256"] = "0" * 64
    m.write_text(json.dumps(meta), encoding="utf-8")
    assert V.verifier_shard(orphelin)[0] == V.MANIFESTE_ABSENT, "le suivant doit être lui-même prouvé"


def test_une_copie_n_est_ni_une_anomalie_ni_une_donnee_comptee(tmp_path: Path) -> None:
    d = tmp_path / V.STORE / "bybit_public_ws" / "ticker" / "AAVEUSDT" / "shards"
    _lot_brut(d, "ticks.10-20.100.jsonl.gz", [10, 20], manifeste=False)
    _lot_brut(d, "ticks.10-40.200.jsonl.gz", [10, 20, 30, 40], manifeste=True)
    (d.parent / "ticks.manifest.json").write_text(json.dumps({"immutable_shards": sorted(
        p.name for p in d.glob("*.jsonl.gz"))}), encoding="utf-8")
    resume = V.verifier_store(tmp_path)
    assert resume["anomalies"] == 0 and resume["liste_anomalies"] == []
    assert resume["shards_verifies"] == 1
    flux = {(f["source"], f["canal"]): f for f in resume["par_flux"]}[("bybit_public_ws", "ticker")]
    assert flux["evenements"] == 4 and flux["anomalies"] == 0, "les 2 lignes copiées ne sont pas comptées deux fois"
