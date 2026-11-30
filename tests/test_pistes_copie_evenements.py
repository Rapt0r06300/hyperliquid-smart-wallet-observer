"""Jointures d'événements : jamais un relevé postérieur, positions réduites aux changements, fenêtre stricte."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_copie_evenements as E  # noqa: E402


def test_changements_ne_garde_que_les_mouvements():
    d = pd.DataFrame({"vault": ["a"] * 4 + ["b"], "coin": ["X"] * 5, "ts": [1, 2, 3, 4, 1], "poids": [0.1, 0.1, 0.2, 0.2, 0.1]})
    r = E.changements(d, ["vault", "coin"], "poids")
    assert r["ts"].tolist() == [1, 3, 1]


def test_les_dollars_liquides_sont_comptes_strictement_avant_la_decision():
    ts = np.array([0, 10, 20, 30])
    cumul = np.cumsum([5.0, 7.0, 11.0, 13.0])
    r = E.dollars_dans_la_fenetre(ts, cumul, np.array([20, 31, 5]), 15)
    assert r.tolist() == [7.0, 24.0, 5.0]                                  # à t=20 : seul 10 compte (20 n'est pas avant)
