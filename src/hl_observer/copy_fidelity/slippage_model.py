"""V15 #204 — Per-coin slippage model (worse for bigger size / thinner liquidity)."""

from __future__ import annotations

from math import isfinite
from numbers import Real


def _finite_real(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not isfinite(result):
        raise ValueError(f"{name} must be a finite real number")
    return result


def slippage_bps(
    *,
    notional_usd: float,
    liquidity_score: float,     # 0..1 (1 = very liquid)
    base_bps: float = 1.0,
    impact_coef: float = 8.0,
    size_ref_usd: float = 1_000.0,
) -> float:
    """Slippage grows with size/size_ref and as liquidity falls toward 0.

    illiquidity = (1 - liquidity_score) clamped; impact = coef * illiquidity * (size/ref).
    """
    liq = _finite_real("liquidity_score", liquidity_score)
    notional = _finite_real("notional_usd", notional_usd)
    base = _finite_real("base_bps", base_bps)
    impact_rate = _finite_real("impact_coef", impact_coef)
    size_reference = _finite_real("size_ref_usd", size_ref_usd)
    if not 0.0 <= liq <= 1.0:
        raise ValueError("liquidity_score must be between 0 and 1")
    if notional < 0.0 or base < 0.0 or impact_rate < 0.0 or size_reference <= 0.0:
        raise ValueError("slippage inputs must be non-negative and size_ref_usd positive")

    illiquidity = 1.0 - liq
    size_factor = notional / size_reference
    impact = impact_rate * illiquidity * size_factor
    result = base + impact
    if not isfinite(result):
        raise ValueError("computed slippage is not finite")
    return round(result, 6)


__all__ = ["slippage_bps"]
