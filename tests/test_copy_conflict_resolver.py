from hl_observer.copy_wallet.copy_conflict_resolver import (
    LeaderVote,
    resolve_copy_conflict,
    resolve_copy_conflicts_by_coin,
)


def test_two_opposed_leaders_blocks_as_conflict():
    decision = resolve_copy_conflict(
        [
            LeaderVote(wallet="0x1", coin="HYPE", side="LONG", score=1.0),
            LeaderVote(wallet="0x2", coin="HYPE", side="SHORT", score=0.9),
        ]
    )
    assert decision.decision == "NO_TRADE"
    assert "CONFLICTING_LEADERS" in decision.reasons


def test_strong_majority_can_follow():
    decision = resolve_copy_conflict(
        [
            LeaderVote(wallet="0x1", coin="HYPE", side="LONG", score=2.0),
            LeaderVote(wallet="0x2", coin="HYPE", side="SHORT", score=0.5),
        ]
    )
    assert decision.decision == "FOLLOW"
    assert decision.winning_side == "LONG"


def test_mixed_coin_votes_never_manufacture_one_cross_market_consensus():
    decision = resolve_copy_conflict(
        [
            LeaderVote(wallet="0x1", coin="BTC", side="LONG", score=3.0),
            LeaderVote(wallet="0x2", coin="ETH", side="LONG", score=3.0),
        ]
    )

    assert decision.decision == "NO_TRADE"
    assert decision.coin == ""
    assert decision.reasons == ("MIXED_COIN_VOTES_REQUIRE_GROUPING",)


def test_grouped_conflicts_keep_wallets_scoped_to_each_coin():
    grouped = resolve_copy_conflicts_by_coin(
        [
            LeaderVote(wallet="0x1", coin="BTC", side="LONG", score=2.0),
            LeaderVote(wallet="0x2", coin="BTC", side="LONG", score=1.0),
            LeaderVote(wallet="0x3", coin="ETH", side="SHORT", score=4.0),
        ]
    )

    by_coin = {decision.coin: (decision, votes) for decision, votes in grouped}
    assert set(by_coin) == {"BTC", "ETH"}
    assert {vote.wallet for vote in by_coin["BTC"][1]} == {"0x1", "0x2"}
    assert {vote.wallet for vote in by_coin["ETH"][1]} == {"0x3"}


def test_native_symbols_that_differ_by_case_are_never_merged():
    grouped = resolve_copy_conflicts_by_coin(
        [
            LeaderVote(wallet="0x1", coin="kPEPE", side="LONG"),
            LeaderVote(wallet="0x2", coin="KPEPE", side="SHORT"),
        ]
    )

    assert {decision.coin for decision, _ in grouped} == {"kPEPE", "KPEPE"}
    assert all(decision.decision == "FOLLOW" for decision, _ in grouped)


def test_close_and_reduce_actions_cannot_become_open_votes():
    for action in ("CLOSE_LONG", "CLOSE_SHORT", "REDUCE_ONLY_BUY", "REVERSE_TO_LONG"):
        decision = resolve_copy_conflict([
            LeaderVote(wallet="0x1", coin="HYPE", side=action),
            LeaderVote(wallet="0x2", coin="HYPE", side="LONG"),
        ])
        assert decision.decision == "NO_TRADE"
        assert decision.winning_side is None
        assert any(reason.startswith("INVALID_LEADER_VOTE:") for reason in decision.reasons)


def test_dictionary_weight_distinguishes_absent_null_and_zero():
    absent = resolve_copy_conflict([{"wallet": "0x1", "coin": "HYPE", "side": "BUY"}])
    explicit_null = resolve_copy_conflict([{
        "wallet": "0x1", "coin": "HYPE", "side": "BUY", "score": None,
    }])
    explicit_zero = resolve_copy_conflict([{
        "wallet": "0x1", "coin": "HYPE", "side": "BUY", "score": 0,
    }])

    assert absent.decision == "FOLLOW" and absent.long_score == 1.0
    assert explicit_null.decision == "NO_TRADE" and explicit_null.long_score == 0.0
    assert explicit_zero.decision == "NO_TRADE" and explicit_zero.long_score == 0.0


def test_non_finite_weights_and_overflow_fail_closed():
    for score in (float("nan"), float("inf"), float("-inf")):
        decision = resolve_copy_conflict([{
            "wallet": "0x1", "coin": "HYPE", "side": "LONG", "score": score,
        }])
        assert decision.decision == "NO_TRADE"
        assert "WEIGHT_INVALID" in decision.reasons[0]

    overflow = resolve_copy_conflict([
        LeaderVote(wallet="0x1", coin="HYPE", side="LONG", score=1e308),
        LeaderVote(wallet="0x2", coin="HYPE", side="LONG", score=1e308),
    ])
    assert overflow.decision == "NO_TRADE"
    assert overflow.reasons == ("NON_FINITE_VOTE_AGGREGATE",)


def test_invalid_majority_threshold_fails_closed():
    for ratio in (float("nan"), float("inf"), 0.5, True):
        decision = resolve_copy_conflict([
            LeaderVote(wallet="0x1", coin="HYPE", side="LONG"),
        ], min_majority_ratio=ratio)
        assert decision.decision == "NO_TRADE"
        assert decision.reasons == ("INVALID_MIN_MAJORITY_RATIO",)
