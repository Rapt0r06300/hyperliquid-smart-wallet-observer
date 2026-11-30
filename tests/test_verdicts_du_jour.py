"""Verdicts du jour : chaque verdict porte sa date ; un suivi absent ou illisible le dit au lieu de disparaître."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import verdicts_du_jour as V  # noqa: E402


def test_dates_absents_et_illisibles(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"calcule_a": 0.0, "etat": "MESURE", "derniere_barre": "2026-11-28"}), encoding="utf-8")
    (tmp_path / "b.json").write_text("{pas du json", encoding="utf-8")
    s = ((("a", Path("a.json"), lambda d: d["etat"]), ("b", Path("b.json"), lambda d: d["etat"]), ("c", Path("c.json"), lambda d: "x")))
    a, b, c = V.tableau(tmp_path, now=7200.0, suivis=s)
    assert a["verdict"] == "MESURE" and a["calcule_le"] == "1970-01-01 00:00" and a["age_du_calcul_h"] == 2.0 and a["donnees_jusqu_au"] == "2026-11-28"
    assert b["verdict"].startswith("ILLISIBLE") and c["verdict"] == "ABSENT"
