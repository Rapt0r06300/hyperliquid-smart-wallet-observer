"""Pistes sur les vaults : comparaison de deux groupes mois par mois, part du leader retirée."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_vaults as V  # noqa: E402


def test_la_comparaison_pese_chaque_mois_une_fois_et_retire_la_part_du_leader():
    rng = np.random.default_rng(9)
    n_v, n_m = 40, 20
    a = np.zeros((n_v, n_m), dtype=bool)
    a[:20] = True
    suivant = rng.normal(0.0, 0.02, (n_v, n_m)) + np.where(a, 0.03, -0.01)
    suivant[0, 0] = np.nan                                              # un mois inconnu n'est ni un gain ni une perte
    s = V.comparer_groupes(suivant, a, ~a)
    assert s["mois"] == n_m and s["t_ecart"] > 5
    assert 2.0 < s["a_pct"] < 3.4                                       # 3 % brut moins 10 % des gains
    assert -1.6 < s["b_pct"] < -0.4
    peu = V.comparer_groupes(suivant[:, :5], a[:, :5], ~a[:, :5])
    assert peu == {"mois": 5}                                           # trop peu de mois : aucun chiffre


def test_la_correlation_exige_dix_points():
    x = np.arange(30, dtype=float)
    c = V._correlation(x, 2 * x + 1)
    assert c["points"] == 30 and c["correlation"] == 1.0
    assert V._correlation(x[:6], x[:6]) == {"points": 6}
