import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "candle_coverage_dot", Path(__file__).resolve().parents[1] / "tools/candle_coverage_dot.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
S = 60_000


def bar(t, **fields):
    row = dict(coin="BTC", interval="1m", open_ts_ms=t, close_ts_ms=t + S - 1,
               source="HYPERLIQUID_CANDLE_SNAPSHOT", fetched_at_ms=t + S,
               open=1, high=2, low=1, close=2, volume=10)
    return dict(row, **fields)


def check(*rows, **kw):
    return module.plan(map(json.dumps, rows), **dict(
        dict(market="BTC", interval="1m", begin_ms=S, end_ms=5*S, as_of_ms=5*S), **kw))


def test_closed_holes_and_official_contiguous_requests():
    r = check(bar(S), bar(4*S))
    assert r["closed_buckets_verified"] == 2
    assert r["repair_plan"] == [{"type": "candleSnapshot", "req": {
        "coin": "BTC", "interval": "1m", "startTime": 2*S, "endTime": 4*S-1}}]
    assert not r["ticks_used"] and not r["data_written"]


def test_duplicate_and_conflict_quarantine_buckets():
    r = check(bar(S), bar(S), bar(2*S), bar(2*S, volume=3), bar(3*S), bar(4*S))
    assert r["refusals"] == {"DUPLICATE": 1, "CONFLICT": 1}
    assert r["closed_buckets_verified"] == 2
    assert r["missing_or_conflicted_buckets"] == 2


def test_live_partial_legacy_and_final_are_not_equivalent():
    r = check(bar(S, source="HYPERLIQUID_CANDLE_WS", received_at_ms=2*S-1, is_final=True),
              bar(2*S, source="HYPERLIQUID_CANDLE_WS", received_at_ms=3*S, is_final=True),
              bar(3*S, source=None), bar(4*S), as_of_ms=4*S)
    assert r["closed_buckets_verified"] == 1
    assert r["not_yet_closed_buckets"] == 1
    assert r["refusals"] == {"WS_PARTIAL_OR_FINALITY_UNPROVEN": 1,
                             "OFFICIAL_FINALITY_UNPROVEN": 1, "OPEN_AT_AUDIT_TIME": 1}


def test_truncated_scan_and_retention():
    r = check(bar(S), scan_complete=False)
    assert r["repair_plan"] == [] and not r["coverage_verified"]
    assert check(as_of_ms=5_010*S)["outside_recent_official_window"] == 4


def test_complete_and_wrong_market_or_timeframe():
    r = check(*(bar(t*S) for t in range(1, 5)), bar(S, coin="ETH"), bar(S, interval="5m"))
    assert r["coverage_verified"] and not r["repair_plan"]
