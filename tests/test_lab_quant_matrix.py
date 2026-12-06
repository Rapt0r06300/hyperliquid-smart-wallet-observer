"""Integrity checks for the durable quantitative-work matrix."""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT / "docs/audit/LAB_QUANT_120_CHANTIERS.json"


def _function_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _assert_exact_status_totals(rows: list[dict], totals: dict, allowed: set[str]) -> None:
    counts = Counter(row["final_status"] for row in rows)
    assert totals["total"] == len(rows)
    for status in allowed:
        assert totals.get(status, 0) == counts[status]


def test_matrix_has_all_120_ordered_chantiers_and_exact_status_totals() -> None:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    tasks = matrix["tasks"]
    assert len(tasks) == matrix["overall"]["total"] == 120
    assert [task["id"] for task in tasks] == [f"Q{index:03d}" for index in range(1, 121)]

    allowed = set(matrix["status_legend"])
    statuses = Counter(task["final_status"] for task in tasks)
    assert all(status in allowed for status in statuses)
    for status in allowed:
        assert matrix["overall"].get(status, 0) == statuses[status]
        assert matrix["overall"].get(status.lower(), 0) == statuses[status]
    _assert_exact_status_totals(matrix["additional_tasks"], matrix["additional_overall"], allowed)


def test_matrix_has_no_machine_specific_absolute_paths() -> None:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    windows_absolute = re.compile(r"(?<![A-Za-z0-9_])(?:[A-Za-z]:[\\/]|\\\\[^\\]+\\[^\\]+)")

    def strings(value):
        if isinstance(value, dict):
            for child in value.values():
                yield from strings(child)
        elif isinstance(value, list):
            for child in value:
                yield from strings(child)
        elif isinstance(value, str):
            yield value

    offending = [value for value in strings(matrix) if windows_absolute.search(value)]
    assert not offending, f"Machine-specific absolute path in portable matrix: {offending[:5]}"
    assert matrix["baseline"]["local_repository"] in {".", "<repository-root>"}


def test_matrix_validator_rejects_a_stale_additional_status_count() -> None:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    matrix["additional_overall"]["NOT_STARTED"] += 1

    with pytest.raises(AssertionError):
        _assert_exact_status_totals(
            matrix["additional_tasks"], matrix["additional_overall"], set(matrix["status_legend"])
        )


def test_hyperlab_ci_runs_the_targeted_safety_and_research_regressions() -> None:
    workflow = (ROOT / ".github/workflows/hyperlab-ci.yml").read_text(encoding="utf-8")
    suite = workflow.split("Non-régression matrice, PAPER et mesures Copy-Vault", 1)[1].split("Smoke E2E", 1)[
        0
    ]
    required = (
        "tests/test_lab_quant_matrix.py",
        "tests/test_copy_vault_research_planner.py",
        "tests/test_portage_couvert.py",
        "tests/test_exploratoire.py",
        "tests/test_exploratory_paper_tick.py",
        "tests/test_asf_009_016_active_scope.py",
        "tests/test_atomic_checkpoint.py",
    )
    assert all(test in suite and (ROOT / test).is_file() for test in required)
    assert "sparse-checkout: |" in workflow and "!/datasets/" in workflow


def test_matrix_evidence_fields_are_well_formed_and_references_exist() -> None:
    matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    rows = matrix["tasks"] + matrix["additional_tasks"]
    assert len({row["id"] for row in rows}) == len(rows)

    source_cache: dict[Path, set[str]] = {}
    for row in rows:
        assert row["final_status"] in matrix["status_legend"], row["id"]
        for field in ("files", "tests"):
            values = row.get(field)
            assert isinstance(values, list), (row["id"], field)
            assert all(isinstance(value, str) and len(value.strip()) > 1 for value in values), (
                row["id"],
                field,
            )

        for reference in row["tests"]:
            if not reference.startswith("tests/"):
                continue
            file_name, separator, node_id = reference.partition("::")
            test_path = ROOT / file_name
            assert test_path.is_file(), (row["id"], reference)
            if separator:
                names = source_cache.get(test_path)
                if names is None:
                    names = _function_names(test_path)
                    source_cache[test_path] = names
                assert node_id.split("::")[-1] in names, (row["id"], reference)

    additional = matrix["additional_tasks"]
    _assert_exact_status_totals(additional, matrix["additional_overall"], set(matrix["status_legend"]))
