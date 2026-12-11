from __future__ import annotations

import json
from pathlib import Path

from tools import persist_analysis_improvement as improvement
from tools.persist_analysis_scoreboard import _lock_path_for


def _write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_second_ledger_writer_locks_read_modify_atomic_write(tmp_path, monkeypatch):
    manifest_path = tmp_path / "manifest.json"
    scoreboard_path = tmp_path / "scoreboard.json"
    output_path = tmp_path / "ledger.json"
    _write(
        manifest_path,
        {
            "schema_version": "alina.resumable_campaign.v2",
            "creation_phase": "ANALYZE",
            "kind": "backtest",
            "analysis_stage": "BACKTEST",
            "campaign_id": "campaign-lock-test",
            "phase_epoch": 3,
            "source_collection_epoch": 2,
            "dataset_selection_id": "selection-lock-test",
            "code_sha": "a" * 40,
        },
    )
    _write(
        scoreboard_path,
        {
            "schema_version": "hypersmart.economic_family_scoreboards.v2",
            "families": {"copy_vault": {"net_pnl_usd": 1.0, "closed_positions": 1}},
            "paper_read_only": True,
            "real_execution": False,
        },
    )
    output_path.write_text("{}\n", encoding="utf-8")

    lock_state = {"held": False, "path": None, "writes": 0}

    class _ObservedLock:
        def __init__(self, path):
            self.path = Path(path)

        def __enter__(self):
            assert lock_state["held"] is False
            lock_state["held"] = True
            lock_state["path"] = self.path
            return self

        def __exit__(self, *_exc):
            lock_state["held"] = False

    load = improvement._load

    def guarded_load(path):
        if Path(path).resolve() == output_path.resolve():
            assert lock_state["held"] is True
        return load(path)

    atomic_write = improvement._write_json_atomic

    def guarded_atomic_write(path, payload):
        assert lock_state["held"] is True
        lock_state["writes"] += 1
        return atomic_write(path, payload)

    monkeypatch.setattr(improvement, "SingleWriterFileLock", _ObservedLock)
    monkeypatch.setattr(improvement, "_load", guarded_load)
    monkeypatch.setattr(improvement, "_write_json_atomic", guarded_atomic_write)

    assert (
        improvement.main(
            [
                "--campaign-manifest",
                str(manifest_path),
                "--scoreboard",
                str(scoreboard_path),
                "--evidence-tag",
                "unit-test",
                "--repository",
                "local/test",
                "--unit-id",
                "0",
                "--output",
                str(output_path),
            ]
        )
        == 0
    )

    assert lock_state["held"] is False
    assert lock_state["path"] == _lock_path_for(output_path)
    assert lock_state["writes"] == 1
    ledger = json.loads(output_path.read_text(encoding="utf-8"))
    assert ledger["schema"] == "alina.economic_improvement_ledger.v3"
