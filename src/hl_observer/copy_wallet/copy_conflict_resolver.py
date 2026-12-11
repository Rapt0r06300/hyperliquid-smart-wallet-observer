"""Resolve opposing leader actions before paper entries are built."""

from __future__ import annotations

import math
from dataclasses import dataclass
from collections import defaultdict
from typing import Iterable

from hl_observer.instrument_identity import preserve_native_instrument_symbol


LONG_WORDS = ("LONG", "BUY", "OPEN_LONG")
SHORT_WORDS = ("SHORT", "SELL", "OPEN_SHORT")


@dataclass(frozen=True, slots=True)
class LeaderVote:
    wallet: str
    coin: str
    side: str
    score: float = 1.0
    observed_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class CopyConflictDecision:
    coin: str
    decision: str
    winning_side: str | None
    long_score: float
    short_score: float
    reasons: tuple[str, ...]


_SIDE_BUCKETS = {
    "LONG": "LONG",
    "BUY": "LONG",
    "OPEN_LONG": "LONG",
    "SHORT": "SHORT",
    "SELL": "SHORT",
    "OPEN_SHORT": "SHORT",
}


def _side_bucket(side: str) -> str:
    """Map only explicit open directions; close/reduce labels are never open signals."""
    if not isinstance(side, str):
        return "UNKNOWN"
    return _SIDE_BUCKETS.get(side.strip().upper(), "UNKNOWN")


def resolve_copy_conflict(votes: Iterable[LeaderVote | dict[str, object]], *, min_majority_ratio: float = 1.35) -> CopyConflictDecision:
    try:
        majority_ratio = float(min_majority_ratio)
    except (TypeError, ValueError, OverflowError):
        majority_ratio = math.nan
    if isinstance(min_majority_ratio, bool) or not math.isfinite(majority_ratio) or majority_ratio < 1.0:
        return _refusal("INVALID_MIN_MAJORITY_RATIO")

    rows, invalid = _normalise_votes(votes)
    if invalid:
        return _refusal("INVALID_LEADER_VOTE:" + ",".join(sorted(set(invalid))))
    coins = {vote.coin for vote in rows if vote.coin}
    if len(coins) > 1:
        return CopyConflictDecision(
            coin="",
            decision="NO_TRADE",
            winning_side=None,
            long_score=0.0,
            short_score=0.0,
            reasons=("MIXED_COIN_VOTES_REQUIRE_GROUPING",),
        )
    coin = rows[0].coin if rows else ""
    try:
        long_score = math.fsum(v.score for v in rows if _side_bucket(v.side) == "LONG")
        short_score = math.fsum(v.score for v in rows if _side_bucket(v.side) == "SHORT")
    except (OverflowError, ValueError):
        return _refusal("NON_FINITE_VOTE_AGGREGATE", coin=coin)
    if not math.isfinite(long_score) or not math.isfinite(short_score):
        return _refusal("NON_FINITE_VOTE_AGGREGATE", coin=coin)
    if long_score <= 0 and short_score <= 0:
        return CopyConflictDecision(coin=coin, decision="NO_TRADE", winning_side=None, long_score=0.0, short_score=0.0, reasons=("NO_DIRECTIONAL_VOTES",))
    if long_score > 0 and short_score > 0:
        larger, smaller = max(long_score, short_score), min(long_score, short_score)
        # Equivalent to larger / smaller < majority_ratio without overflow when the
        # minority score is extremely small.
        if smaller > larger / majority_ratio:
            return CopyConflictDecision(
                coin=coin,
                decision="NO_TRADE",
                winning_side=None,
                long_score=round(long_score, 8),
                short_score=round(short_score, 8),
                reasons=("CONFLICTING_LEADERS",),
            )
    winning_side = "LONG" if long_score >= short_score else "SHORT"
    return CopyConflictDecision(
        coin=coin,
        decision="FOLLOW",
        winning_side=winning_side,
        long_score=round(long_score, 8),
        short_score=round(short_score, 8),
        reasons=(),
    )


def resolve_copy_conflicts_by_coin(
    votes: Iterable[LeaderVote | dict[str, object]],
    *,
    min_majority_ratio: float = 1.35,
) -> tuple[tuple[CopyConflictDecision, tuple[LeaderVote, ...]], ...]:
    """Resolve independent conflicts without mixing unrelated markets.

    A fusion heartbeat contains several coins. Aggregating all LONG/SHORT scores
    and then attaching the result to the first coin can manufacture a consensus
    that never existed. Each returned decision is therefore scoped to one coin.
    """

    grouped: dict[str, list[LeaderVote]] = defaultdict(list)
    rows, invalid = _normalise_votes(votes)
    if invalid:
        return ((_refusal("INVALID_LEADER_VOTE:" + ",".join(sorted(set(invalid)))), ()),)
    for vote in rows:
        if vote.coin:
            grouped[vote.coin].append(vote)
    return tuple(
        (
            resolve_copy_conflict(rows, min_majority_ratio=min_majority_ratio),
            tuple(rows),
        )
        for _, rows in sorted(grouped.items())
    )


def _refusal(reason: str, *, coin: str = "") -> CopyConflictDecision:
    return CopyConflictDecision(
        coin=coin,
        decision="NO_TRADE",
        winning_side=None,
        long_score=0.0,
        short_score=0.0,
        reasons=(reason,),
    )


def _score(value: object, *, missing: bool = False) -> float | None:
    """Missing dict score keeps the legacy unit weight; explicit null/zero means zero."""
    if missing:
        return 1.0
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(result) or result < 0.0:
        return None
    return result


def _normalise_votes(
    votes: Iterable[LeaderVote | dict[str, object]],
) -> tuple[list[LeaderVote], list[str]]:
    rows: list[LeaderVote] = []
    invalid: list[str] = []
    for vote in votes:
        if isinstance(vote, LeaderVote):
            wallet = str(vote.wallet or "").strip()
            coin = preserve_native_instrument_symbol(vote.coin)
            side = str(vote.side or "").strip()
            score = _score(vote.score)
            if not wallet or not coin or _side_bucket(side) == "UNKNOWN":
                invalid.append("IDENTITY_OR_OPEN_SIDE_INVALID")
                continue
            if score is None:
                invalid.append("WEIGHT_INVALID")
                continue
            try:
                observed_at_ms = int(vote.observed_at_ms or 0)
            except (TypeError, ValueError, OverflowError):
                invalid.append("OBSERVATION_TIME_INVALID")
                continue
            rows.append(LeaderVote(wallet, coin, side, score, observed_at_ms))
            continue
        if not isinstance(vote, dict):
            invalid.append("ROW_TYPE_INVALID")
            continue
        wallet = str(vote.get("wallet") or "").strip()
        coin = preserve_native_instrument_symbol(vote.get("coin"))
        side = str(vote.get("side") or vote.get("action") or "").strip()
        score = _score(vote.get("score"), missing="score" not in vote)
        if not wallet or not coin or _side_bucket(side) == "UNKNOWN":
            invalid.append("IDENTITY_OR_OPEN_SIDE_INVALID")
            continue
        if score is None:
            invalid.append("WEIGHT_INVALID")
            continue
        try:
            observed_at_ms = int(vote.get("observed_at_ms") or 0)
        except (TypeError, ValueError, OverflowError):
            invalid.append("OBSERVATION_TIME_INVALID")
            continue
        rows.append(
            LeaderVote(
                wallet=wallet,
                coin=coin,
                side=side,
                score=score,
                observed_at_ms=observed_at_ms,
            )
        )
    return rows, invalid


__all__ = [
    "CopyConflictDecision",
    "LeaderVote",
    "resolve_copy_conflict",
    "resolve_copy_conflicts_by_coin",
]
