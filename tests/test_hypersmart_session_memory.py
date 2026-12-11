import pytest

from hl_observer.simulation.session_memory import (
    coin_side_session_stats,
    evaluate_coin_side_session_memory,
)


def _entry(instance_id: str, coin: str, side: str, *, fee: float = 0.0) -> dict:
    position_key = f"wallet|{coin}|{side}"
    return {
        "delta_key": f"{instance_id}-open",
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_ENTRY_REPLAYED",
        "paper_action_type": "OPEN",
        "coin": coin,
        "leader_side": side,
        "matched_position_key": position_key,
        "paper_position_instance_id": instance_id,
        "paper_cash_delta_usdc": -fee,
        "estimated_net_pnl_usdc": -fee,
        "pnl_strict": True,
        "size_after": 1.0,
    }


def _exit(
    instance_id: str,
    coin: str,
    side: str,
    delta_key: str,
    pnl: float,
    remaining: float,
    *,
    action: str = "CLOSE",
    entry_fee: float = 0.0,
) -> dict:
    return {
        "delta_key": delta_key,
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_REDUCE_REPLAYED" if action == "REDUCE" else "PAPER_CLOSE_REPLAYED",
        "paper_action_type": action,
        "coin": coin,
        "leader_side": side,
        "matched_position_key": f"wallet|{coin}|{side}",
        "paper_position_instance_id": instance_id,
        "estimated_net_pnl_usdc": pnl,
        "round_trip_net_pnl_usdc": pnl,
        "entry_cost_carried_usdc": entry_fee,
        "paper_cash_delta_usdc": pnl + entry_fee,
        "pnl_strict": True,
        "size_after": remaining,
    }


def test_coin_side_session_memory_blocks_same_losing_direction_only():
    events = []
    for instance_id, pnl in (("loss-1", -0.22), ("loss-2", -0.18)):
        events.extend(
            [
                _entry(instance_id, "HYPE", "SHORT"),
                _exit(instance_id, "HYPE", "SHORT", f"{instance_id}-close", pnl, 0.0),
            ]
        )

    blocked = evaluate_coin_side_session_memory(
        events=events,
        coin="HYPE",
        side="SHORT",
        edge_remaining_bps=45.0,
        min_edge_required_bps=22.0,
        consensus_wallets=2,
        liquidity_score=0.4,
        starting_equity_usdt=1000.0,
        cooldown_usdc=0.20,
    )
    opposite_side = evaluate_coin_side_session_memory(
        events=events,
        coin="HYPE",
        side="LONG",
        edge_remaining_bps=45.0,
        min_edge_required_bps=22.0,
        consensus_wallets=2,
        liquidity_score=0.4,
        starting_equity_usdt=1000.0,
        cooldown_usdc=0.20,
    )

    assert not blocked.allow_entry
    assert blocked.reason == "COIN_SIDE_RECENT_LOSS_STREAK_REQUIRES_STRONGER_EDGE"
    assert blocked.stats.recent_loss_streak == 2
    assert opposite_side.allow_entry


def test_coin_side_session_memory_allows_strong_recovery_signal():
    events = []
    for instance_id, pnl in (("loss-1", -0.35), ("loss-2", -0.25)):
        events.extend(
            [
                _entry(instance_id, "PURR", "LONG"),
                _exit(instance_id, "PURR", "LONG", f"{instance_id}-close", pnl, 0.0),
            ]
        )

    decision = evaluate_coin_side_session_memory(
        events=events,
        coin="PURR",
        side="LONG",
        edge_remaining_bps=75.0,
        min_edge_required_bps=22.0,
        consensus_wallets=4,
        liquidity_score=0.8,
        starting_equity_usdt=1000.0,
        cooldown_usdc=0.20,
        extra_edge_after_loss_bps=35.0,
        min_consensus_after_loss=3,
        min_liquidity_after_loss=0.55,
    )

    assert decision.allow_entry
    assert decision.strong_recovery
    assert decision.stats.session_pnl_usdc == -0.6


def test_coin_side_session_stats_uses_local_replay_exits_and_fees():
    events = [
        _entry("btc-cycle-1", "BTC", "LONG", fee=0.02),
        _exit("btc-cycle-1", "BTC", "LONG", "btc-cycle-1-close", 0.40, 0.0, entry_fee=0.02),
        {
            "status": "REFUSED",
            "bot_replay_action": "NO_TRADE",
            "coin": "BTC",
            "leader_side": "LONG",
            "estimated_net_pnl_usdc": -999.0,
        },
    ]

    stats = coin_side_session_stats(events, coin="BTC", side="long")

    assert stats.session_pnl_usdc == 0.4
    assert stats.realized_exit_pnl_usdc == 0.42
    assert stats.win_count == 1
    assert stats.recent_win_streak == 1


@pytest.mark.parametrize(
    "exit_pnl",
    [None, float("nan"), float("inf"), "invalid", True],
)
def test_unmeasurable_exit_pnl_blocks_same_coin_side_entry(exit_pnl):
    events = [{
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_CLOSE_REPLAYED",
        "coin": "ETH",
        "leader_side": "LONG",
        "estimated_net_pnl_usdc": exit_pnl,
    }]

    stats = coin_side_session_stats(events, coin="ETH", side="LONG")
    decision = evaluate_coin_side_session_memory(
        events=events,
        coin="ETH",
        side="LONG",
        edge_remaining_bps=100.0,
        min_edge_required_bps=10.0,
        consensus_wallets=4,
        liquidity_score=1.0,
        starting_equity_usdt=1000.0,
    )

    assert stats.session_pnl_usdc is None
    assert stats.realized_exit_pnl_usdc is None
    assert stats.exit_count == 1
    assert stats.unmeasurable_exit_count == 1
    assert not decision.allow_entry
    assert decision.reason == "COIN_SIDE_UNMEASURABLE_EXIT_PNL_FAIL_CLOSED"


def test_finite_non_strict_close_is_not_a_measured_recovery_win():
    events = [{
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_CLOSE_REPLAYED",
        "coin": "ETH",
        "leader_side": "LONG",
        "estimated_net_pnl_usdc": 5.0,
        "pnl_strict": False,
    }]

    stats = coin_side_session_stats(events, coin="ETH", side="LONG")
    decision = evaluate_coin_side_session_memory(
        events=events,
        coin="ETH",
        side="LONG",
        edge_remaining_bps=100.0,
        min_edge_required_bps=10.0,
        consensus_wallets=5,
        liquidity_score=1.0,
        starting_equity_usdt=100.0,
    )

    assert stats.win_count == 0
    assert stats.unmeasurable_exit_count == 1
    assert stats.session_pnl_usdc is None
    assert decision.allow_entry is False
    assert decision.reason == "COIN_SIDE_UNMEASURABLE_EXIT_PNL_FAIL_CLOSED"


def test_missing_entry_pnl_is_not_misclassified_as_an_unmeasurable_exit():
    events = [{
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_OPEN_REPLAYED",
        "coin": "ETH",
        "leader_side": "LONG",
        "estimated_net_pnl_usdc": None,
    }]

    stats = coin_side_session_stats(events, coin="ETH", side="LONG")

    assert stats.session_pnl_usdc is None
    assert stats.exit_count == 0
    assert stats.unmeasurable_exit_count == 0


def test_partial_reduction_partition_does_not_change_episode_loss_streak():
    split_events = [
        _entry("split-loss", "HYPE", "SHORT"),
        _exit("split-loss", "HYPE", "SHORT", "reduce-1", -0.04, 0.5, action="REDUCE"),
        _exit("split-loss", "HYPE", "SHORT", "close-1", -0.04, 0.0),
    ]
    single_close_events = [
        _entry("single-loss", "HYPE", "SHORT"),
        _exit("single-loss", "HYPE", "SHORT", "close-2", -0.08, 0.0),
    ]

    split = coin_side_session_stats(split_events, coin="HYPE", side="SHORT")
    single = coin_side_session_stats(single_close_events, coin="HYPE", side="SHORT")

    assert split.session_pnl_usdc == pytest.approx(-0.08)
    assert split.loss_count == 1
    assert split.recent_loss_streak == 1
    assert split.loss_count == single.loss_count
    assert split.recent_loss_streak == single.recent_loss_streak


def test_separate_losing_episodes_increment_streak_independently():
    events = []
    for instance_id in ("loss-1", "loss-2"):
        events.extend(
            [
                _entry(instance_id, "HYPE", "SHORT"),
                _exit(instance_id, "HYPE", "SHORT", f"{instance_id}-close", -0.04, 0.0),
            ]
        )

    stats = coin_side_session_stats(events, coin="HYPE", side="SHORT")

    assert stats.session_pnl_usdc == pytest.approx(-0.08)
    assert stats.loss_count == 2
    assert stats.recent_loss_streak == 2


def test_unknown_entry_cash_flow_fails_closed_without_type_error():
    events = [{
        "delta_key": "unknown-entry",
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_ENTRY_REPLAYED",
        "paper_action_type": "OPEN",
        "coin": "ETH",
        "leader_side": "LONG",
        "paper_cash_delta_usdc": None,
        "estimated_net_pnl_usdc": None,
        "pnl_strict": True,
    }]

    decision = evaluate_coin_side_session_memory(
        events=events,
        coin="ETH",
        side="LONG",
        edge_remaining_bps=100.0,
        min_edge_required_bps=10.0,
        consensus_wallets=5,
        liquidity_score=1.0,
    )

    assert not decision.allow_entry
    assert decision.reason == "COIN_SIDE_UNMEASURABLE_CASH_FLOW_FAIL_CLOSED"
    assert decision.stats.session_pnl_usdc is None


def test_strict_legacy_close_cash_is_kept_without_inventing_episode_streak():
    events = [{
        "delta_key": "legacy-close",
        "status": "LOCAL_REPLAY",
        "bot_replay_action": "PAPER_CLOSE_REPLAYED",
        "paper_action_type": "CLOSE",
        "coin": "SOL",
        "leader_side": "LONG",
        "paper_cash_delta_usdc": -1.0,
        "estimated_net_pnl_usdc": -1.0,
        "pnl_strict": True,
        "bot_position_size_after": 0.0,
    }]

    stats = coin_side_session_stats(events, coin="SOL", side="LONG")

    assert stats.session_pnl_usdc == -1.0
    assert stats.unmeasurable_exit_count == 0
    assert stats.loss_count == 0
    assert stats.recent_loss_streak == 0


def test_duplicate_ledger_delta_is_counted_once_in_session_cash_and_episode_stats():
    opening = _entry("dedupe-cycle", "ETH", "LONG", fee=0.02)
    closing = _exit("dedupe-cycle", "ETH", "LONG", "dedupe-close", -0.10, 0.0, entry_fee=0.02)

    stats = coin_side_session_stats(
        [opening, closing, dict(opening), dict(closing)], coin="ETH", side="LONG"
    )

    assert stats.session_pnl_usdc == pytest.approx(-0.10)
    assert stats.realized_exit_pnl_usdc == pytest.approx(-0.08)
    assert stats.loss_count == 1
    assert stats.recent_loss_streak == 1


def test_conflicting_duplicate_ledger_delta_makes_session_unmeasurable():
    opening = _entry("conflict-cycle", "ETH", "LONG")
    first_close = _exit("conflict-cycle", "ETH", "LONG", "same-close-key", -0.10, 0.0)
    conflicting_close = {**first_close, "paper_cash_delta_usdc": 0.10,
                         "estimated_net_pnl_usdc": 0.10, "round_trip_net_pnl_usdc": 0.10}

    decision = evaluate_coin_side_session_memory(
        events=[opening, first_close, conflicting_close],
        coin="ETH",
        side="LONG",
        edge_remaining_bps=200.0,
        min_edge_required_bps=10.0,
        consensus_wallets=8,
        liquidity_score=1.0,
    )

    assert decision.stats.session_pnl_usdc is None
    assert decision.stats.unmeasurable_exit_count == 1
    assert decision.allow_entry is False
    assert decision.reason == "COIN_SIDE_UNMEASURABLE_EXIT_PNL_FAIL_CLOSED"


def test_session_memory_does_not_merge_case_distinct_instruments():
    events = [
        {
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_CLOSE_REPLAYED",
            "coin": "kPEPE",
            "leader_side": "LONG",
            "estimated_net_pnl_usdc": -1.25,
            "pnl_strict": True,
        }
    ]

    stats = coin_side_session_stats(events, coin="KPEPE", side="LONG")

    assert stats.coin == "KPEPE"
    assert stats.session_pnl_usdc == 0.0
    assert stats.exit_count == 0
