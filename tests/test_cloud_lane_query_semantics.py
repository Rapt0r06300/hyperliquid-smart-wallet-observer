from __future__ import annotations

import json

from tools.audit_daily_cloud_coverage import aggregate_day
from tools.collect_cloud_lane_evidence import DAY_MS, inspect_file


def _poll_row(start: int, end: int, *, semantics: str = "INCLUSIVE_MS_V1") -> dict:
    return {
        "vault": "0xabc",
        "window_start_ms": start,
        "window_end_ms": end,
        "query_interval_semantics": semantics,
        "status": "COMPLETE",
        "coverage_eligible": True,
        "fills": 0,
        "activity_status": "EMPTY_RESPONSE",
    }


def _receipt(file: dict, day: int) -> dict:
    return {
        "schema": "alina.cloud_lane_observation.v1",
        "collector": "userfills_poll",
        "lane": 0,
        "run_id": "test-run",
        "run_attempt": "1",
        "paper_read_only": True,
        "real_execution": False,
        "process_status": "FINISHED",
        "started_at_ms": day,
        "finished_at_ms": day + DAY_MS,
        "files": [file],
    }


def test_adjacent_inclusive_poll_windows_cover_the_full_utc_day(tmp_path) -> None:
    day = 1_800_000_000_000 // DAY_MS * DAY_MS
    boundary = day + DAY_MS // 2
    path = tmp_path / "poll_lane_coverage.ndjson"
    path.write_text(
        "\n".join(json.dumps(row) for row in (
            _poll_row(day, boundary - 1),
            _poll_row(boundary, day + DAY_MS - 1),
        )) + "\n",
        encoding="utf-8",
    )

    daily = aggregate_day([_receipt(inspect_file(path), day)], day)
    coverage = daily["rest_query_coverage_by_wallet"]["0xabc"]
    assert coverage["covered_ms"] == DAY_MS
    assert coverage["missing_intervals_ms"] == []
    assert coverage["activity"]["completed_queries"] == 2
    assert coverage["activity"]["empty_responses"] == 2


def test_real_one_millisecond_gap_is_preserved_and_legacy_bounds_are_not_credited(tmp_path) -> None:
    day = 1_800_000_000_000 // DAY_MS * DAY_MS
    boundary = day + DAY_MS // 2
    path = tmp_path / "poll_lane_coverage.ndjson"
    path.write_text(
        "\n".join(json.dumps(row) for row in (
            _poll_row(day, boundary - 2),
            _poll_row(boundary, day + DAY_MS - 1),
            _poll_row(day, day + DAY_MS - 1, semantics=""),
        )) + "\n",
        encoding="utf-8",
    )

    daily = aggregate_day([_receipt(inspect_file(path), day)], day)
    coverage = daily["rest_query_coverage_by_wallet"]["0xabc"]
    assert coverage["missing_intervals_ms"] == [[boundary - 1, boundary]]
    assert coverage["activity"]["completed_queries"] == 2
    assert daily["invalid_receipts_or_fields"] >= 1
