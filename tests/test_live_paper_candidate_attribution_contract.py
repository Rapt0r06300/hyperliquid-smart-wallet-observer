"""Offline regression for frozen candidate attribution and receipt counts."""
import ast
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

_BACKTESTING = Path(__file__).resolve().parents[1] / "src/hl_observer/backtesting"
SOURCE = _BACKTESTING / "copy_vault_live_forward_receipt.py"
# 10/12/2026 : briques et liaison du candidat sorties dans deux modules voisins (taille du fichier) ;
# mêmes définitions, lues dans les trois fichiers.
SOURCES = (
    _BACKTESTING / "copy_vault_forward_primitives.py",
    _BACKTESTING / "copy_vault_forward_binding.py",
    SOURCE,
)


def _functions():
    select = {
        "_HEX_CHARS", "_REQUIRED_DIGEST_FIELDS", "_is_strict_int", "_is_sha256_hex",
        "_canonical_sha256", "_runtime_candidate_matches", "_paper_summary_evidence_digest",
    }
    corps = [node for chemin in SOURCES for node in ast.parse(chemin.read_text(encoding="utf-8")).body]
    nodes = [
        node for node in corps if (
            isinstance(node, ast.FunctionDef) and node.name in select
        ) or (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id in select for target in node.targets)
        )
    ]
    state = {"Any": Any, "Mapping": Mapping, "FusionPaperEngineSummary": object,
             "hashlib": hashlib, "json": json}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<paper-receipt-contract>", "exec"), state)
    return state


def test_binding_does_not_turn_other_decisions_into_candidate_evidence():
    f = _functions()
    h = {key: ("a" * 64) for key in f["_REQUIRED_DIGEST_FIELDS"]}
    expected = {"candidate_id": "candidate-a", **h}

    def decision(proof):
        return SimpleNamespace(decision_context={"copy_vault_frozen_candidate": proof})

    matches = f["_runtime_candidate_matches"]
    summary = lambda *rows: SimpleNamespace(decisions=rows)
    assert matches(summary(decision(expected)), expected)
    assert not matches(summary(decision(None)), expected)
    assert not matches(summary(decision({**expected, "candidate_id": "candidate-b"})), expected)
    assert not matches(summary(decision(expected), decision({**expected, "parameters_sha256": "b" * 64})), expected)


def test_decision_counters_are_checked_not_coerced():
    digest = _functions()["_paper_summary_evidence_digest"]

    def summary(accepted, count):
        row = {"accepted": accepted, "evidence_hash": "valid-ref"}
        return SimpleNamespace(paper_only=True, real_execution=False, decisions=(row,),
                               as_dict=lambda: {"decisions": [row], "accepted_count": count})

    assert digest(summary(True, 1))[1:] == (1, 1)
    for accepted, count in ((True, 2), (False, 1), ("false", 1), (True, True)):
        try:
            digest(summary(accepted, count))
        except ValueError:
            pass
        else:
            raise AssertionError((accepted, count))
