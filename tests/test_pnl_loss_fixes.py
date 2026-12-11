"""Fixes for the money-losing run (2026-06-25): AI sample ingestion now survives a
mid-write snapshot (was ingesting 0), and the catastrophe stop caps losers while letting
winners run. Pure / paper-only."""

from __future__ import annotations

import json

import pytest

from hl_observer.ml.ledger_extract import _read_snapshot_events, rows_outcomes_from_events
from hl_observer.ml.train_cli import run as train_cli_run
from hl_observer.paper_trading.sl_tp import HOLD, STOP_LOSS, SLTPConfig, evaluate_sl_tp
from hl_observer.paper_trading.sltp_runtime import apply_sltp_exits
from hl_observer.simulation.adaptive_paper_sizing import adaptive_paper_margin, realized_exit_pnls


def test_ai_ingest_salvages_truncated_snapshot(tmp_path):
    # a snapshot with a complete OPEN + CLOSE pair, then truncated mid-write (no closing braces)
    good = (
        '{"bot_simulation": {"ledger_events": [\n'
        '{"bot_replay_action":"PAPER_ENTRY_REPLAYED","matched_position_key":"w|ETH|LONG",'
        '"observed_at_ms":1000,"edge_remaining_bps":20,"signal_age_ms":2000,"consensus_wallets":2,'
        '"liquidity_score":0.6,"leader_score":70,"adverse_price_move_bps":0,"price_deviation_bps":1},\n'
        '{"bot_replay_action":"PAPER_CLOSE_REPLAYED","matched_position_key":"w|ETH|LONG",'
        '"observed_at_ms":5000,"estimated_net_pnl_usdc":4.2},\n'
        '{"bot_replay_action":"PAPER_ENTRY_REPLAYED","matched_position_key":"w|BTC|SHO'  # truncated!
    )
    p = tmp_path / "snap.json"
    p.write_text(good, encoding="utf-8")
    evs = _read_snapshot_events(str(p))
    assert len(evs) >= 2                       # salvaged the 2 complete events despite truncation
    rows, outs = rows_outcomes_from_events(evs)
    assert len(rows) == 1                       # one OPEN<->CLOSE pair recovered
    assert outs[0].realized_net_pnl_usdc == 4.2


def test_catastrophe_stop_caps_losers_lets_winners_run():
    cfg = SLTPConfig(stop_loss_bps=150.0, take_profit_bps=99999.0, trailing_stop_bps=None)
    # loser: LONG, price -1.6% -> below -150bps -> STOP_LOSS (capped)
    loser = evaluate_sl_tp(side="LONG", entry_price=100.0, current_price=98.4, config=cfg)
    assert loser.exit and loser.reason == STOP_LOSS
    # small adverse move -1.0% -> still HOLD (not a catastrophe)
    small = evaluate_sl_tp(side="LONG", entry_price=100.0, current_price=99.0, config=cfg)
    assert small.hold
    # winner: LONG +5% -> NOT closed by our exit (TP off, no trail) -> lets it run
    winner = evaluate_sl_tp(side="LONG", entry_price=100.0, current_price=105.0, config=cfg)
    assert winner.hold and winner.reason == HOLD
    # SHORT loser: price +1.6% -> -160bps signed -> STOP_LOSS
    short_loser = evaluate_sl_tp(side="SHORT", entry_price=100.0, current_price=101.6, config=cfg)
    assert short_loser.exit and short_loser.reason == STOP_LOSS


def test_ai_training_context_all_uses_existing_replay_samples(tmp_path):
    samples = tmp_path / "training_samples.jsonl"
    for idx, pnl in enumerate([1.2, -0.7, 0.9, -0.4]):
        with samples.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "decision_id": f"k{idx}",
                "ts_ms": 1000 + idx,
                "close_ts_ms": 2000 + idx,
                "context": "REPLAY",
                "features": {
                    "net_edge_bps": 10 + idx,
                    "signal_age_ms": 1000,
                    "consensus_wallets": 2 + idx,
                    "liquidity_score": 1.0,
                },
                "net_pnl_usdc": pnl,
            }, sort_keys=True) + "\n")

    live_only = train_cli_run(samples=str(samples), out=None, context="LIVE", min_samples=2)
    assert live_only["n"] == 0
    all_context = train_cli_run(samples=str(samples), out=None, context="ALL", min_samples=2)
    assert all_context["context_effective"] == "ALL"
    assert all_context["n"] == 4
    assert all_context["n_win"] == 2
    assert all_context["n_loss"] == 2


def test_adaptive_paper_sizing_reduces_after_loss_streak():
    recent_events = [
        {
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_CLOSE_REPLAYED",
            "estimated_net_pnl_usdc": -0.8,
        },
        {
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_CONSENSUS_CLOSE_REPLAYED",
            "estimated_net_pnl_usdc": -0.6,
        },
    ]

    pnls = realized_exit_pnls(recent_events)
    assert pnls == [-0.8, -0.6]

    sizing = adaptive_paper_margin(
        requested_margin_usdt=50.0,
        equity_usdt=998.6,
        recent_events=recent_events,
        edge_remaining_bps=60.0,
        liquidity_score=1.0,
        consensus_wallets=4,
        min_margin_usdt=5.0,
        max_margin_usdt=50.0,
    )

    assert sizing.enabled
    assert sizing.consecutive_losses == 2
    assert sizing.final_margin_usdt < 50.0
    assert sizing.reason == "LOSS_STREAK_SIZE_REDUCED"


def test_adaptive_paper_sizing_blocks_marginal_edge_after_three_losses():
    recent_events = [
        {"status": "LOCAL_REPLAY", "bot_replay_action": "PAPER_CLOSE_REPLAYED", "estimated_net_pnl_usdc": -0.5},
        {"status": "LOCAL_REPLAY", "bot_replay_action": "PAPER_CLOSE_REPLAYED", "estimated_net_pnl_usdc": -0.4},
        {"status": "LOCAL_REPLAY", "bot_replay_action": "PAPER_CLOSE_REPLAYED", "estimated_net_pnl_usdc": -0.3},
    ]

    sizing = adaptive_paper_margin(
        requested_margin_usdt=50.0,
        equity_usdt=998.8,
        recent_events=recent_events,
        edge_remaining_bps=40.0,
        liquidity_score=1.0,
        consensus_wallets=4,
        min_margin_usdt=5.0,
        max_margin_usdt=50.0,
    )

    assert sizing.final_margin_usdt == 0.0
    assert sizing.reason == "ADAPTIVE_SIZE_BLOCKED_AFTER_LOSS_STREAK"


def test_adaptive_paper_sizing_blocks_when_recent_exit_pnl_is_unmeasurable():
    recent_events = [
        {"status": "LOCAL_REPLAY", "bot_replay_action": "PAPER_CLOSE_REPLAYED",
         "estimated_net_pnl_usdc": -0.5},
        {"status": "LOCAL_REPLAY", "bot_replay_action": "PAPER_CLOSE_REPLAYED",
         "estimated_net_pnl_usdc": None},
        {"status": "LOCAL_REPLAY", "bot_replay_action": "PAPER_CLOSE_REPLAYED",
         "estimated_net_pnl_usdc": float("nan")},
    ]

    assert realized_exit_pnls(recent_events) == [-0.5, None, None]
    sizing = adaptive_paper_margin(
        requested_margin_usdt=50.0,
        equity_usdt=998.0,
        recent_events=recent_events,
        edge_remaining_bps=100.0,
        liquidity_score=1.0,
        consensus_wallets=4,
    )

    assert sizing.final_margin_usdt == 0.0
    assert sizing.reason == "ADAPTIVE_SIZE_BLOCKED_UNMEASURABLE_EXIT_PNL"
    assert sizing.session_pnl_usdt is None


@pytest.mark.parametrize("enabled", [True, False])
def test_fixed_and_adaptive_sizing_both_require_measurable_exit_proof(enabled: bool):
    recent_events = [{
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_CLOSE_REPLAYED",
        "estimated_net_pnl_usdc": None,
        "pnl_strict": False,
    }]

    sizing = adaptive_paper_margin(
        requested_margin_usdt=50.0,
        equity_usdt=100.0,
        recent_events=recent_events,
        edge_remaining_bps=100.0,
        liquidity_score=1.0,
        consensus_wallets=4,
        enabled=enabled,
    )

    assert sizing.final_margin_usdt == 0.0
    assert sizing.reason == "ADAPTIVE_SIZE_BLOCKED_UNMEASURABLE_EXIT_PNL"


def test_fixed_sizing_accepts_measured_zero_or_empty_exit_history():
    for recent_events in (
        [],
        [{
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_CLOSE_REPLAYED",
            "estimated_net_pnl_usdc": 0.0,
            "pnl_strict": True,
        }],
    ):
        sizing = adaptive_paper_margin(
            requested_margin_usdt=20.0,
            equity_usdt=100.0,
            recent_events=recent_events,
            edge_remaining_bps=50.0,
            liquidity_score=0.5,
            consensus_wallets=1,
            enabled=False,
        )
        assert sizing.final_margin_usdt == 20.0
        assert sizing.reason == "ADAPTIVE_SIZING_DISABLED"


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize(
    ("requested", "expected_final", "expected_reason"),
    [
        (4.99, 0.0, "BELOW_MINIMUM"),
        (5.0, 5.0, None),
        (5.01, 5.0, None),
    ],
)
def test_sizing_floor_applies_to_final_request_without_inflating_it(
    enabled: bool, requested: float, expected_final: float, expected_reason: str | None
):
    recent_events = [
        {
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_CLOSE_REPLAYED",
            "estimated_net_pnl_usdc": 0.1,
            "pnl_strict": True,
        }
        for _ in range(12)
    ]

    sizing = adaptive_paper_margin(
        requested_margin_usdt=requested,
        equity_usdt=100.0,
        recent_events=recent_events,
        edge_remaining_bps=120.0,
        liquidity_score=1.0,
        consensus_wallets=4,
        min_margin_usdt=5.0,
        max_margin_usdt=5.0,
        enabled=enabled,
    )

    assert sizing.final_margin_usdt == expected_final
    if expected_reason == "BELOW_MINIMUM":
        assert "BELOW_MINIMUM" in sizing.reason
    else:
        assert sizing.final_margin_usdt <= requested


def test_sltp_stop_loss_waits_for_min_hold_unless_catastrophic(monkeypatch):
    monkeypatch.setenv("HYPERSMART_SLTP_STOP_MIN_HOLD_MS", "45000")
    monkeypatch.setenv("HYPERSMART_SLTP_CATASTROPHIC_STOP_BPS", "120")
    cfg = SLTPConfig(stop_loss_bps=30.0, take_profit_bps=99999.0, trailing_stop_bps=None)
    positions = {
        ("w", "HYPE", "LONG"): {
            "size": 1.0,
            "avg_price": 100.0,
            "opened_at_ms": 1_000,
            "highest_price": 100.0,
            "lowest_price": 100.0,
        }
    }
    ledger = []

    closed = apply_sltp_exits(positions, ledger, {"HYPE": 99.6}, now_ms=5_000, config=cfg)

    assert closed == []
    assert ("w", "HYPE", "LONG") in positions
    assert positions[("w", "HYPE", "LONG")]["last_sltp_hold_reason"] == "STOP_LOSS_MIN_HOLD_NOT_REACHED"

    closed = apply_sltp_exits(positions, ledger, {"HYPE": 98.7}, now_ms=6_000, config=cfg)

    assert closed and closed[0]["reason"] == "STOP_LOSS"
    assert ("w", "HYPE", "LONG") not in positions
    assert ledger[-1]["sltp_catastrophic_stop_bps"] == 120.0
