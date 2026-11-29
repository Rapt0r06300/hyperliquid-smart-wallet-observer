"""Suivi PAPER du portage couvert : gel unique, funding strictement postérieur, vrais prix des deux jambes."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import portage_couvert_suivi as P  # noqa: E402

SPOT = {"@142": {"base": "UBTC", "cote": "USDC", "mark": 60000.0, "mid": 60000.0, "vol24h": 2e7},
        "@107": {"base": "HYPE", "cote": "USDC", "mark": 65.0, "mid": 65.0, "vol24h": 2e7},
        "@108": {"base": "HYPE", "cote": "USDC", "mark": 64.0, "mid": 64.0, "vol24h": 2e6},          # doublon moins traité
        "@166": {"base": "USDT0", "cote": "USDC", "mark": 1.0, "mid": 1.0, "vol24h": 5e6},           # stable
        "@9": {"base": "UETH", "cote": "USDC", "mark": 1600.0, "mid": 1600.0, "vol24h": 5e5},        # trop peu traité
        "@8": {"base": "UFO", "cote": "USDC", "mark": 2.0, "mid": 2.0, "vol24h": 5e6},               # « FO » n'existe pas
        "@7": {"base": "USOL", "cote": "USDC", "mark": 72.0, "mid": None, "vol24h": 5e6}}            # pas de milieu
PERPS = {"BTC": {"mark": 60030.0}, "HYPE": {"mark": 65.05}, "ETH": {"mark": 1601.0}, "SOL": {"mark": 72.1}}


def test_seules_les_paires_liquides_avec_un_contrat_sont_couvrables():
    c = P.couvrables(SPOT, PERPS)
    assert set(c) == {"BTC", "HYPE"}
    assert c["BTC"]["paire"] == "@142" and c["HYPE"]["paire"] == "@107" and c["HYPE"]["spot"] == 65.0


def test_le_funding_de_trente_jours_exige_des_jours_complets():
    somme = np.full((2, 40), 0.0002)
    heures = np.full((2, 40), 24.0)
    heures[1, 20:28] = 5.0                                              # 8 jours troués : il n'en reste que 22 lisibles
    f = P.funding_30j({"jour0": 100, "coins": ["BTC", "HYPE"], "somme": somme, "heures": heures}, ["BTC", "HYPE", "ETH"], 139)
    np.testing.assert_allclose(f["BTC"], 0.006)
    assert f["HYPE"] is None and f["ETH"] is None
    assert P.choisir({"BTC": {}, "HYPE": {}, "ETH": {}}, {"BTC": 0.006, "HYPE": -0.001, "ETH": None}) == ["BTC"]


def test_le_suivi_compte_le_funding_apres_le_gel_et_l_ecart_des_deux_jambes(tmp_path, monkeypatch):
    jour_gel = 20_000
    somme, heures = np.full((1, 12), 0.0003), np.full((1, 12), 24.0)
    heures[0, -1] = 7.0                                                 # jour en cours : incomplet, non compté
    monkeypatch.setattr(P.T, "funding", lambda root: {"jour0": jour_gel - 5, "coins": ["BTC"], "somme": somme, "heures": heures})
    (tmp_path / P.GEL).parent.mkdir(parents=True)
    (tmp_path / P.GEL).write_text(json.dumps({"jour_gel": jour_gel, "positions": {
        "BTC": {"paire": "@142", "spot_entree": 60000.0, "perp_entree": 60030.0}}}), encoding="utf-8")
    reponses = {"spotMetaAndAssetCtxs": [{"tokens": [{"name": "USDC", "index": 0}, {"name": "UBTC", "index": 1}],
                                          "universe": [{"tokens": [1, 0], "name": "@142"}]},
                                         [{"coin": "@142", "markPx": "61200", "midPx": "61200", "dayNtlVlm": "2e7"}]],
                "metaAndAssetCtxs": [{"universe": [{"name": "BTC"}]}, [{"oraclePx": "61200", "markPx": "61200"}]]}
    s = P.suivre(tmp_path, ecrire=True, poster=lambda charge: reponses[charge["type"]], now=(jour_gel + 6.3) * 86_400)
    ligne = s["positions"]["BTC"]
    assert ligne["jours_de_funding"] == 5                               # 5 jours complets après le gel, pas le jour du gel
    np.testing.assert_allclose(ligne["funding_pct"], 0.15)
    attendu_ecart = ((61200 / 60000 - 1) - (61200 / 60030 - 1)) * 100   # le contrat a rejoint le comptant : gain
    np.testing.assert_allclose(ligne["ecart_pct"], attendu_ecart, atol=1e-4)
    np.testing.assert_allclose(ligne["net_pct_du_notionnel"], 0.15 + attendu_ecart - 0.27, atol=2e-4)
    np.testing.assert_allclose(s["net_pct_du_capital"], ligne["net_pct_du_notionnel"] / 2, atol=1e-4)

    def panne(charge):
        raise OSError("réseau coupé")

    assert P.suivre(tmp_path, ecrire=False, poster=panne)["etat"].startswith("NON MESURE")
