"""Read-only UTC OHLCV coverage and official history repair planning."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
from itertools import islice
from pathlib import Path
from decimal import Decimal, InvalidOperation

MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
           "1h": 60, "2h": 120, "4h": 240, "8h": 480, "12h": 720, "1d": 1440}
MAX_BUCKETS = 100_000
REQUEST_LIMIT = 4_000
HYPERLIQUID_INFO = "https://api.hyperliquid.xyz/info"


def _ms(value):
    if type(value) is not int or value < 0:
        raise ValueError("invalid timestamp in milliseconds")
    return value


def _ohlcv(row):
    fields = ("open", "high", "low", "close", "volume")
    aliases = ("o", "h", "l", "c", "v")
    try:
        values = tuple(Decimal(str(row[k] if k in row else row[a]))
                       for k, a in zip(fields, aliases, strict=True))
    except (KeyError, InvalidOperation):
        raise ValueError("invalid OHLCV") from None
    if not all(x.is_finite() for x in values):
        raise ValueError("nonfinite OHLCV")
    o, h, low, c, volume = values
    if low <= 0 or volume < 0 or not low <= min(o, c) <= max(o, c) <= h:
        raise ValueError("impossible OHLCV")
    return values


def valider_page_officielle(rows, *, market, interval, begin_ms, end_ms, as_of_ms):
    """Validate native candles before a parser can discard identity or invent volume."""
    if interval not in MINUTES or not isinstance(market, str) or not market:
        raise ValueError("unsupported candle route")
    begin, end, as_of = map(_ms, (begin_ms, end_ms, as_of_ms))
    if begin > end or not isinstance(rows, list) or len(rows) > 5_001:
        raise ValueError("invalid candle page")
    step = MINUTES[interval] * 60_000
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("s") != market or row.get("i") != interval:
            raise ValueError("candle market or interval mismatch")
        start, close = _ms(row.get("t")), _ms(row.get("T"))
        if not begin <= start <= end or start % step or close != start + step - 1:
            raise ValueError("invalid candle boundaries")
        if close >= as_of or start in seen:
            raise ValueError("unclosed or duplicate candle")
        if any(isinstance(row.get(k), bool) or len(str(row.get(k))) > 64
               for k in ("o", "h", "l", "c", "v")) or any(
                k not in row for k in ("o", "h", "l", "c", "v")):
            raise ValueError("missing or invalid OHLCV")
        values = _ohlcv({k: row[k] for k in ("o", "h", "l", "c", "v")})
        # The existing backfill stores floats. Reject overflow and underflow
        # before conversion can turn a native value into infinity or zero.
        if any(not math.isfinite(float(v)) or (v != 0 and float(v) == 0) for v in values):
            raise ValueError("OHLCV outside backfill numeric range")
        seen.add(start)
    return rows


def empreinte_native(row):
    """Hash of canonical parsed JSON, not of the original HTTP response bytes."""
    data = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _repair_ranges(holes, *, step, market, interval):
    ranges = []
    for open_ms in holes:
        if (ranges and ranges[-1]["endTime"] + 1 == open_ms
                and (open_ms - ranges[-1]["startTime"]) // step < REQUEST_LIMIT):
            ranges[-1]["endTime"] = open_ms + step - 1
        else:
            ranges.append({"coin": market, "interval": interval,
                           "startTime": open_ms, "endTime": open_ms + step - 1})
    return [{"type": "candleSnapshot", "req": r} for r in ranges]


def plan(lines, *, market, interval, begin_ms, end_ms, as_of_ms, scan_complete=True):
    """Treat legacy timestamps as unproven, not as evidence of a closed final bar."""
    if interval not in MINUTES or not isinstance(market, str) or not market.strip():
        raise ValueError("unsupported market or timeframe")
    step = MINUTES[interval] * 60_000
    begin, end, as_of = map(_ms, (begin_ms, end_ms, as_of_ms))
    if begin % step or end % step or begin >= end or (end - begin) // step > MAX_BUCKETS:
        raise ValueError("bounds must be aligned UTC buckets (begin inclusive, end exclusive)")
    closed_end = min(end, as_of // step * step)
    accepted = {}
    suspect = set()
    refused = Counter()
    for line in lines:
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("row is not an object")
            if row.get("coin") != market or row.get("interval", interval) != interval:
                continue
            start = _ms(row.get("open_ts_ms", row.get("t_ms")))
            if not begin <= start < end:
                continue
            if start % step:
                refused["MISALIGNED_BUCKET"] += 1
                continue
            if start >= closed_end:
                refused["OPEN_AT_AUDIT_TIME"] += 1
                continue
            if row.get("close_ts_ms", start + step - 1) != start + step - 1:
                refused["BAD_CLOSE_TIMESTAMP"] += 1
                continue
            origin = row.get("source")
            if origin == "HYPERLIQUID_CANDLE_WS":
                ts = _ms(row.get("received_at_ms"))
                if ts < start + step or row.get("is_final") is not True:
                    refused["WS_PARTIAL_OR_FINALITY_UNPROVEN"] += 1
                    continue
            elif origin == "HYPERLIQUID_CANDLE_SNAPSHOT":
                ts = _ms(row.get("fetched_at_ms"))
                if ts < start + step:
                    refused["SNAPSHOT_BEFORE_CLOSE"] += 1
                    continue
            elif origin in (f"REST_BACKFILL_{interval.upper()}",
                            f"REST_BACKFILL_COMPTANT_{interval.upper()}"):
                ts = _ms(row.get("fetched_at_ms"))
                native = row.get("source_native")
                if (row.get("data_origin") != "EXTERNAL_HISTORICAL"
                        or row.get("causal_observation") is not False
                        or row.get("causal_forward_eligible") is not False
                        or row.get("source_native_endpoint") != HYPERLIQUID_INFO
                        or row.get("source_native_encoding") != "CANONICAL_JSON_UTF8_V1"
                        or not isinstance(native, dict)
                        or row.get("source_native_sha256") != empreinte_native(native)):
                    refused["HISTORICAL_PROVENANCE_UNPROVEN"] += 1
                    continue
                valider_page_officielle([native], market=market, interval=interval,
                                         begin_ms=start, end_ms=start, as_of_ms=ts)
                # The backfill stores floats. Compare against exactly that
                # representation while retaining and hashing the native values.
                native_values = _ohlcv({k: native[k] for k in ("o", "h", "l", "c", "v")})
                if tuple(Decimal(str(float(v))) for v in native_values) != _ohlcv(row):
                    refused["NATIVE_OHLCV_MISMATCH"] += 1
                    continue
            else:
                refused["OFFICIAL_FINALITY_UNPROVEN"] += 1
                continue
            if ts > as_of:
                refused["AFTER_AUDIT_AS_OF"] += 1
                continue
            values = _ohlcv(row)
            if start in accepted:
                refused["DUPLICATE" if values == accepted[start] else "CONFLICT"] += 1
                suspect.add(start)
                continue
            accepted[start] = values
        except (ValueError, KeyError, TypeError):
            refused["MALFORMED"] += 1
    holes = [t for t in range(begin, closed_end, step) if t not in accepted or t in suspect]
    # The most recent 5000 candidate starts are only a requestable window, not a proof
    # that the provider actually has each bucket. Keep unavailable history explicit.
    oldest = (as_of // step - 4_999) * step
    repairable = [t for t in holes if t >= oldest]
    return {"market": market, "timeframe": interval, "input_scan_complete": scan_complete,
            "coverage_verified": scan_complete and closed_end == end and not holes and not refused["MALFORMED"],
            "closed_buckets_expected": len(range(begin, closed_end, step)),
            "closed_buckets_verified": len(accepted) - len(suspect),
            "missing_or_conflicted_buckets": len(holes), "not_yet_closed_buckets": (end - max(begin, closed_end)) // step,
            "outside_recent_official_window": len(holes) - len(repairable),
            "refusals": dict(refused),
            "repair_plan": _repair_ranges(repairable, step=step, market=market, interval=interval) if scan_complete else [],
            "ticks_used": False, "data_written": False, "network_used": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path)
    parser.add_argument("--market", required=True)
    parser.add_argument("--interval", required=True)
    for name in ("begin-ms", "end-ms", "as-of-ms", "max-lines"):
        parser.add_argument("--" + name, type=int, required=name != "max-lines")
    args = parser.parse_args()
    if args.max_lines is not None and args.max_lines <= 0:
        parser.error("--max-lines must be positive")
    with args.jsonl.open("rb") as stream:
        result = plan(stream if args.max_lines is None else islice(stream, args.max_lines),
                      market=args.market, interval=args.interval, begin_ms=args.begin_ms,
                      end_ms=args.end_ms, as_of_ms=args.as_of_ms, scan_complete=args.max_lines is None)
    print(json.dumps(result, indent=2))
    return 0 if result["coverage_verified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
