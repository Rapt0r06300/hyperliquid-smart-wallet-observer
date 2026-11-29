"""Étude d'événement des nouveaux listings : vente du coin, achat de BTC, coûts et funding portés."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import facteurs_marche_listings as L  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402


def _panel():
    n = 60
    jours = np.arange(20_000, 20_000 + n)
    close = np.full((n, 4), np.nan)
    close[:, 0] = 100.0                                   # BTC plat
    close[10:, 1] = np.linspace(10.0, 5.0, n - 10)        # NEUF : listé au jour 10, perd la moitié
    close[10:, 2] = 3.0                                   # PETIT : volume trop faible
    close[:, 3] = 1.0                                     # VIEUX : listé avant la période
    volume = np.where(np.isfinite(close), 5e6, np.nan)
    volume[:, 2] = np.where(np.isfinite(close[:, 2]), 1e3, np.nan)
    funding = np.where(np.isfinite(close), 0.0, np.nan)
    funding[:, 1] = np.where(np.isfinite(close[:, 1]), 0.001, np.nan)      # le vendeur reçoit 0,1 % par jour
    return F.Panel(jours, ("BTC", "NEUF", "PETIT", "VIEUX"), close, volume, funding, {})


def test_un_listing_est_vendu_au_deuxieme_jour_couvert_par_btc():
    panel = _panel()
    couts = np.array([0.0005, 0.0010, 0.0010, 0.0010])
    ev, compte = L.evenements(panel, couts, {"debut": 20_005}, horizon=7)
    assert [e["coin"] for e in ev] == ["NEUF"]
    assert compte == {"listes_dans_la_periode": 2, "volume_insuffisant": 1, "prix_manquant": 0, "funding_manquant": 0}
    e = ev[0]
    assert e["jour_entree"] == 20_011                                        # clôture du deuxième jour
    attendu = -(panel.close[18, 1] / panel.close[11, 1] - 1.0)
    np.testing.assert_allclose(e["brut"], attendu)
    np.testing.assert_allclose(e["portage"], 7 * 0.001)
    np.testing.assert_allclose(e["cout"], 2 * (0.0010 + 0.0005))
    np.testing.assert_allclose(e["net"], attendu + 0.007 - 0.003)


def test_un_funding_manquant_ecarte_l_evenement_sans_le_supposer_nul():
    panel = _panel()
    panel.funding[15, 1] = np.nan
    ev, compte = L.evenements(panel, np.full(4, 0.001), {"debut": 20_005}, horizon=7)
    assert ev == [] and compte["funding_manquant"] == 1


def test_la_derive_du_marche_est_la_meme_operation_sur_les_coins_de_l_univers():
    n = 40
    close = np.full((n, 13), 100.0)
    close[:, 1:] = np.linspace(100.0, 90.0, n)[:, None]                 # tous les alts perdent 10 % contre BTC, régulièrement
    panel = F.Panel(np.arange(20_000, 20_000 + n), tuple(["BTC"] + [f"A{i}" for i in range(12)]), close,
                    np.full((n, 13), 5e6), np.zeros((n, 13)), {})
    eligible = np.ones((n, 13), dtype=bool)
    d = L.derive_du_marche(panel, eligible, np.zeros(13), 10, 17)
    np.testing.assert_allclose(d, -(close[17, 1] / close[10, 1] - 1.0))  # ce que rapporte « vendre un alt » cette semaine-là
    eligible[:, 5:] = False                                              # moins de 10 coins lisibles : pas de dérive inventée
    assert L.derive_du_marche(panel, eligible, np.zeros(13), 10, 17) is None


def test_le_second_regard_est_journalise_avant_lecture_et_ne_se_rouvre_pas(tmp_path, monkeypatch):
    import json

    import pytest

    n = 400
    rng = np.random.default_rng(4)
    coins = ["BTC"] + [f"V{i:02d}" for i in range(25)] + [f"N{i:02d}" for i in range(14)]
    close = np.full((n, len(coins)), np.nan)
    close[:, :26] = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, (n, 26)), axis=0))
    for k in range(14):                                                  # 14 listings après le verrou (jour 200), qui baissent
        d0 = 210 + 12 * k
        close[d0:, 26 + k] = 10.0 * np.exp(np.cumsum(np.full(n - d0, -0.02)))
    jours = np.arange(20_000, 20_000 + n)
    panel = F.Panel(jours, tuple(coins), close, np.where(np.isfinite(close), 5e6, np.nan), np.where(np.isfinite(close), 0.0, np.nan), {})
    monkeypatch.setattr(L.T, "charger_panel", lambda root, protocole, jusqu_a: panel)
    monkeypatch.setattr(L.T, "cout_par_coin", lambda gel, c, protocole: np.full(len(c), 1e-3))
    rapports = tmp_path / L.T.RAPPORTS
    rapports.mkdir(parents=True)
    (rapports / "PROTOCOLE_GELE_V8.json").write_text(json.dumps({"coupes": {"fin_valid": 20_199}}), encoding="utf-8")
    (rapports / "REGARDS_OOS.ndjson").write_text(json.dumps({"elu": "volume_surprise|haut|6"}) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="pas gele"):
        L.oos(tmp_path)
    assert "listings_7j" not in (rapports / "REGARDS_OOS.ndjson").read_text(encoding="utf-8")   # rien journalisé sans gel
    (rapports / "LISTINGS_GEL.json").write_text(json.dumps({"jour_gel": 20_380}), encoding="utf-8")
    s = L.oos(tmp_path)
    assert 10 <= s["evenements"] <= 14 and s["net_moyen_pct"] > 5 and s["exces_moyen_pct"] > 5
    assert all(e["jour_entree"] + 7 <= 20_380 for e in s["detail"])       # rien après le gel du suivi
    assert all(e["jour_entree"] > 20_199 for e in s["detail"])            # rien avant le verrou
    assert len((rapports / "REGARDS_OOS.ndjson").read_text(encoding="utf-8").strip().splitlines()) == 2
    with pytest.raises(SystemExit, match="deja eu lieu"):
        L.oos(tmp_path)
