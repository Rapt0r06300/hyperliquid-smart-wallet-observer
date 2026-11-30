"""Etudes de copie legeres : bons sous-ensembles et regle declaree."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etudes_copie_legeres as L  # noqa: E402


def test_les_sous_ensembles_suivent_action_agressivite_et_observation():
    t = pd.DataFrame({"action": ["OPEN", "OPEN", "ADD", "OPEN"], "crossed": [1.0, 0.0, 1.0, 1.0],
                      "observe_en_direct": [True, True, True, False]})
    m = L.masques(t)
    assert m["ouvertures"].tolist() == [True, False, False, False]
    assert m["copiabilite"].tolist() == [True, True, True, False]
    assert m["retrospective"].tolist() == [False, False, False, True]


def test_la_regle_declaree():
    assert L.verdict([{"moyenne_bps": 2.0, "t": 3.1, "jours": 25}]).startswith("CANDIDAT")
    assert L.verdict([{"moyenne_bps": -2.0, "t": -1.0, "jours": 25}, {"moyenne_bps": -1.0, "t": -0.5, "jours": 21}]) == "PAS_D_AVANTAGE"
    assert L.verdict([{"moyenne_bps": -2.0, "t": -1.0, "jours": 12}]) == "PLUS_DE_DONNEES"
    assert L.verdict([{"moyenne_bps": 2.0, "t": 1.0, "jours": 40}]) == "PLUS_DE_DONNEES"
