"""Proportional paper sizing for wallet-mirror candidates.

Inspired by copy-wallet repos, but local and paper-only: a leader's notional is
scaled by a copy ratio, then capped by wallet equity and absolute limits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from hl_observer.fees.hyperliquid_fees import MIN_ORDER_VALUE_USD


@dataclass(frozen=True, slots=True)
class ProportionalSizingConfig:
    copy_ratio: float = 0.05
    max_mirror_notional_usdt: float = 50.0
    max_equity_pct: float = 5.0
    # jamais sous la valeur minimale d'ordre de la plateforme (5 USD était accepté ici, refusé là-bas)
    min_notional_usdt: float = MIN_ORDER_VALUE_USD


@dataclass(frozen=True, slots=True)
class ProportionalSizingDecision:
    accepted: bool
    paper_notional_usdt: float
    leader_notional_usdt: float | None
    copy_ratio: float | None
    capped_by_absolute_limit: bool
    capped_by_equity: bool
    reason: str
    minimum_order_possible_before_costs: bool = False
    minimum_equity_required_before_costs_usdt: float | None = None


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _is_nonfinite_float(value: Any) -> bool:
    return isinstance(value, float) and not math.isfinite(value)


def _rejected(
    reason: str,
    *,
    leader_notional: float | None = None,
    copy_ratio: float | None = None,
    minimum_possible: bool = False,
    minimum_equity: float | None = None,
) -> ProportionalSizingDecision:
    # zero is the actual paper allocation because the decision rejects the order;
    # unknown source notionals/config values remain None rather than becoming zero.
    return ProportionalSizingDecision(
        accepted=False,
        paper_notional_usdt=0.0,
        leader_notional_usdt=leader_notional,
        copy_ratio=copy_ratio,
        capped_by_absolute_limit=False,
        capped_by_equity=False,
        reason=reason,
        minimum_order_possible_before_costs=minimum_possible,
        minimum_equity_required_before_costs_usdt=minimum_equity,
    )


def size_proportional_paper_notional(
    *,
    leader_size: float,
    leader_price: float,
    equity_usdt: float,
    config: ProportionalSizingConfig | None = None,
) -> ProportionalSizingDecision:
    cfg = config or ProportionalSizingConfig()
    size = _finite_number(leader_size)
    price = _finite_number(leader_price)
    equity = _finite_number(equity_usdt)
    if any(_is_nonfinite_float(value) for value in (leader_size, leader_price, equity_usdt)):
        return _rejected("SIZING_INPUT_NONFINITE")
    if size is None or price is None or equity is None or size == 0.0 or price <= 0.0 or equity <= 0.0:
        return _rejected("SIZING_INPUT_INVALID")

    leader_notional = abs(size) * price
    if not math.isfinite(leader_notional) or leader_notional <= 0.0:
        return _rejected("SIZING_RESULT_NONFINITE")

    ratio = _finite_number(cfg.copy_ratio)
    absolute_cap = _finite_number(cfg.max_mirror_notional_usdt)
    equity_pct = _finite_number(cfg.max_equity_pct)
    configured_minimum = _finite_number(cfg.min_notional_usdt)
    if (ratio is None or absolute_cap is None or equity_pct is None or configured_minimum is None
            or ratio < 0.0 or absolute_cap < 0.0 or not 0.0 <= equity_pct <= 100.0 or configured_minimum < 0.0):
        return _rejected("SIZING_CONFIG_INVALID", leader_notional=leader_notional)

    minimum = max(MIN_ORDER_VALUE_USD, configured_minimum)
    raw = leader_notional * ratio
    if not math.isfinite(raw):
        return _rejected("SIZING_RESULT_NONFINITE", leader_notional=leader_notional, copy_ratio=ratio)
    minimum_possible = (
        ratio > 0.0 and equity_pct > 0.0 and raw >= minimum
        and (absolute_cap == 0.0 or absolute_cap >= minimum)
    )
    try:
        minimum_equity = minimum * 100.0 / equity_pct if minimum_possible else None
    except (OverflowError, ZeroDivisionError):
        minimum_equity = None
    if minimum_equity is not None and not math.isfinite(minimum_equity):
        minimum_equity = None
        minimum_possible = False
    if ratio == 0.0 or equity_pct == 0.0:
        return _rejected("MIRROR_DISABLED_BY_CONFIG", leader_notional=leader_notional, copy_ratio=ratio)

    equity_cap = equity * equity_pct / 100.0
    if not math.isfinite(equity_cap):
        return _rejected("SIZING_RESULT_NONFINITE", leader_notional=leader_notional, copy_ratio=ratio)
    capped_absolute = raw > absolute_cap if absolute_cap > 0 else False
    after_absolute = min(raw, absolute_cap) if absolute_cap > 0 else raw
    capped_equity = after_absolute > equity_cap
    notional = min(after_absolute, equity_cap)
    if not math.isfinite(notional):
        return _rejected("SIZING_RESULT_NONFINITE", leader_notional=leader_notional, copy_ratio=ratio,
                         minimum_possible=minimum_possible, minimum_equity=minimum_equity)

    # Un réglage plus bas que le minimum de la plateforme ne peut pas l'abaisser : l'ordre serait refusé.
    if notional < minimum:
        return ProportionalSizingDecision(
            accepted=False,
            paper_notional_usdt=round(notional, 8),
            leader_notional_usdt=round(leader_notional, 8),
            copy_ratio=round(ratio, 8),
            capped_by_absolute_limit=capped_absolute,
            capped_by_equity=capped_equity,
            reason="MIRROR_NOTIONAL_BELOW_MINIMUM",
            minimum_order_possible_before_costs=minimum_possible,
            minimum_equity_required_before_costs_usdt=minimum_equity,
        )
    return ProportionalSizingDecision(
        accepted=True,
        paper_notional_usdt=round(notional, 8),
        leader_notional_usdt=round(leader_notional, 8),
        copy_ratio=round(ratio, 8),
        capped_by_absolute_limit=capped_absolute,
        capped_by_equity=capped_equity,
        reason="MIRROR_SIZE_OK",
        minimum_order_possible_before_costs=minimum_possible,
        minimum_equity_required_before_costs_usdt=minimum_equity,
    )


__all__ = [
    "ProportionalSizingConfig",
    "ProportionalSizingDecision",
    "size_proportional_paper_notional",
]

