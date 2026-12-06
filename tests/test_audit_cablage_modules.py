from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from audit_cablage_modules import _python_files  # noqa: E402


def test_inventaire_python_ignore_les_dependances_exclues_et_garde_les_sources(tmp_path: Path) -> None:
    tools = tmp_path / "tools"
    projet = tools / "collecter.py"
    dependance = tools / "python" / "Lib" / "site-packages" / "libtierce.py"
    cache = tools / "__pycache__" / "cache.py"
    projet.parent.mkdir(parents=True)
    dependance.parent.mkdir(parents=True)
    cache.parent.mkdir(parents=True)
    projet.write_text("# code du projet\n", encoding="utf-8")
    dependance.write_text("# dépendance externe\n", encoding="utf-8")
    cache.write_text("# cache\n", encoding="utf-8")

    fichiers = set(_python_files(tools, excluded_dirs={"python"}))

    assert fichiers == {projet}
