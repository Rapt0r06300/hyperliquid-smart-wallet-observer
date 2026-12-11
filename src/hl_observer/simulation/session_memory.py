"""Session-memory guards for the local paper simulation.

This module is deliberately paper-only. It never opens, closes, signs, or sends
anything. It only looks at the local simulation ledger and decides whether a new
entry should be treated more cautiously after recent losses on the same
coin+side.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from hl_observer.backtesting.copy_vault_protocol import PAPER_EQUITY_USD
from hl_observer.instrument_identity import preserve_native_instrument_symbol
from hl_observer.simulation.paper_episode_stats import closed_paper_episodes

EXIT_ACTION_MARKERS = ("CLOSE", "REDUCE", "STOP", "TAKE_PROFIT", "TRAILING")
_DELTA_ACCOUNTING_FIELDS = (
    "status", "coin", "leader_side", "side", "bot_replay_action", "paper_action_type",
    "exit_method", "matched_position_key", "paper_position_instance_id",
    "paper_cash_delta_usdc", "close_delta_pnl_usdc", "estimated_net_pnl_usdc",
    "round_trip_net_pnl_usdc", "entry_cost_carried_usdc", "gross_pnl_usdc",
    "fee_cost_usdc", "funding_cost_usdc", "pnl_strict", "size_before",
    "size_after", "size_closed", "bot_position_size_after",
)


@dataclass(frozen=True, slots=True)
class SessionMemoryStats:
    coin: str
    side: str
    session_pnl_usdc: float | None
    realized_exit_pnl_usdc: float | None
    exit_count: int
    unmeasurable_exit_count: int
    loss_count: int
    win_count: int
    recent_loss_streak: int
    recent_win_streak: int


@dataclass(frozen=True, slots=True)
class SessionMemoryDecision:
    allow_entry: bool
    reason: str
    stats: SessionMemoryStats
    required_edge_bps: float
    strong_recovery: bool
    min_consensus: int
    min_liquidity: float

    def to_log_fields(self) -> dict[str, Any]:
        fields = {
            "session_memory_allow_entry": self.allow_entry,
            "session_memory_reason": self.reason,
            "session_memory_required_edge_bps": round(self.required_edge_bps, 6),
            "session_memory_strong_recovery": self.strong_recovery,
            "session_memory_min_consensus": self.min_consensus,
            "session_memory_min_liquidity": round(self.min_liquidity, 6),
        }
        for key, value in asdict(self.stats).items():
            fields[f"session_memory_{key}"] = value
        return fields


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _measurable_pnl(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        pnl = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return pnl if math.isfinite(pnl) else None


def _is_local_replay(row: dict[str, Any]) -> bool:
    return str(row.get("status") or "").upper() == "LOCAL_REPLAY"


def _event_coin(row: dict[str, Any]) -> str:
    return preserve_native_instrument_symbol(row.get("coin"))


def _event_side(row: dict[str, Any]) -> str:
    return str(row.get("leader_side") or row.get("side") or "").upper()


def _accounting_signature(row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row.get(field) for field in _DELTA_ACCOUNTING_FIELDS)


def _is_exit_event(row: dict[str, Any]) -> bool:
    action = str(row.get("paper_action_type") or row.get("bot_replay_action") or row.get("exit_method") or "").upper()
    return any(marker in action for marker in EXIT_ACTION_MARKERS)


def _is_entry_event(row: dict[str, Any]) -> bool:
    action = str(row.get("paper_action_type") or row.get("bot_replay_action") or "").upper()
    return any(marker in action for marker in ("OPEN", "ENTRY", "INCREASE", "ADD"))


def _paper_cash_delta(row: dict[str, Any], *, is_exit: bool) -> float | None:
    """Return a proven cash movement; round-trip PnL is not itself exit cash."""

    if row.get("pnl_strict") is not True:
        return None
    for field in ("paper_cash_delta_usdc", "close_delta_pnl_usdc"):
        if field in row:
            value = _measurable_pnl(row.get(field))
            if value is not None:
                return value
            if row.get(field) is None:
                continue
            return None
    if not is_exit:
        return _measurable_pnl(row.get("estimated_net_pnl_usdc"))

    round_trip = _measurable_pnl(row.get("round_trip_net_pnl_usdc"))
    entry_cost = _measurable_pnl(row.get("entry_cost_carried_usdc"))
    if round_trip is not None and entry_cost is not None:
        return round_trip + entry_cost
    gross = _measurable_pnl(row.get("gross_pnl_usdc"))
    exit_fee = _measurable_pnl(row.get("fee_cost_usdc"))
    funding = _measurable_pnl(row.get("funding_cost_usdc"))
    if gross is not None and exit_fee is not None and funding is not None:
        return gross - exit_fee - funding
    return None


def _outcome_streaks(values: list[float | None]) -> tuple[int, int]:
    losses = 0
    wins = 0
    for pnl in reversed(values):
        if pnl is None:
            break
        if pnl < 0:
            if wins:
                break
            losses += 1
        elif pnl > 0:
            if losses:
                break
            wins += 1
    return losses, wins


def coin_side_session_stats(
    events: Iterable[dict[str, Any]],
    *,
    coin: str,
    side: str,
) -> SessionMemoryStats:
    """Summarize local paper outcomes for one coin+side pair."""

    coin_native = preserve_native_instrument_symbol(coin)
    side_upper = str(side or "").upper()
    session_cash_pnl = 0.0
    exit_cash_pnl = 0.0
    unmeasurable_exit_count = 0
    unique_local_events: list[dict[str, Any]] = []
    first_by_delta_key: dict[str, dict[str, Any]] = {}
    conflicting_delta_keys: set[str] = set()
    conflict_rows: dict[str, list[dict[str, Any]]] = {}
    for row in events:
        if not isinstance(row, dict) or not _is_local_replay(row):
            continue
        delta_key = str(row.get("delta_key") or "")
        if delta_key:
            previous = first_by_delta_key.get(delta_key)
            if previous is not None:
                if _accounting_signature(previous) != _accounting_signature(row):
                    conflicting_delta_keys.add(delta_key)
                    conflict_rows.setdefault(delta_key, [previous]).append(row)
                continue
            first_by_delta_key[delta_key] = row
        unique_local_events.append(row)

    duplicate_conflict_for_pair = False
    for variants in conflict_rows.values():
        if not any(
            _event_coin(row) == coin_native and _event_side(row) == side_upper
            for row in variants
        ):
            continue
        duplicate_conflict_for_pair = True
        if any(_is_exit_event(row) for row in variants):
            unmeasurable_exit_count += 1

    cash_accounting_complete = not duplicate_conflict_for_pair
    filtered_events: list[dict[str, Any]] = []
    for row in unique_local_events:
        delta_key = str(row.get("delta_key") or "")
        if delta_key and delta_key in conflicting_delta_keys:
            continue
        if _event_coin(row) != coin_native or _event_side(row) != side_upper:
            continue
        filtered_events.append(row)
        is_exit = _is_exit_event(row)
        if not is_exit and not _is_entry_event(row):
            continue
        cash_delta = _paper_cash_delta(row, is_exit=is_exit)
        if cash_delta is None:
            cash_accounting_complete = False
            if is_exit:
                unmeasurable_exit_count += 1
            continue
        session_cash_pnl += cash_delta
        if is_exit:
            exit_cash_pnl += cash_delta

    # A strict cash movement can be known even when legacy rows lack enough
    # identity to classify an episode. Keep that movement in session PnL, but
    # omit it from episode streaks instead of mislabeling the cash PnL unknown.
    episodes = closed_paper_episodes(filtered_events)
    episode_pnls = [episode.net_pnl_usdc for episode in episodes]
    losses = sum(1 for value in episode_pnls if value < 0)
    wins = sum(1 for value in episode_pnls if value > 0)
    loss_streak, win_streak = _outcome_streaks(episode_pnls)
    return SessionMemoryStats(
        coin=coin_native,
        side=side_upper,
        session_pnl_usdc=(None if not cash_accounting_complete else round(session_cash_pnl, 6)),
        realized_exit_pnl_usdc=(
            None
            if not cash_accounting_complete
            else round(exit_cash_pnl, 6)
        ),
        exit_count=len(episodes) + unmeasurable_exit_count,
        unmeasurable_exit_count=unmeasurable_exit_count,
        loss_count=losses,
        win_count=wins,
        recent_loss_streak=loss_streak,
        recent_win_streak=win_streak,
    )


def evaluate_coin_side_session_memory(
    *,
    events: Iterable[dict[str, Any]],
    coin: str,
    side: str,
    edge_remaining_bps: float,
    min_edge_required_bps: float,
    consensus_wallets: int,
    liquidity_score: float,
    starting_equity_usdt: float = PAPER_EQUITY_USD,
    cooldown_usdc: float | None = None,
    extra_edge_after_loss_bps: float = 35.0,
    min_consensus_after_loss: int = 3,
    min_liquidity_after_loss: float = 0.55,
) -> SessionMemoryDecision:
    """Require stronger evidence after local losses on the same coin+side.

    The guard is intentionally asymmetric: a losing HYPE SHORT run does not
    block HYPE LONG or BTC SHORT. It only forces the exact losing direction to
    come back with stronger fresh evidence.
    """

    stats = coin_side_session_stats(events, coin=coin, side=side)
    if stats.unmeasurable_exit_count:
        return SessionMemoryDecision(
            allow_entry=False,
            reason="COIN_SIDE_UNMEASURABLE_EXIT_PNL_FAIL_CLOSED",
            stats=stats,
            required_edge_bps=float(min_edge_required_bps or 0.0),
            strong_recovery=False,
            min_consensus=int(min_consensus_after_loss or 0),
            min_liquidity=float(min_liquidity_after_loss or 0.0),
        )
    if stats.session_pnl_usdc is None:
        return SessionMemoryDecision(
            allow_entry=False,
            reason="COIN_SIDE_UNMEASURABLE_CASH_FLOW_FAIL_CLOSED",
            stats=stats,
            required_edge_bps=float(min_edge_required_bps or 0.0),
            strong_recovery=False,
            min_consensus=int(min_consensus_after_loss or 0),
            min_liquidity=float(min_liquidity_after_loss or 0.0),
        )
    cooldown = (
        max(0.20, float(starting_equity_usdt or 350.0) * 0.00025)
        if cooldown_usdc is None
        else max(0.0, float(cooldown_usdc))
    )
    required_edge = float(min_edge_required_bps or 0.0)
    if stats.session_pnl_usdc < 0 or stats.recent_loss_streak:
        required_edge += max(0.0, float(extra_edge_after_loss_bps or 0.0))
    edge = float(edge_remaining_bps or 0.0)
    consensus = int(consensus_wallets or 0)
    liquidity = float(liquidity_score or 0.0)
    strong_recovery = (
        edge >= required_edge
        and consensus >= int(min_consensus_after_loss or 0)
        and liquidity >= float(min_liquidity_after_loss or 0.0)
    )
    if stats.recent_loss_streak >= 2 and not strong_recovery:
        return SessionMemoryDecision(
            allow_entry=False,
            reason="COIN_SIDE_RECENT_LOSS_STREAK_REQUIRES_STRONGER_EDGE",
            stats=stats,
            required_edge_bps=required_edge,
            strong_recovery=strong_recovery,
            min_consensus=int(min_consensus_after_loss or 0),
            min_liquidity=float(min_liquidity_after_loss or 0.0),
        )
    if stats.session_pnl_usdc <= -(cooldown * 4.0) and not strong_recovery:
        return SessionMemoryDecision(
            allow_entry=False,
            reason="COIN_SIDE_SESSION_LOSS_COOLDOWN",
            stats=stats,
            required_edge_bps=required_edge,
            strong_recovery=strong_recovery,
            min_consensus=int(min_consensus_after_loss or 0),
            min_liquidity=float(min_liquidity_after_loss or 0.0),
        )
    if stats.session_pnl_usdc <= -cooldown and edge < required_edge:
        return SessionMemoryDecision(
            allow_entry=False,
            reason="COIN_SIDE_SESSION_LOSS_REQUIRES_STRONGER_EDGE",
            stats=stats,
            required_edge_bps=required_edge,
            strong_recovery=strong_recovery,
            min_consensus=int(min_consensus_after_loss or 0),
            min_liquidity=float(min_liquidity_after_loss or 0.0),
        )
    return SessionMemoryDecision(
        allow_entry=True,
        reason="SESSION_MEMORY_OK",
        stats=stats,
        required_edge_bps=required_edge,
        strong_recovery=strong_recovery,
        min_consensus=int(min_consensus_after_loss or 0),
        min_liquidity=float(min_liquidity_after_loss or 0.0),
    )


__all__ = [
    "SessionMemoryDecision",
    "SessionMemoryStats",
    "coin_side_session_stats",
    "evaluate_coin_side_session_memory",
]
