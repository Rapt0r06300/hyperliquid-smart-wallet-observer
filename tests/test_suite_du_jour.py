"""Suite du jour : reportée si la mémoire manque ; sinon bilan daté avec la liste des rouges."""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import suite_du_jour as S  # noqa: E402


def test_resume_et_report(tmp_path):
    texte = "FAILED tests/test_a.py::test_x - assert\nERROR tests/test_b.py::test_y\n3 failed, 40 passed, 1 error in 9.0s\n"
    r = S.resume(texte)
    assert r == {"verts": 40, "rouges": 4, "rouges_liste": ["tests/test_a.py::test_x", "tests/test_b.py::test_y"]}
    b = S.lancer(tmp_path, libre_go=2.0)
    assert b["etat"].startswith("REPORTE") and json.loads((tmp_path / S.SORTIE).read_text(encoding="utf-8"))["etat"].startswith("REPORTE")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_compte_paper_unique.py").write_text("", encoding="utf-8")
    appels = []
    b = S.lancer(tmp_path, libre_go=9.0, executer=lambda cmd, **k: appels.append(cmd) or types.SimpleNamespace(stdout="5 passed in 1s", stderr=""))
    assert b["etat"] == "FAIT" and b["verts"] == 5 and b["rouges"] == 0
    assert any(x.endswith("test_compte_paper_unique.py") for x in appels[0])
