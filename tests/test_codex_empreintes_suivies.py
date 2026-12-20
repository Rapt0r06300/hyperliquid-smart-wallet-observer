from __future__ import annotations

import ast
from pathlib import Path


def test_every_download_sha_recheck_runs_under_live_activity_tracking() -> None:
    source_path = Path(__file__).parents[1] / "tools" / "labo_deux_phases.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    method_refs = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "prendre_les_empreintes"
    ]
    assert len(method_refs) == 2

    tracked_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "appeler"
        and any(child in method_refs for child in ast.walk(node))
    ]
    assert len(tracked_calls) == len(method_refs)
    for call in tracked_calls:
        assert isinstance(call.args[0], ast.Constant)
        assert call.args[0].value == "Vérification SHA-256 des fichiers téléchargés"
