"""Bounded public OHLCV repair: write a new verified complement, never overwrite."""
from __future__ import annotations

import argparse
import hashlib
from itertools import chain
import json
import os
from pathlib import Path
import tempfile
import time
import urllib.request

from candle_coverage_dot import MINUTES, _ms, _ohlcv, plan

URL = "https://api.hyperliquid.xyz/info"
MAX_REQUESTS = 8
MAX_BARS = 240
MAX_RESPONSE_BYTES = 512 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _official(payload):
    request = urllib.request.Request(
        URL, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.build_opener(_NoRedirect()).open(request, timeout=15) as stream:
        if stream.geturl() != URL:
            raise ValueError("unexpected official endpoint redirect")
        raw = stream.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("official response too large")
    return json.loads(raw)


def _windows(gap_plan, now_ms):
    if (gap_plan.get("input_scan_complete") is not True
            or gap_plan.get("coverage_verified") is not False):
        raise ValueError("a complete, unresolved gap scan is required")
    refusals = gap_plan.get("refusals")
    if not isinstance(refusals, dict) or any(
        refusals.get(k) for k in ("DUPLICATE", "CONFLICT", "MALFORMED",
                                  "MISALIGNED_BUCKET", "BAD_CLOSE_TIMESTAMP")
    ):
        raise ValueError("resolve source integrity errors separately")
    coin, interval = gap_plan.get("market"), gap_plan.get("timeframe")
    if not isinstance(coin, str) or not coin.strip() or interval not in MINUTES:
        raise ValueError("unsupported route")
    requests = gap_plan.get("repair_plan")
    if not isinstance(requests, list) or not 1 <= len(requests) <= MAX_REQUESTS:
        raise ValueError("no bounded official gaps to repair")
    step = MINUTES[interval] * 60_000
    windows = []
    oldest = (now_ms // step - 4_999) * step
    for payload in requests:
        if (not isinstance(payload, dict) or set(payload) != {"type", "req"}
                or payload["type"] != "candleSnapshot" or not isinstance(payload["req"], dict)):
            raise ValueError("not a candleSnapshot request")
        req = payload["req"]
        if (set(req) != {"coin", "interval", "startTime", "endTime"}
                or req["coin"] != coin or req["interval"] != interval):
            raise ValueError("market or timeframe mismatch")
        start, stop = _ms(req["startTime"]), _ms(req["endTime"]) + 1
        if start % step or stop % step or not oldest <= start < stop <= now_ms:
            raise ValueError("outside supported closed UTC window")
        windows.append((start, stop))
    windows.sort()
    if any(a[1] > b[0] for a, b in zip(windows, windows[1:])):
        raise ValueError("duplicate or overlapping targets")
    count = sum((stop - start) // step for start, stop in windows)
    outside = _ms(gap_plan.get('outside_recent_official_window'))
    expected = _ms(gap_plan.get('missing_or_conflicted_buckets'))
    if not (1 <= count <= MAX_BARS
            and count + outside
            == expected):
        raise ValueError("inconsistent or excessive official target count")
    return coin, interval, step, windows


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _readback(package, coin, interval, windows, step, asof):
    if package["sha256_rows"] != hashlib.sha256(_canonical(package["rows"])).hexdigest():
        raise ValueError("read-back digest mismatch")
    rows = package["rows"]
    expected = list(chain.from_iterable(range(lo, hi, step) for lo, hi in windows))
    if [r["open_ts_ms"] for r in rows] != expected:
        raise ValueError("read-back buckets do not equal requested UTC buckets")
    by_start = {r["open_ts_ms"]: r for r in rows}
    for lo, hi in windows:
        subset = (_canonical(by_start[t]) for t in range(lo, hi, step))
        report = plan(subset, market=coin, interval=interval, begin_ms=lo, end_ms=hi, as_of_ms=asof)
        if not report["coverage_verified"]:
            raise ValueError("strict read-back coverage check failed")


def repair(gap_plan, output, *, fetch=_official, clock_ms=lambda: time.time_ns() // 1_000_000):
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    coin, interval, step, windows = _windows(gap_plan, _ms(clock_ms()))
    rows = []
    for lo, hi in windows:
        payload = {"type": "candleSnapshot", "req": {
            "coin": coin, "interval": interval, "startTime": lo, "endTime": hi - 1}}
        raw = fetch(payload)
        fetched = _ms(clock_ms())
        if not isinstance(raw, list):
            raise ValueError("invalid official response")
        items = {}
        for r in raw:
            if not isinstance(r, dict):
                raise ValueError("invalid official row")
            t = _ms(r.get("t"))
            if (t in items or not lo <= t < hi or t % step or r.get("s") != coin
                    or r.get("i") != interval or _ms(r.get("T")) != t + step - 1
                    or t + step > fetched):
                raise ValueError("duplicate, conflicting, partial, or out-of-scope official row")
            values = _ohlcv(r)
            items[t] = dict(coin=coin, interval=interval, open_ts_ms=t, close_ts_ms=r["T"],
                            source="HYPERLIQUID_CANDLE_SNAPSHOT", fetched_at_ms=fetched,
                            **dict(zip(("open", "high", "low", "close", "volume"), map(str, values), strict=True)))
        if sorted(items) != list(range(lo, hi, step)):
            raise ValueError("official response does not cover every requested bucket")
        rows.extend(items[t] for t in sorted(items))
    package = {"schema": "alina.ohlcv.official.complement.v1", "market": coin,
               "timeframe": interval, "windows_utc_ms_half_open": windows, "rows": rows,
               "sha256_rows": hashlib.sha256(_canonical(rows)).hexdigest(), "paper_only": True}
    asof = _ms(clock_ms())
    _readback(package, coin, interval, windows, step, asof)
    raw = _canonical(package) + b"\n"
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        # Atomic exclusive publication: even a concurrent writer cannot clobber a complement.
        disk_raw = temp.read_bytes()
        if disk_raw != raw:
            raise ValueError("staged complement differs on disk")
        _readback(json.loads(disk_raw), coin, interval, windows, step, asof)
        os.link(temp, output)
        published_raw = output.read_bytes()
        if published_raw != raw:
            raise ValueError("published complement differs on disk")
        _readback(json.loads(published_raw), coin, interval, windows, step, asof)
    finally:
        temp.unlink(missing_ok=True)
    return {"bars_read_back": len(rows), "sha256_rows": package["sha256_rows"],
            "sha256_complement": hashlib.sha256(raw).hexdigest(),
            "official_endpoint": URL, "source_files_overwritten": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gap_plan", type=Path)
    parser.add_argument("new_complement", type=Path)
    parser.add_argument("--execute", action="store_true", required=True)
    args = parser.parse_args()
    print(json.dumps(repair(json.loads(args.gap_plan.read_bytes()), args.new_complement), indent=2))


if __name__ == "__main__":
    main()
