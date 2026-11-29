"""Collecteur des TWAP annoncés : lecture seule, débit bas, aucun doublon, arrêt au deuxième refus."""
from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import collecter_twap as C  # noqa: E402

REPONSE = [
    {"time": 1772154995, "twapId": 7, "status": {"status": "finished"},
     "state": {"coin": "ETH", "user": "0xa", "side": "B", "sz": "10", "executedSz": "10", "executedNtl": "16000.5", "minutes": 30,
               "reduceOnly": False, "randomize": True, "timestamp": 1772153195000}},
    {"time": 1772154000, "twapId": 8, "status": {"status": "terminated"},
     "state": {"coin": "SOL", "user": "0xa", "side": "A", "sz": "100", "executedSz": "40", "executedNtl": "2880", "minutes": 60,
               "reduceOnly": True, "randomize": False, "timestamp": 1772150400000}},
    {"time": 1, "state": {"coin": "BTC"}},                               # illisible : écarté, jamais deviné
]


def test_la_reponse_devient_une_ligne_par_twap_sans_rien_inventer():
    lignes = C.lire_reponse("0xa", REPONSE, collecte_ms=5)
    assert [(x["coin"], x["sens"], x["minutes"], x["statut"]) for x in lignes] == [("ETH", 1, 30, "finished"), ("SOL", -1, 60, "terminated")]
    assert lignes[0]["notionnel_execute"] == 16000.5 and lignes[0]["aleatoire"] is True and lignes[1]["reduce_only"] is True
    assert all(x["read_only"] is True and x["real_execution"] is False for x in lignes)
    assert C.lire_reponse("0xa", {"erreur": 1}, collecte_ms=5) == []


def test_la_collecte_n_ecrit_aucun_doublon_et_ne_redemande_pas_une_adresse_deja_archivee(tmp_path):
    appels, pauses = [], []

    def poster(charge):
        appels.append(charge)
        return REPONSE

    b = C.collecter(tmp_path, ["0xa", "0xb"], poster=poster, pause_s=10.0, dormir=pauses.append, now=lambda: 1.0)
    assert b == {"adresses_interrogees": 2, "twap_nouveaux": 4, "refus": 0, "echecs": 0}
    assert appels == [{"type": "twapHistory", "user": "0xa"}, {"type": "twapHistory", "user": "0xb"}] and pauses == [10.0, 10.0]
    lignes = [json.loads(x) for x in (tmp_path / C.ARCHIVE).read_text(encoding="utf-8").splitlines()]
    assert len(lignes) == 4
    encore = C.collecter(tmp_path, ["0xa", "0xb", "0xc"], poster=poster, pause_s=10.0, dormir=pauses.append, now=lambda: 2.0)
    assert encore["adresses_interrogees"] == 1 and len(appels) == 3      # seule la nouvelle adresse est demandée
    assert len((tmp_path / C.ARCHIVE).read_text(encoding="utf-8").splitlines()) == 6


def test_deux_refus_de_debit_arretent_la_passe(tmp_path):
    appels = []

    def poster(charge):
        appels.append(charge)
        raise urllib.error.HTTPError("u", 429, "trop de requetes", None, None)

    b = C.collecter(tmp_path, ["0x1", "0x2", "0x3", "0x4"], poster=poster, pause_s=1.0, dormir=lambda s: None)
    assert b["refus"] == 2 and len(appels) == 2 and b["twap_nouveaux"] == 0
