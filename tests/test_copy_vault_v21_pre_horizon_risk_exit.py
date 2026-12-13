"""D79 — a real early risk close can precede a missing fixed-horizon book."""

from __future__ import annotations

from hl_observer.backtesting import copy_vault_v21_frozen as v21


def _book(ts_ms: int, bid: float, ask: float, *, epoch: int = 0) -> dict:
    return {
        "coin": "BTC",
        "ts_ms": ts_ms,
        "exchange_ts_ms": ts_ms,
        "received_at_ms": ts_ms,
        "bid": bid,
        "ask": ask,
        "capacity_usd": 1_000.0,
        "bids5": [[bid, 20.0]],
        "asks5": [[ask, 20.0]],
        "source_line": ts_ms,
        "causal_observation": True,
        "connection_id": f"session-{epoch}",
        "l2_gap_epoch": epoch,
    }


def _candidate() -> dict:
    return {
        "metaorder_id": "d79-metaorder",
        "vault": "leader-a",
        "coin": "BTC",
        "direction": 1,
        "signal_ts_ms": 100_000,
        "signed_reference_depth_imbalance": 0.2,
        "reference_two_sided_capacity_usd": 1_000.0,
        "member_events": [{"action": "ADD", "taille_usd": 100.0}],
    }


def _params(*, stop_bps: float = 40.0, target_bps: float = 40.0) -> dict:
    return {
        "horizon_ms": 900_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 2,
        "daily_profit_lock_usd": v21.NO_PROFIT_CEILING_USD,
        "core_notional_usd": 50.0,
        "probe_notional_usd": 25.0,
        "stop_loss_bps": stop_bps,
        "take_profit_bps": target_bps,
    }


def _settle(books: list[dict], *, stop_bps: float = 40.0, target_bps: float = 40.0):
    return v21._settle(
        [_candidate()],
        {"BTC": books},
        segment="validation",
        params=_params(stop_bps=stop_bps, target_bps=target_bps),
    )


def test_missing_horizon_keeps_executable_stop_and_paired_placebo_target():
    books = [
        _book(100_000, 99.99, 100.01),
        _book(160_000, 100.00, 100.02),
        _book(170_000, 98.80, 98.82),
    ]

    trades, placebos, audit = _settle(books)

    assert len(trades) == len(placebos) == 1
    assert trades[0]["exit_ts_ms"] == placebos[0]["exit_ts_ms"] == 170_000
    assert trades[0]["risk_exit_trigger"] == "EXECUTABLE_NET_STOP"
    assert placebos[0]["risk_exit_trigger"] == "EXECUTABLE_NET_TAKE_PROFIT"
    assert trades[0]["net_pnl_usd"] < 0.0 < placebos[0]["net_pnl_usd"]
    assert trades[0]["actual_pre_horizon_risk_seed_used"] is True
    assert placebos[0]["placebo_pre_horizon_risk_seed_used"] is True
    assert audit["ACTUAL_PRE_HORIZON_RISK_SEED_USED"] == 1
    assert audit["PLACEBO_PRE_HORIZON_RISK_SEED_USED"] == 1


def test_missing_horizon_keeps_executable_target_and_paired_placebo_stop():
    books = [
        _book(100_000, 99.99, 100.01),
        _book(160_000, 100.00, 100.02),
        _book(170_000, 101.20, 101.22),
    ]

    trades, placebos, _audit = _settle(books)

    assert len(trades) == len(placebos) == 1
    assert trades[0]["exit_ts_ms"] == placebos[0]["exit_ts_ms"] == 170_000
    assert trades[0]["risk_exit_trigger"] == "EXECUTABLE_NET_TAKE_PROFIT"
    assert placebos[0]["risk_exit_trigger"] == "EXECUTABLE_NET_STOP"
    assert placebos[0]["net_pnl_usd"] < 0.0 < trades[0]["net_pnl_usd"]


def test_missing_horizon_and_no_risk_trigger_rejects_both_branches():
    books = [
        _book(100_000, 99.99, 100.01),
        _book(160_000, 100.00, 100.02),
        _book(170_000, 100.00, 100.02),
    ]

    trades, placebos, audit = _settle(books, stop_bps=5_000.0, target_bps=5_000.0)

    assert trades == [] and placebos == []
    assert audit["PAIRED_PRE_HORIZON_EPISODE_REJECTED"] == 1
    assert audit["ACTUAL_PRE_HORIZON_CLOSE_UNRESOLVED_LIFECYCLE_FALLBACK"] == 1
    assert audit["PLACEBO_PRE_HORIZON_CLOSE_UNRESOLVED_LIFECYCLE_FALLBACK"] == 1


def test_one_missing_counterfactual_close_invalidates_pair_and_preserves_branch_reason():
    books = [
        _book(100_000, 99.99, 100.01),
        _book(160_000, 100.00, 100.02),
        _book(170_000, 98.80, 98.82),
    ]

    trades, placebos, audit = _settle(books, stop_bps=40.0, target_bps=5_000.0)

    assert trades == [] and placebos == []
    assert audit["ACTUAL_PRE_HORIZON_RISK_SEED_USED"] == 1
    assert audit["PLACEBO_PRE_HORIZON_RISK_SEED_USED"] == 1
    assert audit["PLACEBO_PRE_HORIZON_CLOSE_UNRESOLVED_LIFECYCLE_FALLBACK"] == 1
    assert audit["PAIRED_PRE_HORIZON_EPISODE_REJECTED"] == 1


def test_gap_before_trigger_refuses_pair_without_stitching_sessions():
    books = [
        _book(100_000, 99.99, 100.01),
        _book(160_000, 100.00, 100.02),
        _book(170_000, 98.80, 98.82, epoch=1),
    ]

    trades, placebos, audit = _settle(books)

    assert trades == [] and placebos == []
    assert audit["INCOMPLETE_EPISODE_REJECTED"] == 1
    assert audit["ACTUAL_PROVENANCE_REFUSAL_STALE_OR_MISSING_EXIT_BOOK"] == 1
    assert audit["PLACEBO_PROVENANCE_REFUSAL_STALE_OR_MISSING_EXIT_BOOK"] == 1
    assert audit["ACTUAL_PRE_HORIZON_SEED_REFUSAL_L2_CONNECTION_GAP_CROSSED"] == 1
    assert audit["PLACEBO_PRE_HORIZON_SEED_REFUSAL_L2_CONNECTION_GAP_CROSSED"] == 1


def test_gap_after_successful_early_trigger_does_not_invalidate_closed_pair():
    books = [
        _book(100_000, 99.99, 100.01),
        _book(160_000, 100.00, 100.02),
        _book(170_000, 98.80, 98.82),
        _book(180_000, 98.70, 98.72, epoch=1),
    ]

    trades, placebos, _audit = _settle(books)

    assert len(trades) == len(placebos) == 1
    assert trades[0]["exit_ts_ms"] == placebos[0]["exit_ts_ms"] == 170_000
