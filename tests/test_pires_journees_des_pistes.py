"""Pires journées : un dépôt n'est pas un gain, les points trop espacés sont écartés, rien après le gel."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pires_journees_des_pistes as P  # noqa: E402

J = P.JOUR_MS


def test_dietz_ecarte_les_depots_les_trous_et_l_apres_gel():
    courbe = [(0, 100.0, 0.0), (J, 101.0, 1.0),               # +1 %
              (2 * J, 201.0, 1.0),                              # dépôt de 100 : 0 %, pas +99 %
              (5 * J, 190.0, -10.0),                            # 3 jours plus tard : écarté
              (6 * J, 171.0, -29.0),                            # -10 % environ
              (8 * J, 50.0, -150.0)]                            # après le gel : jamais lu
    r = P.journees_de_dietz(courbe, avant_ms=7 * J)
    assert len(r) == 3
    assert r[0] == pytest.approx(1.0) and r[1] == pytest.approx(0.0) and r[2] == pytest.approx(-10.0)
    assert P.pires(r) == sorted(round(x, 4) for x in r)[:2]
