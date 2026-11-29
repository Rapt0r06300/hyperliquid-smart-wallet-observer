from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = ROOT / "tools" / "run_economic_objective_campaigns.py"


def _load_runner():
    spec = importlib.util.spec_from_file_location("economic_runner_scope_test", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runner_fails_closed_before_any_io_if_scope_is_widened(monkeypatch, tmp_path: Path) -> None:
    runner = _load_runner()
    monkeypatch.setattr(runner, "assert_execution_disabled", lambda: None)
    monkeypatch.setattr(runner, "require_active_strategy", lambda family: family)
    monkeypatch.setattr(
        runner,
        "active_strategy_families",
        lambda: frozenset({"copy_vault", "lead_lag"}),
    )
    monkeypatch.setattr(
        runner,
        "_environment_provenance",
        lambda _root: pytest.fail("scope must be checked before repository/data reads"),
    )

    with pytest.raises(RuntimeError, match="COPY_VAULT_ONLY_SCOPE_REQUIRED"):
        runner.run_campaigns(tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_copy_report_exports_fingerprint_provenance_and_cutoff() -> None:
    runner = _load_runner()

    identity = runner._copy_report_identity(
        {"dataset_fingerprint": "a" * 64, "files": [{"path": "fills.jsonl"}]},
        {"cutoff_ms": 1_800_000_000_000},
    )

    assert identity == {
        "dataset_provenance": {"dataset_fingerprint": "a" * 64, "files": [{"path": "fills.jsonl"}]},
        "dataset_fingerprint": "a" * 64,
        "data_cutoff_ms": 1_800_000_000_000,
    }


@pytest.mark.parametrize(
    "dataset,protocol",
    [
        ({"dataset_fingerprint": "short"}, {"cutoff_ms": 1}),
        ({"dataset_fingerprint": "g" * 64}, {"cutoff_ms": 1}),
        ({"dataset_fingerprint": "a" * 64}, {"cutoff_ms": True}),
        ({"dataset_fingerprint": "a" * 64}, {"cutoff_ms": 0}),
    ],
)
def test_copy_report_refuses_invalid_fingerprint_or_cutoff(dataset, protocol) -> None:
    runner = _load_runner()

    with pytest.raises(ValueError):
        runner._copy_report_identity(dataset, protocol)
