"""Adaptive paper-only sizing for the live Hyperliquid simulation.

The simulator is intentionally local-only: this module never places orders and
never talks to an exchange. It only decides how much virtual margin a paper
entry may use after looking at recent local outcomes.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from hl_observer.risk.adaptive_sizing import compute_size_pct, size_to_notional

EXIT_ACTION_MARKERS = ("CLOSE", "REDUCE", "STOP", "TAKE_PROFIT", "TRAILING")


@dataclass(frozen=True, slots=True)
class AdaptivePaperSize:
    requested_margin_usdt: float
    final_margin_usdt: float
    cap_margin_usdt: float
    consecutive_losses: int
    consecutive_wins: int
    confidence: float
    size_pct: float
    session_pnl_usdt: float | None
    reason: str
    enabled: bool = True

    def to_log_fields(self) -> dict[str, Any]:
        fields = asdict(self)
        fields["adaptive_size_reason"] = fields.pop("reason")
        fields["adaptive_sizing"] = True
        return fields


def realized_exit_pnls(events: Iterable[dict[str, Any]]) -> list[float | None]:
    """Return measured exit PnLs; preserve unmeasurable exits as ``None``."""

    pnls: list[float] = []
    for row in events:
        if not isinstance(row, dict):
            continue
        if str(row.get("status") or "").upper() != "LOCAL_REPLAY":
            continue
        action = str(row.get("bot_replay_action") or row.get("paper_action_type") or "").upper()
        if not any(marker in action for marker in EXIT_ACTION_MARKERS):
            continue
        accounting_status = str(row.get("pnl_accounting_status") or "").upper()
        if row.get("pnl_strict") is False or "UNMEASURABLE" in accounting_status:
            pnls.append(None)
            continue
        raw_pnl = row.get("estimated_net_pnl_usdc")
        if raw_pnl is None or isinstance(raw_pnl, bool):
            pnls.append(None)
            continue
        try:
            pnl = float(raw_pnl)
        except (TypeError, ValueError, OverflowError):
            pnls.append(None)
            continue
        pnls.append(pnl if math.isfinite(pnl) else None)
    return pnls


def outcome_streaks(pnls: Iterable[float | None]) -> tuple[int, int]:
    """Return consecutive losses and wins from the end of a realized PnL series."""

    values = list(pnls)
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
        else:
            continue
    return losses, wins


def adaptive_paper_margin(
    *,
    requested_margin_usdt: float,
    equity_usdt: float,
    recent_events: Iterable[dict[str, Any]],
    edge_remaining_bps: float,
    liquidity_score: float,
    consensus_wallets: int,
    min_margin_usdt: float = 5.0,
    max_margin_usdt: float = 50.0,
    enabled: bool = True,
) -> AdaptivePaperSize:
    """Cap paper entry margin using streak, edge, liquidity and consensus.

    The goal is not to force a positive PnL. It is to avoid repeating full-size
    entries after local losses when the edge is only marginal.
    """

    requested = max(0.0, float(requested_margin_usdt or 0.0))
    if requested <= 0:
        return AdaptivePaperSize(
            requested_margin_usdt=0.0,
            final_margin_usdt=0.0,
            cap_margin_usdt=0.0,
            consecutive_losses=0,
            consecutive_wins=0,
            confidence=0.0,
            size_pct=0.0,
            session_pnl_usdt=0.0,
            reason="NO_REQUESTED_MARGIN",
            enabled=enabled,
        )
    pnls = realized_exit_pnls(recent_events)
    if any(pnl is None for pnl in pnls):
        return AdaptivePaperSize(
            requested_margin_usdt=round(requested, 6),
            final_margin_usdt=0.0,
            cap_margin_usdt=0.0,
            consecutive_losses=0,
            consecutive_wins=0,
            confidence=0.0,
            size_pct=0.0,
            session_pnl_usdt=None,
            reason="ADAPTIVE_SIZE_BLOCKED_UNMEASURABLE_EXIT_PNL",
            enabled=enabled,
        )
    measured_pnls = [pnl for pnl in pnls if pnl is not None]
    session_pnl = sum(measured_pnls)
    if not enabled:
        fixed_cap = max(0.0, float(max_margin_usdt))
        fixed_final = min(requested, fixed_cap)
        if fixed_final < min_margin_usdt:
            return AdaptivePaperSize(
                requested_margin_usdt=round(requested, 6),
                final_margin_usdt=0.0,
                cap_margin_usdt=round(fixed_cap, 6),
                consecutive_losses=0,
                consecutive_wins=0,
                confidence=1.0,
                size_pct=0.0,
                session_pnl_usdt=round(session_pnl, 6),
                reason="FIXED_SIZE_BELOW_MINIMUM_FINAL_MARGIN",
                enabled=False,
            )
        return AdaptivePaperSize(
            requested_margin_usdt=round(requested, 6),
            final_margin_usdt=round(fixed_final, 6),
            cap_margin_usdt=round(fixed_cap, 6),
            consecutive_losses=0,
            consecutive_wins=0,
            confidence=1.0,
            size_pct=0.0,
            session_pnl_usdt=round(session_pnl, 6),
            reason="ADAPTIVE_SIZING_DISABLED",
            enabled=False,
        )
    losses, wins = outcome_streaks(measured_pnls)
    edge_component = min(0.35, max(0.0, float(edge_remaining_bps or 0.0)) / 120.0)
    liquidity_component = min(0.2, max(0.0, float(liquidity_score or 0.0)) * 0.2)
    consensus_component = min(0.25, max(0, int(consensus_wallets or 0) - 1) * 0.08)
    confidence = min(1.0, max(0.05, 0.25 + edge_component + liquidity_component + consensus_component))
    sizing = compute_size_pct(
        consecutive_losses=losses,
        consecutive_wins=wins,
        confidence=confidence,
    )
    cap = min(max_margin_usdt, size_to_notional(sizing.size_pct, max(0.0, float(equity_usdt or 0.0))))
    reason = "ADAPTIVE_SIZE_OK"
    if session_pnl < 0:
        cap *= 0.85
        reason = "SESSION_NEGATIVE_SIZE_REDUCED"
    if session_pnl <= -0.75:
        cap *= 0.65
        reason = "SESSION_DRAWDOWN_SIZE_REDUCED"
    if session_pnl <= -2.0:
        cap *= 0.35
        reason = "SESSION_DEEP_DRAWDOWN_SIZE_REDUCED"
    if losses >= 2:
        cap *= 0.75
        reason = "LOSS_STREAK_SIZE_REDUCED"
    if losses >= 4:
        cap *= 0.5
        reason = "SEVERE_LOSS_STREAK_SIZE_REDUCED"
    if losses >= 3 and session_pnl <= -1.0 and float(edge_remaining_bps or 0.0) < 75.0:
        return AdaptivePaperSize(
            requested_margin_usdt=round(requested, 6),
            final_margin_usdt=0.0,
            cap_margin_usdt=round(cap, 6),
            consecutive_losses=losses,
            consecutive_wins=wins,
            confidence=round(confidence, 6),
            size_pct=round(sizing.size_pct, 6),
            session_pnl_usdt=round(session_pnl, 6),
            reason="ADAPTIVE_SIZE_BLOCKED_AFTER_LOSS_STREAK",
        )
    cap = max(0.0, cap)
    if cap < min_margin_usdt:
        return AdaptivePaperSize(
            requested_margin_usdt=round(requested, 6),
            final_margin_usdt=0.0,
            cap_margin_usdt=round(cap, 6),
            consecutive_losses=losses,
            consecutive_wins=wins,
            confidence=round(confidence, 6),
            size_pct=round(sizing.size_pct, 6),
            session_pnl_usdt=round(session_pnl, 6),
            reason="ADAPTIVE_SIZE_BELOW_MINIMUM_AFTER_LOSSES",
        )
    final_margin = min(requested, cap, max_margin_usdt)
    if final_margin < min_margin_usdt:
        return AdaptivePaperSize(
            requested_margin_usdt=round(requested, 6),
            final_margin_usdt=0.0,
            cap_margin_usdt=round(cap, 6),
            consecutive_losses=losses,
            consecutive_wins=wins,
            confidence=round(confidence, 6),
            size_pct=round(sizing.size_pct, 6),
            session_pnl_usdt=round(session_pnl, 6),
            reason="ADAPTIVE_SIZE_BELOW_MINIMUM_FINAL_MARGIN",
        )
    return AdaptivePaperSize(
        requested_margin_usdt=round(requested, 6),
        final_margin_usdt=round(final_margin, 6),
        cap_margin_usdt=round(cap, 6),
        consecutive_losses=losses,
        consecutive_wins=wins,
        confidence=round(confidence, 6),
        size_pct=round(sizing.size_pct, 6),
        session_pnl_usdt=round(session_pnl, 6),
        reason=reason if final_margin < requested else "ADAPTIVE_SIZE_OK",
    )
