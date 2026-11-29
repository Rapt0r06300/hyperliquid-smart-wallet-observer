"""Déséquilibre du carnet : la suite se lit sur la minute contiguë, et les vrais prix paient l'écart et les frais."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_carnet as C  # noqa: E402


def test_la_suite_du_desequilibre_exige_la_minute_contigue_et_paie_l_ecart_aux_vrais_prix():
    minute = np.array([10, 11, 12, 20, 21])                          # trou entre 12 et 20
    bid = np.array([100.0, 100.5, 100.2, 99.0, 98.5])
    ask = bid + 0.1
    des = np.array([0.8, 0.1, 0.9, -0.7, -0.9])
    r = C.suite_du_desequilibre(minute, bid, ask, des, 1)
    np.testing.assert_allclose(r["milieu"][0], ((100.5 + 100.6) / (100.0 + 100.1) - 1.0) * 1e4)   # acheteurs dominants, le prix monte
    np.testing.assert_allclose(r["net"][0], (100.5 / 100.1 - 1.0) * 1e4 - 9.0)                    # acheté 100,1, revendu 100,5, frais
    assert np.isnan(r["milieu"][1])                                  # déséquilibre faible : pas de trade
    assert np.isnan(r["milieu"][2]) and np.isnan(r["net"][4])        # minute suivante absente (trou), ou fin des données
    np.testing.assert_allclose(r["net"][3], (99.0 / 98.6 - 1.0) * 1e4 - 9.0)                      # vendeurs dominants : vendu 99, racheté 98,6
    assert r["milieu"][0] > r["net"][0] + 9.0                        # le milieu flatte toujours
