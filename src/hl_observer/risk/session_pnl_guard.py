"""Paper-only session PnL guard for the live HyperSmart simulation.

The guard is deliberately small and pure: it never talks to a venue and never
creates an order. It only decides whether a *new local paper entry* is allowed
after the current launcher session has already lost money.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class SessionPnlGuardDecision:
    allow_entry: bool
    reason: str
    session_pnl_usdc: float | None
    soft_loss_usdc: float | None
    hard_loss_usdc: float | None
    required_edge_bps: float | None
    required_consensus_wallets: int
    required_liquidity_score: float | None
    protection_mode: bool

    def to_log_fields(self) -> dict:
        payload = asdict(self)
        payload["session_pnl_guard"] = True
        return payload


def evaluate_session_pnl_guard(
    *,
    session_pnl_usdc: float,
    starting_equity_usdt: float,
    edge_remaining_bps: float,
    min_edge_required_bps: float,
    consensus_wallets: int,
    liquidity_score: float,
    soft_loss_usdc: float | None = None,
    hard_loss_usdc: float | None = None,
    extra_edge_after_loss_bps: float = 12.0,
    min_consensus_after_loss: int = 3,
    min_liquidity_after_loss: float = 0.45,
) -> SessionPnlGuardDecision:
    """Return an anti-repeat-loss decision for a fresh paper entry.

    A small negative session does not freeze the simulator forever; it raises
    the standard. The next entry must be fresher/stronger and supported by more
    wallets/liquidity. A hard session loss blocks all new entries until the user
    restarts or reviews the session.
    """

    def finite(value: Any) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    pnl = finite(session_pnl_usdc)
    equity_value = finite(starting_equity_usdt)
    edge = finite(edge_remaining_bps)
    base_edge = finite(min_edge_required_bps)
    extra_edge = finite(extra_edge_after_loss_bps)
    liquidity = finite(liquidity_score)
    soft = finite(soft_loss_usdc) if soft_loss_usdc is not None else None
    hard = finite(hard_loss_usdc) if hard_loss_usdc is not None else None
    configured_min_liquidity = finite(min_liquidity_after_loss)
    try:
        consensus_raw = finite(consensus_wallets)
        consensus = int(consensus_raw) if consensus_raw is not None else -1
        min_consensus_raw = finite(min_consensus_after_loss)
        required_consensus = int(min_consensus_raw) if min_consensus_raw is not None else 0
    except (TypeError, ValueError, OverflowError):
        consensus = -1
        required_consensus = 0
    invalid = (
        pnl is None
        or equity_value is None
        or edge is None
        or base_edge is None
        or extra_edge is None
        or liquidity is None
        or soft_loss_usdc is not None and soft is None
        or hard_loss_usdc is not None and hard is None
        or configured_min_liquidity is None
        or equity_value < 0.0
        or (soft is not None and soft < 0.0)
        or (hard is not None and hard < 0.0)
        or (soft is not None and hard is not None and hard < soft)
        or base_edge < 0.0
        or extra_edge < 0.0
        or not 0.0 <= liquidity <= 1.0
        or not 0.0 <= configured_min_liquidity <= 1.0
        or consensus < 0
        or min_consensus_raw is None
        or not min_consensus_raw.is_integer()
        or required_consensus < 1
        or consensus_raw is None
        or not consensus_raw.is_integer()
    )
    if invalid:
        if soft is None and soft_loss_usdc is None and equity_value is not None:
            soft = max(0.25, equity_value * 0.00025)
        if hard is None and hard_loss_usdc is None and equity_value is not None:
            hard = max(5.0, equity_value * 0.005)
        return SessionPnlGuardDecision(
            allow_entry=False,
            reason="SESSION_PNL_GUARD_UNMEASURABLE",
            session_pnl_usdc=pnl,
            soft_loss_usdc=soft,
            hard_loss_usdc=hard,
            required_edge_bps=None if base_edge is None or extra_edge is None else base_edge + max(0.0, extra_edge),
            required_consensus_wallets=max(1, required_consensus),
            required_liquidity_score=configured_min_liquidity,
            protection_mode=True,
        )

    assert pnl is not None and equity_value is not None and edge is not None
    assert base_edge is not None and extra_edge is not None and liquidity is not None
    assert configured_min_liquidity is not None
    equity = max(0.0, equity_value)
    soft = soft if soft is not None else max(0.25, equity * 0.00025)
    hard = hard if hard is not None else max(5.0, equity * 0.005)
    required_edge = base_edge + max(0.0, extra_edge)
    required_liquidity = max(0.0, configured_min_liquidity)

    if pnl <= -abs(hard):
        return SessionPnlGuardDecision(
            allow_entry=False,
            reason="SESSION_HARD_LOSS_HALT",
            session_pnl_usdc=round(pnl, 8),
            soft_loss_usdc=round(soft, 8),
            hard_loss_usdc=round(hard, 8),
            required_edge_bps=round(required_edge, 8),
            required_consensus_wallets=required_consensus,
            required_liquidity_score=round(required_liquidity, 8),
            protection_mode=True,
        )

    if pnl <= -abs(soft):
        if edge < required_edge:
            return _blocked(
                "SESSION_LOSS_REQUIRES_STRONGER_EDGE",
                pnl,
                soft,
                hard,
                required_edge,
                required_consensus,
                required_liquidity,
            )
        if consensus < required_consensus:
            return _blocked(
                "SESSION_LOSS_REQUIRES_CLUSTER_CONSENSUS",
                pnl,
                soft,
                hard,
                required_edge,
                required_consensus,
                required_liquidity,
            )
        if liquidity < required_liquidity:
            return _blocked(
                "SESSION_LOSS_REQUIRES_HIGHER_LIQUIDITY",
                pnl,
                soft,
                hard,
                required_edge,
                required_consensus,
                required_liquidity,
            )

    return SessionPnlGuardDecision(
        allow_entry=True,
        reason="SESSION_PNL_GUARD_OK",
        session_pnl_usdc=round(pnl, 8),
        soft_loss_usdc=round(soft, 8),
        hard_loss_usdc=round(hard, 8),
        required_edge_bps=round(required_edge, 8),
        required_consensus_wallets=required_consensus,
        required_liquidity_score=round(required_liquidity, 8),
        protection_mode=False,
    )


def _blocked(
    reason: str,
    pnl: float,
    soft: float,
    hard: float,
    required_edge: float,
    required_consensus: int,
    required_liquidity: float,
) -> SessionPnlGuardDecision:
    return SessionPnlGuardDecision(
        allow_entry=False,
        reason=reason,
        session_pnl_usdc=round(pnl, 8),
        soft_loss_usdc=round(soft, 8),
        hard_loss_usdc=round(hard, 8),
        required_edge_bps=round(required_edge, 8),
        required_consensus_wallets=required_consensus,
        required_liquidity_score=round(required_liquidity, 8),
        protection_mode=True,
    )


__all__ = ["SessionPnlGuardDecision", "evaluate_session_pnl_guard"]
