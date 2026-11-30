"""Puissance : un effet nul n'est presque jamais prouvé, un effet fort l'est vite, et le calcul des jours est cohérent."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import puissance_des_tests as P  # noqa: E402


def test_puissance_nulle_sans_effet_et_forte_avec_un_gros_effet():
    nul = P.puissance(0.0, 1.0, 30, tirages=800)
    assert nul["puissance_t3"] <= 0.02 and nul["puissance_sequentielle"] <= 0.08
    fort = P.puissance(1.0, 1.0, 30, tirages=800)
    assert fort["puissance_t3"] >= 0.95 and fort["puissance_sequentielle"] >= 0.9


def test_les_jours_necessaires_tiennent_la_puissance_visee():
    n = P.jours_necessaires(0.2, 1.0)
    assert n == 369                                                    # ((3 + 0,8416) * 5) ** 2 = 368,95 -> arrondi au-dessus
    assert P.puissance(0.2, 1.0, n, tirages=1500)["puissance_t3"] >= 0.75
    assert P.jours_necessaires(0.0, 1.0) is None and P.jours_necessaires(0.01, 1.0) is None
