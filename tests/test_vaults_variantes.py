"""Variantes de dépôt en vault : décisions prises sur le passé seulement, groupes bien formés."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import vaults_variantes as W  # noqa: E402


def test_la_rotation_ne_lit_que_le_passe_et_choisit_le_meilleur_groupe():
    m = np.full((3, 6), 0.01)                                           # HLP (ligne 0) : +1 % par mois
    m[1:, :5] = 0.05                                                     # les réguliers ont mieux fait avant le mois 5
    m[1:, 5] = -0.20                                                     # ... et s'effondrent au mois 5 : on ne le sait pas avant
    r, h = W.rotation_hlp(m, 0, 5, np.array([False, True, True]))
    assert h == 0.01 and r < 0                                           # on a suivi le passé, sans voir l'avenir
    r2, _ = W.rotation_hlp(m, 0, 5, np.array([False, False, False]))
    assert r2 == 0.01                                                    # aucun régulier : on reste en HLP


def test_calmes_et_agites_par_ecart_type_passe():
    m = np.tile([0.01, -0.01], (12, 4)) * np.arange(1, 13)[:, None]     # le vault i est exactement i fois plus agité
    c, a = W.calmes_et_agites(m, 7)
    assert set(np.flatnonzero(c)) == {0, 1, 2} and set(np.flatnonzero(a)) == {9, 10, 11}
