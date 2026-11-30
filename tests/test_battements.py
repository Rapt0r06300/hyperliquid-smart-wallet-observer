"""Battements : un fichier qui n'avance plus est EN RETARD, un fichier absent est ABSENT, jamais OK par défaut."""
from __future__ import annotations

import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import battements as B  # noqa: E402


def test_ok_en_retard_et_absent(tmp_path):
    (tmp_path / "logs").mkdir()
    frais, vieux = tmp_path / "logs" / "a.log", tmp_path / "logs" / "b.log"
    frais.write_text("x", encoding="utf-8")
    vieux.write_text("x", encoding="utf-8")
    t = 1_000_000.0
    os.utime(frais, (t - 600, t - 600))                         # 10 minutes
    os.utime(vieux, (t - 5 * 3600, t - 5 * 3600))               # 5 heures
    r = B.battements(tmp_path, now=t, composants=(("tous", "logs/*.log", 0.25), ("vieux", "logs/b.log", 1.0), ("rien", "x/*.json", 1.0)))
    assert [x["etat"] for x in r] == ["OK", "EN RETARD", "ABSENT"]  # le plus récent compte pour un motif
    assert r[0]["age_h"] == round(600 / 3600, 2)
