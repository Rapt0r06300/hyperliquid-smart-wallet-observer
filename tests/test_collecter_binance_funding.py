"""Collecteur public Binance : pagination sans doublon, arrêt au premier refus, reprise, noms de contrats."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import collecter_binance_funding as B  # noqa: E402


def test_les_noms_de_contrats_et_les_marches_sans_equivalent():
    assert B.symbole_binance("BTC") == "BTCUSDT" and B.symbole_binance("kPEPE") == "1000PEPEUSDT"
    assert B.symbole_binance("xyz:NVDA") is None and B.symbole_binance("") is None
    info = {"symbols": [{"symbol": "BTCUSDT", "contractType": "PERPETUAL", "quoteAsset": "USDT"},
                        {"symbol": "BTCUSDT_260327", "contractType": "CURRENT_QUARTER", "quoteAsset": "USDT"},
                        {"symbol": "ETHUSDC", "contractType": "PERPETUAL", "quoteAsset": "USDC"}]}
    assert B.contrats_ouverts(info) == {"BTCUSDT"}


def _faux(pages_par_symbole, refuser_apres=None):
    appels = []

    def lire(chemin, parametres=None, **_):
        appels.append((chemin, dict(parametres or {})))
        if refuser_apres is not None and len(appels) > refuser_apres:
            raise B.Refus("HTTP 429")
        if chemin.endswith("exchangeInfo"):
            return {"symbols": [{"symbol": s, "contractType": "PERPETUAL", "quoteAsset": "USDT"} for s in pages_par_symbole]}
        depuis = parametres["startTime"]
        return [r for r in pages_par_symbole[parametres["symbol"]]
                if not isinstance(r["fundingTime"], int) or r["fundingTime"] >= depuis][:B.LIMITE]

    return lire, appels


def test_la_pagination_lit_tout_sans_doublon_et_la_reprise_ne_relit_rien(tmp_path):
    longs = [{"fundingTime": B.DEBUT_MS + i * 28_800_000, "fundingRate": "0.0001", "markPrice": "100.5"} for i in range(1500)]
    courts = [{"fundingTime": B.DEBUT_MS + 5, "fundingRate": "-0.0002", "markPrice": ""}, {"fundingTime": "casse"}]
    lire, appels = _faux({"BTCUSDT": longs, "ETHUSDT": courts})
    b = B.collecter(tmp_path, ["BTC", "ETH", "INCONNU", "xyz:NVDA"], lire_fn=lire, dormir=lambda s: None)
    assert (b["nouveaux"], b["sans_contrat"]) == (2, 2)
    lignes = [json.loads(x) for x in (tmp_path / B.DOSSIER / "funding" / "BTCUSDT.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lignes) == 1500 and lignes[0]["t"] == B.DEBUT_MS and lignes[-1]["prix"] == 100.5
    eth = [json.loads(x) for x in (tmp_path / B.DOSSIER / "funding" / "ETHUSDT.jsonl").read_text(encoding="utf-8").splitlines()]
    assert eth == [{"t": B.DEBUT_MS + 5, "taux": -0.0002, "prix": None}]                 # ligne cassée écartée, prix absent = inconnu
    n = len(appels)
    b2 = B.collecter(tmp_path, ["BTC", "ETH"], lire_fn=lire, dormir=lambda s: None)
    assert b2["deja_faits"] == 2 and b2["nouveaux"] == 0 and len(appels) == n + 1        # seule la liste des contrats est relue


def test_un_refus_de_la_place_arrete_tout_de_suite_et_garde_ce_qui_est_fait(tmp_path):
    pages = {"BTCUSDT": [{"fundingTime": B.DEBUT_MS, "fundingRate": "0.0001", "markPrice": "1"}],
             "ETHUSDT": [{"fundingTime": B.DEBUT_MS, "fundingRate": "0.0001", "markPrice": "1"}]}
    lire, appels = _faux(pages, refuser_apres=2)                     # liste des contrats, puis BTC, puis refus
    b = B.collecter(tmp_path, ["BTC", "ETH"], lire_fn=lire, dormir=lambda s: None)
    assert "arret" in b and b["nouveaux"] == 1 and len(appels) == 3  # aucune nouvelle tentative après le refus
    m = json.loads((tmp_path / B.DOSSIER / "MANIFESTE.json").read_text(encoding="utf-8"))
    assert list(m["contrats"]) == ["BTCUSDT"] and "jamais" in m["regle"]
