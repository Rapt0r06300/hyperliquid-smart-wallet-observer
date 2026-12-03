"""Finite-value, conservative-display, and portfolio aggregation helpers."""

from __future__ import annotations

import math
from decimal import Decimal

from hl_observer.economics.numeric import decimal_value, float_not_above, float_not_below

def _finite_positive(value: object) -> bool:
    if isinstance(value, bool):
        return False
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(parsed) and parsed > 0

def _finite_nonnegative(value: object) -> bool:
    if isinstance(value, bool):
        return False
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(parsed) and parsed >= 0

def _display_pnl(value: object) -> float | None:
    exact = decimal_value(value)
    if exact is None:
        return None
    return float_not_above(exact)

def _display_cost(value: object) -> float | None:
    exact = decimal_value(value)
    if exact is None:
        return None
    return float_not_below(exact)

def _display_risk(value: float) -> float | None:
    return _display_cost(value)

def _combine_leg_notionals(
    existing: tuple[float, ...],
    added: tuple[float, ...],
) -> tuple[float, ...]:
    if len(existing) != len(added):
        raise ValueError("capital leg schemas must have the same length")
    return tuple(
        float(current) + float(increment)
        for current, increment in zip(existing, added, strict=True)
    )

def _minimum_optional(
    left: float | None,
    right: float | None,
) -> float | None:
    values = [float(value) for value in (left, right) if value is not None and _finite_positive(value)]
    return min(values) if values else None
