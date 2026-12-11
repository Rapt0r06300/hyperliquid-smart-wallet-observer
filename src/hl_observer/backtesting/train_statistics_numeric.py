"""Certified decimal interval helpers for TRAIN-only statistics."""
from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from fractions import Fraction
from functools import lru_cache

LCB_DECIMAL_PRECISION = 80
# 10/12/2026 : défini ici pour que train_statistics et train_realized_drawdown partagent UNE valeur
# sans import circulaire (train_statistics le ré-exporte, inchangé).
SCHEMA_VERSION = "hypersmart.train_selection_statistics.v3"
NORMAL_TAIL_COEFFICIENT_UPPER_BOUND = Decimal("0.41")
NORMAL_CRITICAL_Z_SEARCH_UPPER_BOUND = Decimal("40")


def _normal_tail_upper_bound(z: Decimal) -> Decimal | None:
    """Return a Decimal upper enclosure for P[N(0,1) <= -z], z > 0.

    Mills' inequality gives tail(z) < exp(-z²/2)/(sqrt(2*pi)*z).
    Since pi > 3 and 0.41² * 6 > 1, 1/sqrt(2*pi) < 0.41.
    Decimal.exp is correctly rounded; the exponent and result are widened
    outwards before the remaining operations are rounded toward +infinity.
    """
    if not isinstance(z, Decimal) or not z.is_finite() or z <= 0:
        return None
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        context.rounding = ROUND_FLOOR
        z_squared_lower = z * z
        context.rounding = ROUND_CEILING
        exponent_upper = z_squared_lower.copy_negate() / Decimal(2)
        exp_nearest = exponent_upper.exp()
        exp_upper = context.next_plus(exp_nearest)
        numerator_upper = NORMAL_TAIL_COEFFICIENT_UPPER_BOUND * exp_upper
        return numerator_upper / z


@lru_cache(maxsize=512)
def _certified_normal_critical_value_upper_bound(alpha: float) -> Decimal:
    """Find a conservative Decimal z whose certified normal tail is <= alpha.

    The bisection is only an efficiency choice. Every returned endpoint is
    accepted only after an outward-rounded Mills bound proves the tail claim.
    """
    if not math.isfinite(alpha) or not 0 < alpha < 0.5:
        raise ValueError("alpha must be finite and strictly between zero and 0.5")
    alpha_exact = Decimal.from_float(alpha)
    low = Decimal(0)
    high = NORMAL_CRITICAL_Z_SEARCH_UPPER_BOUND
    high_tail = _normal_tail_upper_bound(high)
    if high_tail is None or high_tail > alpha_exact:
        raise ArithmeticError("could not certify the normal critical-value bracket")
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        for _ in range(512):
            midpoint = (low + high) / Decimal(2)
            if midpoint in (low, high):
                break
            tail_upper = _normal_tail_upper_bound(midpoint)
            if tail_upper is not None and tail_upper <= alpha_exact:
                high = midpoint
            else:
                low = midpoint
    final_tail_upper = _normal_tail_upper_bound(high)
    if final_tail_upper is None or final_tail_upper > alpha_exact:
        raise ArithmeticError("normal critical-value upper bound failed verification")
    return high


def _fraction_decimal_interval(value: Fraction) -> tuple[Decimal, Decimal]:
    """Convert an exact rational to enclosing 80-digit Decimal endpoints."""
    numerator = Decimal(value.numerator)
    denominator = Decimal(value.denominator)
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        context.rounding = ROUND_FLOOR
        lower = numerator / denominator
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        context.rounding = ROUND_CEILING
        upper = numerator / denominator
    return lower, upper


def _sqrt_decimal_interval(
    radicand_lower: Decimal, radicand_upper: Decimal
) -> tuple[Decimal, Decimal]:
    """Enclose square root using correctly-rounded Decimal.sqrt and adjacent ulps."""
    if radicand_lower < 0 or radicand_upper < radicand_lower:
        raise ValueError("invalid nonnegative radicand interval")
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        lower_nearest = radicand_lower.sqrt()
        lower = max(Decimal(0), context.next_minus(lower_nearest))
        upper_nearest = radicand_upper.sqrt()
        upper = context.next_plus(upper_nearest)
    return lower, upper


def _lcb_rounding_interval(
    daily_values: list[Decimal], z_upper: Decimal
) -> tuple[Decimal, Decimal]:
    """Enclose exact LCB arithmetic over exact Decimal daily observations."""
    count = len(daily_values)
    if count < 2:
        raise ValueError("at least two daily values are required")
    exact = [Fraction(value) for value in daily_values]
    total = sum(exact, Fraction(0))
    mean = total / count
    squared_deviations = sum(((value - mean) ** 2 for value in exact), Fraction(0))
    radicand = squared_deviations * count / (count - 1)
    total_lower, total_upper = _fraction_decimal_interval(total)
    radicand_lower, radicand_upper = _fraction_decimal_interval(radicand)
    root_lower, root_upper = _sqrt_decimal_interval(radicand_lower, radicand_upper)
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        context.rounding = ROUND_CEILING
        penalty_upper = z_upper * root_upper
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        context.rounding = ROUND_FLOOR
        lower = total_lower - penalty_upper
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        context.rounding = ROUND_FLOOR
        penalty_lower = z_upper * root_lower
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        context.rounding = ROUND_CEILING
        upper = total_upper - penalty_lower
    if upper < lower:
        raise ArithmeticError("outward LCB interval is inverted")
    return lower, upper
