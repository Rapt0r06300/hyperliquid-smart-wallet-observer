"""Evidence for GitHub-hosted collection lanes; observation is NOT certification.

The receipt binds the actual process window and input/output bytes to a run/attempt.
Minute occupancy and inter-observation gaps are diagnostics, never evidence of
complete upstream event delivery. No missing value is imputed and no file is
admitted to SAFE by this tool.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

MINUTE_MS = 60_000
DAY_MS = 86_400_000


def _timestamp(row: dict[str, Any]) -> int | None:
    for key in ("received_at_ms", "observed_at_ms", "recv_ts_ms"):
        value = row.get(key)
        if type(value) is int and value > 0:
            return value
    return None


def merge_windows(windows: list[list[int]]) -> list[list[int]]:
    """Union of exact half-open time intervals; never bridge an uncovered interval."""
    merged: list[list[int]] = []
    for start, end in sorted(windows):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def inspect_file(path: Path) -> dict[str, Any]:
    """Stream bytes once, keeping bounded per-entity/day occupancy, not all rows."""
    result: dict[str, Any] = {"path": path.as_posix(), "present": path.is_file()}
    if not result["present"]:
        return result
    digest = hashlib.sha256()
    size = rows = invalid = missing_identity_or_time = invalid_query_rows = 0
    streams: dict[tuple[str, str, int], dict[str, Any]] = {}
    query_windows: dict[str, list[list[int]]] = {}
    query_activity: dict[str, dict[str, Any]] = {}
    is_jsonl = path.suffix in {".jsonl", ".ndjson"}
    with path.open("rb") as handle:
        for line in handle:
            digest.update(line)
            size += len(line)
            if not is_jsonl:
                continue
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                invalid += 1
                continue
            if not isinstance(row, dict):
                invalid += 1
                continue
            rows += 1
            if path.name == "poll_lane_coverage.ndjson" and row.get("coverage_eligible") is True:
                start, end, wallet = row.get("window_start_ms"), row.get("window_end_ms"), row.get("vault")
                semantics = row.get("query_interval_semantics")
                if (type(start) is int and type(end) is int and 0 < start <= end
                        and isinstance(wallet, str) and wallet and row.get("status") == "COMPLETE"
                        and semantics == "INCLUSIVE_MS_V1"):
                    windows = query_windows.setdefault(wallet.lower(), [])
                    windows.append([start, end + 1])
                    if len(windows) >= 128:
                        query_windows[wallet.lower()] = merge_windows(windows)
                    activity = query_activity.setdefault(wallet.lower(), {
                        "completed_queries": 0, "empty_responses": 0, "raw_fills_read": 0,
                        "causal_fills_emitted": 0, "filtered_fills": 0,
                        "too_late_fills": 0, "already_covered_fills": 0,
                        "duplicate_fills": 0, "invalid_fills": 0,
                    })
                    def count(name: str, *fallbacks: str) -> int:
                        for key in (name, *fallbacks):
                            value = row.get(key)
                            if type(value) is int and value >= 0:
                                return value
                        return 0
                    activity["completed_queries"] += 1
                    activity["raw_fills_read"] += count("raw_fill_count", "fills")
                    activity["causal_fills_emitted"] += count("causal_fill_count")
                    activity["filtered_fills"] += count("filtered_fill_count")
                    activity["too_late_fills"] += count("too_late_fill_count")
                    activity["already_covered_fills"] += count("already_covered_fill_count")
                    activity["duplicate_fills"] += count("duplicate_in_poll_count")
                    activity["invalid_fills"] += count("invalid_fill_count", "invalid_rows")
                    if row.get("activity_status") == "EMPTY_RESPONSE" or count("raw_fill_count", "fills") == 0:
                        activity["empty_responses"] += 1
                elif row.get("status") == "COMPLETE":
                    invalid += 1
                    invalid_query_rows += 1
            ts = _timestamp(row)
            vault, coin = row.get("vault"), row.get("coin")
            vault = vault if isinstance(vault, str) else ""
            coin = coin if isinstance(coin, str) else ""
            if ts is None or not (vault or coin):
                missing_identity_or_time += 1
                continue
            day = ts // DAY_MS * DAY_MS
            key = (vault.lower(), coin, day)
            item = streams.setdefault(key, {
                "vault": vault.lower() or None, "coin": coin or None,
                "day_start_ms": day, "records": 0, "first_observed_ms": ts,
                "last_observed_ms": ts, "max_in_order_observation_gap_ms": 0,
                "out_of_order_observations": 0, "_minute_bits": 0,
            })
            if item["records"]:
                if ts < item["last_observed_ms"]:
                    item["out_of_order_observations"] += 1
                else:
                    item["max_in_order_observation_gap_ms"] = max(
                        item["max_in_order_observation_gap_ms"], ts - item["last_observed_ms"])
            item["records"] += 1
            item["first_observed_ms"] = min(item["first_observed_ms"], ts)
            item["last_observed_ms"] = max(item["last_observed_ms"], ts)
            item["_minute_bits"] |= 1 << ((ts - day) // MINUTE_MS)
    result.update(bytes=size, sha256=digest.hexdigest())
    if is_jsonl:
        per_stream = []
        for key in sorted(streams):
            item = streams[key]
            bits = item.pop("_minute_bits")
            item.update(observed_minutes=bits.bit_count(), minute_bitmap_hex=format(bits, "x"))
            per_stream.append(item)
        result.update(rows=rows, invalid_json_rows=invalid,
                      missing_identity_or_time=missing_identity_or_time, per_stream=per_stream)
        if path.name == "poll_lane_coverage.ndjson":
            result["invalid_complete_query_rows"] = invalid_query_rows
            result["complete_rest_query_windows_by_wallet"] = {
                wallet: merge_windows(windows) for wallet, windows in sorted(query_windows.items())
            }
            result["complete_rest_query_window_semantics"] = "HALF_OPEN_MS_V1"
            result["rest_query_activity_by_wallet"] = {
                wallet: values for wallet, values in sorted(query_activity.items())
            }
    return result


def make_receipt(*, collector: str, lane: int, shard_count: int, duration_s: int,
                 started_ms: int, finished_ms: int, returncode: int,
                 planned_timeout: bool, selection: Path, files: list[Path]) -> dict[str, Any]:
    inventory = [inspect_file(path) for path in files]
    scope = inspect_file(selection)
    if scope["present"]:
        try:
            raw = json.loads(selection.read_text(encoding="utf-8"))
            values = raw.get("coins" if collector in {"l2", "market"} else "vaults", []) if isinstance(raw, dict) else raw
            if isinstance(values, list):
                scope["configured_candidates"] = [v for v in values if isinstance(v, str) and v.strip()]
        except (OSError, ValueError, TypeError):
            scope["configured_candidates"] = None
    process_ok = returncode == 0 or (planned_timeout and returncode == 124)
    elapsed_ms = finished_ms - started_ms
    return {
        "schema": "alina.cloud_lane_observation.v1", "venue": "hyperliquid",
        "collector": collector, "lane": lane, "shard_count": shard_count,
        "run_id": os.environ.get("GITHUB_RUN_ID"), "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "code_sha": os.environ.get("GITHUB_SHA"), "selection": scope,
        "requested_duration_s": duration_s, "started_at_ms": started_ms,
        "finished_at_ms": finished_ms, "elapsed_ms": elapsed_ms,
        "exit_code": returncode, "planned_timeout": planned_timeout and returncode == 124,
        "process_status": "FINISHED" if process_ok and elapsed_ms >= duration_s * 1000 else "INCOMPLETE",
        "source_continuity_proven": False, "complete_utc_days": [],
        "coverage_status": "OBSERVATION_ONLY_NOT_SOURCE_CONTINUITY_PROOF",
        "files": inventory, "paper_read_only": True, "real_execution": False,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--collector", required=True)
    p.add_argument("--lane", type=int, required=True)
    p.add_argument("--shard-count", type=int, required=True)
    p.add_argument("--duration-s", type=int, required=True)
    p.add_argument("--selection", type=Path, required=True)
    p.add_argument("--file", type=Path, action="append", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--planned-timeout", action="store_true")
    p.add_argument("command", nargs=argparse.REMAINDER)
    args = p.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or not 0 <= args.lane < args.shard_count or not 10 <= args.duration_s <= 4500:
        p.error("invalid collection command, lane or duration")
    started = time.time_ns() // 1_000_000
    try:
        rc = subprocess.run(command, check=False).returncode
    except OSError as exc:
        print(f"collector startup failed: {type(exc).__name__}", flush=True)
        rc = 127
    finished = time.time_ns() // 1_000_000
    receipt = make_receipt(collector=args.collector, lane=args.lane, shard_count=args.shard_count,
                           duration_s=args.duration_s, started_ms=started, finished_ms=finished,
                           returncode=rc, planned_timeout=args.planned_timeout,
                           selection=args.selection, files=args.file)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.output.with_suffix(".tmp")
    tmp.write_text(json.dumps(receipt, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(args.output)
    return 0 if rc == 0 or (args.planned_timeout and rc == 124) else (rc if rc > 0 else 1)


if __name__ == "__main__":
    raise SystemExit(main())
