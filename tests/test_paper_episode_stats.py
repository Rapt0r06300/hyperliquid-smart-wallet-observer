from hl_observer.simulation.paper_episode_stats import (
    closed_confidence_samples,
    closed_paper_episodes,
    paper_position_instance_id,
)


def _entry(delta_key: str, *, instance_id: str | None = None) -> dict:
    return {
        "delta_key": delta_key,
        "status": "LOCAL_REPLAY",
        "paper_action_type": "OPEN",
        "matched_position_key": "wallet|BTC|LONG",
        "paper_position_instance_id": instance_id,
        "observed_at_ms": 1_000,
        "leader_score": 60.0,
        "edge_remaining_bps": 20.0,
        "estimated_net_pnl_usdc": -0.5,
        "pnl_strict": True,
        "size_after": 1.0,
    }


def _exit(
    delta_key: str,
    pnl: float,
    remaining: float,
    *,
    instance_id: str | None = None,
    action: str = "CLOSE",
    strict: bool = True,
) -> dict:
    return {
        "delta_key": delta_key,
        "status": "LOCAL_REPLAY",
        "paper_action_type": action,
        "matched_position_key": "wallet|BTC|LONG",
        "paper_position_instance_id": instance_id,
        "round_trip_net_pnl_usdc": pnl,
        "estimated_net_pnl_usdc": pnl,
        "pnl_strict": strict,
        "size_after": remaining,
    }


def test_entry_fee_is_not_a_separate_confidence_outcome():
    rows = [_entry("open-a", instance_id="episode-a"), _exit("close-a", 2.5, 0.0, instance_id="episode-a")]

    episodes = closed_paper_episodes(rows)

    assert len(episodes) == 1
    assert episodes[0].net_pnl_usdc == 2.5
    assert episodes[0].confidence is not None
    assert closed_confidence_samples(rows) == [(episodes[0].confidence, True)]


def test_open_and_partial_reduction_are_not_closed_trade_observations():
    open_only = [_entry("open-a", instance_id="episode-a")]
    partial_only = [
        _entry("open-a", instance_id="episode-a"),
        _exit("reduce-a", -0.1, 0.5, instance_id="episode-a", action="REDUCE"),
    ]

    assert closed_paper_episodes(open_only) == []
    assert closed_paper_episodes(partial_only) == []
    assert closed_confidence_samples(partial_only) == []


def test_partial_results_are_summed_once_when_episode_reaches_zero():
    rows = [
        _entry("open-a", instance_id="episode-a"),
        _exit("reduce-a", -0.1, 0.5, instance_id="episode-a", action="REDUCE"),
        _exit("close-a", 0.6, 0.0, instance_id="episode-a"),
    ]

    episodes = closed_paper_episodes(rows)

    assert len(episodes) == 1
    assert episodes[0].net_pnl_usdc == 0.5


def test_reopening_same_position_key_creates_a_distinct_trade():
    rows = [
        _entry("open-a"),
        _exit("close-a", 3.0, 0.0),
        {**_entry("open-b"), "observed_at_ms": 2_000},
        _exit("close-b", -2.0, 0.0),
    ]

    episodes = closed_paper_episodes(rows)

    assert [episode.net_pnl_usdc for episode in episodes] == [3.0, -2.0]
    assert len({episode.instance_id for episode in episodes}) == 2


def test_unstrict_exit_and_duplicate_ledger_line_do_not_become_evidence():
    exit_row = _exit("close-a", 9.0, 0.0, instance_id="episode-a", strict=False)
    rows = [_entry("open-a", instance_id="episode-a"), exit_row, dict(exit_row)]

    assert closed_paper_episodes(rows) == []


def test_position_instance_id_requires_complete_and_stable_open_identity():
    first = paper_position_instance_id("wallet|BTC|LONG", "open-1", 1000)
    assert first == paper_position_instance_id("wallet|BTC|LONG", "open-1", 1000)
    assert first != paper_position_instance_id("wallet|BTC|LONG", "open-2", 1000)
    assert paper_position_instance_id("wallet|BTC|LONG", "", 1000) is None
    assert paper_position_instance_id("wallet|BTC|LONG", "open-1", float("nan")) is None
