"""Copie aux vrais prix : décisions regroupées comme le moteur, prix du carnet jamais périmés ni futurs, écart payé."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import copie_vrais_prix_externe as X  # noqa: E402

MIN = 60_000


def test_les_fills_proches_et_de_meme_sens_font_une_seule_decision_et_l_entree_se_lit_sur_la_position():
    ts = np.array([0, 1 * MIN, 2 * MIN, 20 * MIN, 21 * MIN, 22 * MIN])
    signe = np.array([1.0, 1.0, 1.0, -1.0, -1.0, 1.0])
    taille = np.array([1.0, 1.0, 1.0, 2.0, 1.0, 5.0])
    avant = np.array([0.0, 1.0, 2.0, 3.0, 1.0, 0.0])                 # achète 3, revend 3, puis rachète 5
    d = X.decisions(ts, signe, taille * 100.0, avant, taille)
    assert d["t0"].tolist() == [0, 20 * MIN, 22 * MIN] and d["t_fin"].tolist() == [2 * MIN, 21 * MIN, 22 * MIN]
    assert d["signe"].tolist() == [1.0, -1.0, 1.0] and d["usd"].tolist() == [300.0, 300.0, 500.0]
    assert d["entree"].tolist() == [True, False, True]               # la vente réduit la position : ce n'est pas une entrée


def test_la_copie_paie_l_ecart_du_carnet_et_refuse_une_photo_perimee():
    ts = np.arange(0, 7_300_000, 10_000)
    bid = np.where(ts < 3_600_000, 100.0, 101.0)
    ask = bid + 0.05
    net = X.net_de_la_copie(np.array([1.0, -1.0]), np.array([1_000_000, 1_000_000]), ts, bid, ask, 3_600_000)
    np.testing.assert_allclose(net[0], (101.0 / 100.05 - 1.0) * 1e4 - 9.0)       # acheté au vendeur, revendu à l'acheteur
    np.testing.assert_allclose(net[1], (100.0 / 101.05 - 1.0) * 1e4 - 9.0)       # vendu à l'acheteur, racheté au vendeur
    assert np.isnan(X.net_de_la_copie(np.array([1.0]), np.array([7_340_000]), ts, bid, ask, 1000))[0]      # 40 s après la dernière photo
    assert np.isnan(X.cotation(ts, bid, ask, np.array([-5]))[0][0])                                        # avant la première photo
