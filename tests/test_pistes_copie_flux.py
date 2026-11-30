"""Flux avant une décision : seules les minutes complètes d'avant comptent, jamais la minute en cours."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_copie_flux as F  # noqa: E402


def test_la_somme_s_arrete_avant_la_minute_en_cours_et_vaut_zero_sans_transaction():
    minutes = np.array([10, 11, 13, 20, 21])                        # pas de transaction aux minutes 12 et 14 à 19
    valeurs = np.array([1.0, 2.0, 4.0, 8.0, 16.0])
    s = F.sommes_avant(minutes, valeurs, np.array([14, 21, 22, 5, 100]), 3)
    assert s.tolist() == [6.0, 8.0, 24.0, 0.0, 0.0]                 # [11..13] ; [18..20] ; [19..21] ; avant tout ; longtemps après
    assert F.sommes_avant(minutes, valeurs, np.array([21]), 60)[0] == 15.0          # la minute 21, en cours, n'est pas lue
