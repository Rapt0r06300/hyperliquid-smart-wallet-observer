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
