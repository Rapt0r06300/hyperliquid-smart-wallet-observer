"""Dérive du week-end : bons instants UTC, dernier prix connu avant l'instant, unité = le week-end."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import derive_week_end_actions as W  # noqa: E402


def test_instants_et_correction_du_lundi():
    v = dt.date(2026, 11, 20)                                            # un vendredi
    f, s, l = W.instants_du_week_end(v)
    assert dt.datetime.fromtimestamp(f * 60, dt.timezone.utc).strftime("%a %H") == "Fri 21"
    assert dt.datetime.fromtimestamp(s * 60, dt.timezone.utc).strftime("%a %H") == "Sun 22"
    assert dt.datetime.fromtimestamp(l * 60, dt.timezone.utc).strftime("%a %H") == "Mon 15"
    assert W.prix_avant({100: 1.0}, 105) == 1.0 and W.prix_avant({100: 1.0}, 111) is None
    prix = {}
    for i, v in enumerate([dt.date(2026, 11, 6), dt.date(2026, 11, 13), dt.date(2026, 11, 20)]):
        f, s, l = W.instants_du_week_end(v)
        prix.setdefault("xyz:A", {}).update({f: 100.0, s: 102.0, l: 100.0})            # le week-end exagère, le lundi corrige
    r = W.mesurer_week_ends(prix, [dt.date(2026, 11, 6), dt.date(2026, 11, 13), dt.date(2026, 11, 20)], frais_bps=0.0)
    assert r["contrer"]["moyenne_bps"] > 0 and r["suivre"]["moyenne_bps"] < 0 and r["contrer"]["week_ends"] == 3
    assert np.isclose(r["contrer"]["moyenne_bps"], np.log(102 / 100) * 1e4, atol=0.01)
