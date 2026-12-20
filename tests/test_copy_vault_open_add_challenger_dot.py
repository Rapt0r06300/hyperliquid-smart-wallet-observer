import copy
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "copy_vault_open_add_challenger_dot",
    Path(__file__).resolve().parents[1] / "tools" / "copy_vault_open_add_challenger_dot.py")
challenger = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(challenger)
frozen = challenger.frozen
WINDOW = dict(start_ms=10, end_ms=100, minimum_leader_fill_notional_usd=100,
              signed_depth_imbalance_minimum=0.25)


def row(action, coin="BTC", ts=20, notional=120):
    return {"metaorder_id": action + coin, "action": "ADD", "coin": coin, "signal_ts_ms": ts,
            "test_notional": notional, "member_events": [{"action": action}]}


def test_add_witness_and_open_share_checks_remain_distinct(monkeypatch):
    books = {"BTC": [{}], "ETH": [{}]}
    rows = [row("OPEN"), row("ADD"), row("OPEN", notional=60), row("ADD", coin="ETH")]
    original = copy.deepcopy(rows)
    monkeypatch.setattr(frozen, "_reference_depth_features", lambda *a, **k: (0.5, 500))
    monkeypatch.setattr(frozen, "_first_fill_notional_usd", lambda row: row["test_notional"])
    result = challenger.compare_eligibility(rows, books, **WINDOW)
    assert rows == original
    assert result["eligibility_counts"] == {"OPEN": 1, "ADD": 1}
    assert result["candidate_identity"] == {"OPEN": ["OPENBTC"], "ADD": ["ADDBTC"]}
    assert result["audits"]["OPEN"]["LEADER_FILL_NOTIONAL_REJECTED"] == 1
    assert not result["pnl_calculated"] and not result["execution_enabled"]
    candidates, audit = frozen._segment_candidates(rows[:2], books, **WINDOW)
    assert [r["metaorder_id"] for r in candidates] == ["ADDBTC"]
    assert audit["NON_ADD_REJECTED"] == 1


def test_refuses_unmatched_and_malformed():
    books = {"BTC": [{}], "ETH": [{}]}
    for rows in ([row("OPEN"), row("ADD", "ETH")], [row("OPEN", ts=True), row("ADD")]):
        result = challenger.compare_eligibility(rows, books, **WINDOW)
        assert result["status"].startswith("REFUSED")


def test_open_and_add_refuse_missing_causal_depth(monkeypatch):
    monkeypatch.setattr(frozen, "_reference_depth_features", lambda *a, **k: None)
    result = challenger.compare_eligibility([row("OPEN"), row("ADD")], {"BTC": [{}]}, **WINDOW)
    assert result["eligibility_counts"] == {"OPEN": 0, "ADD": 0}
    assert all(v["REFERENCE_DEPTH_FEATURE_UNMEASURABLE"] == 1 for v in result["audits"].values())
