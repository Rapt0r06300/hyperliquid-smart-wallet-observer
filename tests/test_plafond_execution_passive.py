"""Plafond passif : on rend le cout agressif et on paie 1,5 bps par cote ; la statistique se fait par jour."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import plafond_execution_passive as P  # noqa: E402


def test_le_plafond_rend_le_cout_agressif_et_paie_les_frais_passifs():
    net = np.array([-10.0, 2.0])
    cout = np.array([12.0, 12.0])
    np.testing.assert_allclose(P.plafond(net, cout), [-10.0 + 12.0 - 3.0, 2.0 + 12.0 - 3.0])


def test_un_jour_tres_charge_ne_pese_qu_un_jour():
    v = np.concatenate([np.full(1000, 5.0), np.full(10, -5.0), np.full(10, -5.0), np.full(10, -5.0)])
    j = np.concatenate([np.full(1000, 1), np.full(10, 2), np.full(10, 3), np.full(10, 4)])
    s = P.par_jour(v, j)
    assert s["jours"] == 4 and s["moyenne_bps"] == -2.5
