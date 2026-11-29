"""La poussée se lit sur le carnet entre la seconde d'avant le premier fill et celle du dernier, dans le sens du leader."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import poussee_des_leaders as P  # noqa: E402


def test_la_poussee_est_signee_dans_le_sens_du_leader_et_inconnue_sans_cotation():
    secondes = np.arange(100, 200)
    bid = np.where(secondes < 150, 100.0, 100.5)                     # le carnet monte de 50 bps à la seconde 150
    ask = bid + 0.01
    p = P.poussee_bps(np.array([1.0, -1.0, 1.0, 1.0]), np.array([140, 140, 160, 20]), np.array([155, 155, 170, 30]), secondes, bid, ask)
    attendu = ((100.5 + 100.51) / (100.0 + 100.01) - 1.0) * 1e4
    np.testing.assert_allclose(p[0], attendu)                        # acheteur : le prix a monté avec lui
    np.testing.assert_allclose(p[1], -attendu)                       # vendeur : le prix est allé contre lui
    assert p[2] == 0.0 and np.isnan(p[3])                            # pas de mouvement ; avant le début des cotations : inconnu
