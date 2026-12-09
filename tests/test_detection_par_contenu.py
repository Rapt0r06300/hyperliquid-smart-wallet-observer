"""Détecter les DONNÉES par leur CONTENU, partout dans le projet (6/12/2026).

Florent : « Et détecter tous les fichiers contenant des données partout dans le dossier ». Mesuré le 6/12 : le
recensement classait par DOSSIER, et 4 945 fichiers restaient « INCONNU » — de vraies observations (31 760 TWAP de
`runtime/research_lab/data/twap/twap_historique.jsonl`, jamais scellés) noyées parmi des états JSON, 3 771 manifestes
annexes de shards BBO et des sauvegardes. Chaque fichier sans règle est désormais LU (sa tête) : des lignes horodatées
d'une famille du coffre hors des zones de collecte → DONNEES_HORS_ZONE ; d'aucune famille → DONNEES_SANS_FAMILLE (les
deux BLOQUANTS, listés en entier) ; un seul document JSON → état (par conception, motif dit) ; le reste → INCONNU.
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

from hl_observer.datasets import recensement_donnees as R  # noqa: E402

TWAP = {"user": "0xfd4f218b62f35eb5140d43e9e37ec6e1557ad852", "twap_id": 2895697, "coin": "DOGE", "sens": -1,
        "taille": 2000.0, "minutes": 5, "debut_ms": 1795982320424, "statut": "error", "statut_s": 1795982322,
        "collecte_ms": 1795982331724, "source": "twapHistory", "read_only": True, "real_execution": False}
TRADE = {"schema_version": "hypersmart.copy_vault_trades.v1", "coin": "ZEC", "exchange_ts_ms": 1795000000000,
         "price": 954.39, "size": 0.02, "aggressor_side": "BUY", "tid": 7, "source": "HYPERLIQUID_TRADES_WS"}
#: 8/12/2026 : les TWAP ont désormais leur famille au coffre (`twap`). L'exemple d'observation SANS famille est un flux
#: que le Certificateur ne connaît pas (horodaté, avec source et marqueurs PAPER).
INCONNUE = {"ts_ms": 1795982331724, "mesure": 3.2, "source": "fluxPasEncoreAppris", "read_only": True,
            "real_execution": False}


def _fichier(root: Path, rel: str, contenu: bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(contenu)
    return p


def _lignes(*records: dict) -> bytes:
    return "".join(json.dumps(r) + "\n" for r in records).encode("utf-8")


def test_chaque_fichier_inconnu_est_lu_et_les_donnees_sont_trouvees_partout(tmp_path: Path) -> None:
    _fichier(tmp_path, "runtime/research_lab/data/twap/twap_historique.jsonl",
             _lignes(TWAP, {**TWAP, "twap_id": 2895698}))
    _fichier(tmp_path, "runtime/research_lab/data/flux_inconnu/flux.jsonl",
             _lignes(INCONNUE, {**INCONNUE, "ts_ms": INCONNUE["ts_ms"] + 1}))
    _fichier(tmp_path, "runtime/data/rattrapage_trous_etat.json", json.dumps({"taches": {"a": 1}}).encode())
    _fichier(tmp_path, "runtime/data/bbo_shards_archive/bbo_tape_1793149291132118900.jsonl.gz.manifest.json",
             json.dumps({"sha256": "x", "bytes": 3}).encode())
    _fichier(tmp_path, "divers/egare/trades_oublies.jsonl", _lignes(TRADE, {**TRADE, "tid": 8}))
    _fichier(tmp_path, "divers/egare/twap.jsonl.gz", gzip.compress(_lignes(TWAP)))
    _fichier(tmp_path, "divers/egare/inconnu.jsonl.gz", gzip.compress(_lignes(INCONNUE)))
    _fichier(tmp_path, "divers/notes.json", json.dumps({"reglage": 3}, indent=2).encode())
    _fichier(tmp_path, "runtime/archives/Projet_invest_clean_20261027_062146.zip", b"PK\x05\x06" + b"\0" * 18)
    _fichier(tmp_path, "divers/base.sqlite", b"SQLite format 3\0" + b"\0" * 100)
    _fichier(tmp_path, "divers/sans_temps.jsonl", _lignes({"a": 1}, {"a": 2}))

    rapport = R.recenser(tmp_path)
    listes = rapport["listes"]

    def fichiers(verdict: str) -> set[str]:
        return {x["fichier"] for x in listes.get(verdict, [])}

    assert fichiers("DONNEES_SANS_FAMILLE") == {"runtime/research_lab/data/flux_inconnu/flux.jsonl",
                                                "divers/egare/inconnu.jsonl.gz"}
    assert fichiers("DONNEES_HORS_ZONE") == {"divers/egare/trades_oublies.jsonl", "divers/egare/twap.jsonl.gz"}
    familles = {x["fichier"]: x["famille"][0] for x in listes["DONNEES_HORS_ZONE"]}
    assert familles == {"divers/egare/trades_oublies.jsonl": "trades_marche", "divers/egare/twap.jsonl.gz": "twap"}, (
        "la famille reconnue par le contenu est dite")
    assert "runtime/research_lab/data/twap/twap_historique.jsonl" in fichiers("A_SCELLER"), (
        "8/12 : les TWAP ont leur famille ; sur place, ils attendent le Certificateur")
    assert fichiers("INCONNU") == {"divers/base.sqlite", "divers/sans_temps.jsonl"}, "le reste est dit tel quel"
    for verdict in ("DONNEES_SANS_FAMILLE", "DONNEES_HORS_ZONE"):
        assert verdict in R.BLOQUANTS, f"{verdict} empêche de déclarer 100 %"
    totaux = rapport["totaux"]
    assert totaux["PAR_CONCEPTION"]["fichiers"] == 3, "les deux états JSON et la copie du code, avec leur motif"
    assert rapport["fichiers_de_controle"] == 1, "le manifeste annexe d'un shard est un fichier de contrôle"
    assert not rapport["cent_pour_cent_parcours"]


def test_un_document_json_n_est_un_etat_que_s_il_n_est_pas_une_liste_d_observations(tmp_path: Path) -> None:
    _fichier(tmp_path, "divers/liste_observations.json", json.dumps([INCONNUE, {**INCONNUE, "mesure": 3}]).encode())
    _fichier(tmp_path, "divers/liste_reglages.json", json.dumps([1, 2, 3]).encode())
    _fichier(tmp_path, "divers/flux_dans_un_json.json", _lignes(INCONNUE, {**INCONNUE, "mesure": 4}))
    _fichier(tmp_path, "divers/observations_enveloppees.json",
             json.dumps({"version": 2, "vaults": [INCONNUE, {**INCONNUE, "mesure": 5}]}).encode())
    _fichier(tmp_path, "divers/liste_twap.json", json.dumps([TWAP, {**TWAP, "twap_id": 3}]).encode())
    _fichier(tmp_path, "divers/etat_avec_horodatage.json", json.dumps({"maj_ms": 1795982331724, "n": 3}).encode())
    # mesuré le 6/12 : des comptes de FONCTIONNEMENT horodatés (fenêtres de trous, santé par coin, budget de messages)
    # ne sont pas des observations — sans source ni marqueurs PAPER (read_only, real_execution), c'est un état
    _fichier(tmp_path, "divers/etat_comptes_horodates.json", json.dumps({"gap_windows": [
        {"debut_ms": 1795906516604, "fin_ms": 1795906518508, "n": 16, "nature": "invalid_input_rejected"},
        {"debut_ms": 1795906526604, "fin_ms": 1795906528508, "n": 2, "nature": "invalid_input_rejected"}]}).encode())
    listes = R.recenser(tmp_path)["listes"]
    assert {x["fichier"] for x in listes["DONNEES_SANS_FAMILLE"]} == {"divers/liste_observations.json",
                                                                     "divers/flux_dans_un_json.json",
                                                                     "divers/observations_enveloppees.json"}
    assert "divers/liste_twap.json" in {x["fichier"] for x in listes["DONNEES_HORS_ZONE"]}, (
        "8/12 : une liste de TWAP hors zone est reconnue par sa famille")
    assert not listes["INCONNU"], "une liste de réglages est un état, pas une inconnue"
    assert "divers/etat_comptes_horodates.json" not in {x["fichier"] for x in listes["DONNEES_SANS_FAMILLE"]}
