"""Regression tests for observed cloud coverage, never a proxy for full source continuity."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from tools.audit_daily_cloud_coverage import aggregate_day
from tools.collect_cloud_lane_evidence import DAY_MS, inspect_file, make_receipt, merge_windows
from tools.fusionner_fills_lanes import _frais_et_causal, _normaliser_horloges
from tools.telecharger_fills_lanes_github import verifier_artefacts_recus


def test_observation_receipt_distinguishes_empty_missing_and_invalid_bytes(tmp_path: Path):
    tape = tmp_path / "tape.jsonl"
    day = 20000 * DAY_MS
    rows = [{"coin": "BTC", "received_at_ms": day + 1000},
            {"coin": "BTC", "received_at_ms": day + 61_000},
            {"coin": "BTC", "received_at_ms": day + 500},
            {"coin": "ETH", "received_at_ms": True}]
    tape.write_text("\n".join(json.dumps(row) for row in rows) + "\ninvalid\n", encoding="utf-8")
    result = inspect_file(tape)
    assert result["rows"] == 4 and result["invalid_json_rows"] == 1
    assert result["missing_identity_or_time"] == 1
    assert result["sha256"] == hashlib.sha256(tape.read_bytes()).hexdigest()
    btc = result["per_stream"][0]
    assert btc["observed_minutes"] == 2 and btc["out_of_order_observations"] == 1
    assert btc["max_in_order_observation_gap_ms"] == 60_000
    empty = tmp_path / "empty.jsonl"
    empty.touch()
    assert inspect_file(empty)["present"] is True
    assert inspect_file(empty)["rows"] == 0
    assert inspect_file(tmp_path / "missing.jsonl")["present"] is False


def test_requested_duration_never_certifies_source_continuity(tmp_path: Path):
    selection = tmp_path / "coins.json"
    selection.write_text('{"coins":["BTC"]}', encoding="utf-8")
    receipt = make_receipt(collector="l2", lane=0, shard_count=6, duration_s=4200,
                           started_ms=1000, finished_ms=4_201_000, returncode=0,
                           planned_timeout=False, selection=selection,
                           files=[tmp_path / "missing.jsonl"])
    assert receipt["process_status"] == "FINISHED"
    assert receipt["source_continuity_proven"] is False
    assert receipt["complete_utc_days"] == []
    assert receipt["selection"]["configured_candidates"] == ["BTC"]


def test_daily_union_does_not_bridge_even_one_millisecond(tmp_path: Path):
    day = 20000 * DAY_MS
    selection = tmp_path / "coins.json"
    selection.write_text('{"coins":["BTC","ETH"]}', encoding="utf-8")
    tape = tmp_path / "l2.jsonl"
    tape.write_text(json.dumps({"coin": "BTC", "received_at_ms": day + 1}) + "\n", encoding="utf-8")
    receipt = make_receipt(collector="l2", lane=0, shard_count=6, duration_s=4200,
                           started_ms=day, finished_ms=day + DAY_MS // 2, returncode=0,
                           planned_timeout=False, selection=selection, files=[tape])
    receipt.update(run_id="1", run_attempt="1")
    other = {**receipt, "run_id": "2", "started_at_ms": day + DAY_MS // 2 + 1,
             "finished_at_ms": day + DAY_MS}
    report = aggregate_day([receipt, receipt, other], day)
    lane = next(r for r in report["lanes"] if r["collector"] == "l2" and r["lane"] == 0)
    assert lane["missing_process_ms"] == 1
    assert report["receipt_count"] == 2
    assert report["configured_candidates_without_observed_row"]["l2"] == ["ETH"]
    assert report["complete_utc_days"] == []
    assert merge_windows([[1, 2], [2, 4], [5, 6]]) == [[1, 4], [5, 6]]


def test_poll_query_windows_only_include_pagination_complete_unsampled_windows(tmp_path: Path):
    day = 20000 * DAY_MS
    tape = tmp_path / "poll_lane_coverage.ndjson"
    # 11/12/2026 : contrat durci (collect_cloud_lane_evidence, 03:38) : une ligne COMPLETE déclare ses bornes INCLUSIVES
    # (INCLUSIVE_MS_V1) et la fenêtre est rendue semi-ouverte [début, fin + 1). Même intention, exemple mis au contrat.
    rows = [{"vault": "0xabc", "status": "COMPLETE", "coverage_eligible": True, "query_interval_semantics": "INCLUSIVE_MS_V1",
             "window_start_ms": day, "window_end_ms": day + 999, "observed_at_ms": day + 1200},
            {"vault": "0xabc", "status": "COMPLETE", "coverage_eligible": False, "query_interval_semantics": "INCLUSIVE_MS_V1",
             "window_start_ms": day + 1000, "window_end_ms": day + 1999, "observed_at_ms": day + 2200},
            {"vault": "0xabc", "status": "INCOMPLETE", "coverage_eligible": True, "query_interval_semantics": "INCLUSIVE_MS_V1",
             "window_start_ms": day + 2000, "window_end_ms": day + 2999, "observed_at_ms": day + 3200}]
    tape.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    assert inspect_file(tape)["complete_rest_query_windows_by_wallet"] == {"0xabc": [[day, day + 1000]]}


def test_normalized_ws_clocks_not_discarded_and_snapshots_refused():
    row = {"source": "LIVE_WS", "ts_ms": 1000, "received_at_ms": 1100, "is_snapshot": False}
    assert _frais_et_causal(row, 100)
    assert _normaliser_horloges(row)["time"] == 1000
    assert _normaliser_horloges(row)["observed_at_ms"] == 1100
    assert not _frais_et_causal({**row, "time": 999}, 100)
    assert not _frais_et_causal({**row, "is_snapshot": True}, 100)


def test_integrity_mismatch_isolated_from_other_lane(tmp_path: Path):
    artifact = tmp_path / "l2-shard-0"
    artifact.mkdir()
    tape = artifact / "l2.jsonl"
    tape.write_bytes(b"modified")
    other = tmp_path / "l2-shard-1"
    other.mkdir()
    (other / "l2.jsonl").write_bytes(b"untouched")
    evidence = tmp_path / "coverage-l2-shard-0"
    evidence.mkdir()
    (evidence / "cloud_lane_observation.json").write_text(json.dumps({
        "schema": "alina.cloud_lane_observation.v1", "run_id": "123", "collector": "l2", "lane": 0,
        "files": [{"path": "runtime/data/l2.jsonl", "present": True,
                   "bytes": 8, "sha256": hashlib.sha256(b"original").hexdigest()}],
    }), encoding="utf-8")
    assert verifier_artefacts_recus(tmp_path, "123") == 1
    assert not artifact.exists()
    assert (other / "l2.jsonl").read_bytes() == b"untouched"
