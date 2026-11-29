"""Une décision ne reçoit jamais un relevé postérieur ni un relevé périmé."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_copie_contexte as X  # noqa: E402


def test_le_dernier_releve_est_strictement_anterieur_et_pas_perime():
    t_ref, valeurs = np.array([100, 200, 300]), np.array([1.0, 2.0, 3.0])
    v = X.dernier_avant(t_ref, valeurs, np.array([50, 100, 101, 250, 300, 301, 900]), perime_ms=400)
    assert np.isnan(v[0]) and np.isnan(v[1])                         # rien avant ; le relevé du même instant ne compte pas
    assert v[2:6].tolist() == [1.0, 2.0, 2.0, 3.0]                   # à 300 on ne connaît encore que le relevé de 200
    assert np.isnan(v[6])                                            # 600 ms de retard : périmé
