"""Daily cloud-lane observation audit (read-only, not a SAFE proof).

Downloads only small coverage receipts, not market payloads. An absent, delayed,
failed or expired run cannot be treated as an observed day. The report never
promotes upstream event completeness or economic proof.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

if __package__:
    from .collect_cloud_lane_evidence import DAY_MS, merge_windows
else:
    from collect_cloud_lane_evidence import DAY_MS, merge_windows

WORKFLOWS = {
    "l2": ("copy-vault-l2-lanes.yml", 6),
    "market": ("copy-vault-market-lanes.yml", 4),
    "context": ("copy-vault-contexte-lanes.yml", 4),
    "userfills_ws": ("userfills-live-lanes.yml", 8),
    "userfills_poll": ("copy-vault-poll-lanes.yml", 12),
}


def _clip(start: Any, end: Any, day: int) -> list[int] | None:
    if type(start) is not int or type(end) is not int:
        return None
    a, b = max(day, start), min(day + DAY_MS, end)
    return [a, b] if a < b else None


def _missing(windows: list[list[int]], day: int) -> list[list[int]]:
    cursor = day
    gaps = []
    for a, b in merge_windows(windows):
        if a > cursor:
            gaps.append([cursor, a])
        cursor = max(cursor, b)
    if cursor < day + DAY_MS:
        gaps.append([cursor, day + DAY_MS])
    return gaps


def aggregate_day(receipts: list[dict[str, Any]], day: int) -> dict[str, Any]:
    if type(day) is not int or day < 0 or day % DAY_MS:
        raise ValueError("UTC day start required")
    lanes = {(collector, lane): [] for collector, (_, count) in WORKFLOWS.items()
             for lane in range(count)}
    streams: dict[tuple[str, str, str, str], int] = {}
    queries: dict[str, list[list[int]]] = {}
    configured: dict[str, set[str]] = {c: set() for c in WORKFLOWS}
    observed: dict[str, set[str]] = {c: set() for c in WORKFLOWS}
    scopes: dict[str, set[str]] = {c: set() for c in WORKFLOWS}
    seen: set[tuple[str, str, str, int]] = set()
    invalid = 0
    for receipt in receipts:
        if not isinstance(receipt, dict):
            invalid += 1
            continue
        collector, lane = receipt.get("collector"), receipt.get("lane")
        if (receipt.get("schema") != "alina.cloud_lane_observation.v1"
                or collector not in WORKFLOWS or type(lane) is not int
                or (collector, lane) not in lanes or receipt.get("paper_read_only") is not True
                or receipt.get("real_execution") is not False):
            invalid += 1
            continue
        key = (collector, str(receipt.get("run_id")), str(receipt.get("run_attempt")), lane)
        if key in seen:
            continue
        seen.add(key)
        window = _clip(receipt.get("started_at_ms"), receipt.get("finished_at_ms"), day)
        if window is None:
            continue
        if receipt.get("process_status") == "FINISHED":
            lanes[collector, lane].append(window)
        selection = receipt.get("selection")
        if isinstance(selection, dict):
            digest = selection.get("sha256")
            if isinstance(digest, str):
                scopes[collector].add(digest)
            for value in selection.get("configured_candidates") or []:
                if isinstance(value, str):
                    configured[collector].add(value if collector in {"l2", "market"} else value.lower())
        for file in receipt.get("files") or []:
            if not isinstance(file, dict) or file.get("present") is not True:
                continue
            if collector == "userfills_poll":
                invalid += max(0, int(file.get("invalid_complete_query_rows") or 0))
            name = Path(str(file.get("path", ""))).name
            for stream in file.get("per_stream") or []:
                if not isinstance(stream, dict) or stream.get("day_start_ms") != day:
                    continue
                vault, coin = stream.get("vault") or "", stream.get("coin") or ""
                if not isinstance(vault, str) or not isinstance(coin, str):
                    invalid += 1
                    continue
                try:
                    bits = int(stream.get("minute_bitmap_hex", ""), 16)
                except (TypeError, ValueError):
                    invalid += 1
                    continue
                if bits < 0 or bits.bit_length() > 1440:
                    invalid += 1
                    continue
                stream_key = (collector, name, vault, coin)
                streams[stream_key] = streams.get(stream_key, 0) | bits
                if bits:
                    observed[collector].add(coin if collector in {"l2", "market"} else vault)
            if collector == "userfills_poll" and name == "poll_lane_coverage.ndjson":
                by_wallet = file.get("complete_rest_query_windows_by_wallet") or {}
                if isinstance(by_wallet, dict):
                    for wallet, intervals in by_wallet.items():
                        if not isinstance(wallet, str) or not isinstance(intervals, list):
                            invalid += 1
                            continue
                        for interval in intervals:
                            if isinstance(interval, list) and len(interval) == 2:
                                clipped = _clip(interval[0], interval[1], day)
                                if clipped is not None:
                                    queries.setdefault(wallet, []).append(clipped)
    lane_rows = []
    for (collector, lane), windows in sorted(lanes.items()):
        gaps = _missing(windows, day)
        lane_rows.append({"collector": collector, "lane": lane,
                          "missing_process_ms": sum(b - a for a, b in gaps),
                          "missing_process_intervals_ms": gaps})
    return {
        "schema": "alina.cloud_lane_daily_observation.v1", "day_start_ms": day, "venue": "hyperliquid",
        "receipt_count": len(seen), "invalid_receipts_or_fields": invalid,
        "lanes": lane_rows,
        "streams": [{"collector": c, "file": f, "vault": v or None, "coin": s or None,
                     "observed_minutes": bits.bit_count(), "minutes_without_observed_row": 1440 - bits.bit_count()}
                    for (c, f, v, s), bits in sorted(streams.items())],
        "configured_candidates_without_observed_row": {
            c: sorted(configured[c] - observed[c]) for c in WORKFLOWS
        },
        "selection_sha256_by_collector": {c: sorted(values) for c, values in scopes.items()},
        "rest_query_coverage_by_wallet": {
            wallet: {"covered_ms": sum(b - a for a, b in merge_windows(windows)),
                     "missing_intervals_ms": _missing(windows, day),
                     "activity": _query_activity_for_wallet(receipts, wallet)}
            for wallet, windows in sorted(queries.items())
        },
        "source_continuity_proven": False, "complete_utc_days": [],
        "status": "UNMEASURABLE_SOURCE_CONTINUITY_NOT_PROVEN",
        "paper_read_only": True, "real_execution": False,
    }


def _query_activity_for_wallet(receipts: list[dict[str, Any]], wallet: str) -> dict[str, int]:
    totals: dict[str, int] = {}
    for receipt in receipts:
        if not isinstance(receipt, dict):
            continue
        for file in receipt.get("files") or []:
            if not isinstance(file, dict) or file.get("complete_rest_query_window_semantics") != "HALF_OPEN_MS_V1":
                continue
            activity = (file.get("rest_query_activity_by_wallet") or {}).get(wallet)
            if not isinstance(activity, dict):
                continue
            for name, value in activity.items():
                if type(value) is int and value >= 0:
                    totals[name] = totals.get(name, 0) + value
    return totals


def download_receipts(root: Path, day: dt.datetime, dest: Path, *, budget_s: int = 900):
    receipts, issues = [], []
    deadline = time.monotonic() + budget_s
    start = (day - dt.timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    end = (day + dt.timedelta(days=1, hours=2)).isoformat().replace("+00:00", "Z")

    def gh(args):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("receipt download budget exhausted")
        return subprocess.run(["gh", *args], cwd=root, capture_output=True, text=True,
                              timeout=min(60, remaining), check=False)

    for collector, (workflow, count) in WORKFLOWS.items():
        try:
            runs = gh(["run", "list", "--workflow", workflow, "--branch", "main",
                       "--created", f"{start}..{end}", "--limit", "50",
                       "--json", "databaseId,status,conclusion"])
            if runs.returncode:
                raise RuntimeError("run listing failed")
            listing = json.loads(runs.stdout)
            if not isinstance(listing, list):
                raise ValueError("invalid run listing")
            if len(listing) >= 50:
                issues.append({"collector": collector, "reason": "RUN_LIST_LIMIT"})
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            issues.append({"collector": collector, "reason": type(exc).__name__})
            continue
        for run in listing:
            if time.monotonic() >= deadline:
                issues.append({"collector": collector, "reason": "BUDGET_EXHAUSTED"})
                break
            rid = str(run.get("databaseId", ""))
            if not rid.isdecimal() or run.get("status") != "completed":
                issues.append({"collector": collector, "run_id": rid, "reason": "NOT_COMPLETED"})
                continue
            target = dest / collector / rid
            target.mkdir(parents=True, exist_ok=True)
            try:
                result = gh(["run", "download", rid, "--pattern", f"coverage-{collector}-shard-*",
                             "--dir", str(target)])
                if result.returncode:
                    raise RuntimeError("artifact download failed")
                found = set()
                for path in target.rglob("cloud_lane_observation.json"):
                    receipt = json.loads(path.read_text(encoding="utf-8"))
                    lane = receipt.get("lane")
                    if (receipt.get("run_id") != rid or receipt.get("collector") != collector
                            or type(lane) is not int or not 0 <= lane < count or lane in found):
                        raise ValueError("artifact binding mismatch")
                    found.add(lane)
                    receipts.append(receipt)
                if len(found) != count:
                    issues.append({"collector": collector, "run_id": rid,
                                   "reason": "MISSING_LANE_RECEIPTS", "found": sorted(found)})
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                issues.append({"collector": collector, "run_id": rid, "reason": type(exc).__name__})
    return receipts, issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--day", type=dt.date.fromisoformat,
                        default=dt.datetime.now(dt.UTC).date() - dt.timedelta(days=1))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    day = dt.datetime.combine(args.day, dt.time(), tzinfo=dt.UTC)
    if day.date() >= dt.datetime.now(dt.UTC).date():
        parser.error("only closed UTC days can be audited")
    with tempfile.TemporaryDirectory(prefix="alina_daily_lane_receipts_") as tmp:
        receipts, issues = download_receipts(args.root.resolve(), day, Path(tmp))
        report = aggregate_day(receipts, int(day.timestamp() * 1000))
    report["download_issues"] = issues
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(args.output)
    print(json.dumps({"day": args.day.isoformat(), "receipt_count": report["receipt_count"],
                      "lanes_with_process_gaps": sum(r["missing_process_ms"] > 0 for r in report["lanes"]),
                      "download_issues": len(issues), "source_continuity_proven": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
