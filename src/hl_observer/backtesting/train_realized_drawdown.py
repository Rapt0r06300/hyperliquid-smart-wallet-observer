"""Realized (settlement-time) drawdown for TRAIN statistics.

10/12/2026 : extrait tel quel de ``train_statistics`` (le fichier dépassait son plafond de lignes) ;
``train_statistics.summarize_realized_drawdown`` reste le point d'entrée public (ré-export).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from decimal import Decimal, localcontext
from typing import Any

from hl_observer.backtesting.train_statistics_numeric import LCB_DECIMAL_PRECISION, SCHEMA_VERSION
from hl_observer.economics.numeric import decimal_sum, decimal_value, float_not_above


def summarize_realized_drawdown(
    rows: Iterable[Mapping[str, Any]],
    *,
    value_key: str,
    settlement_timestamp_key: str,
    initial_equity_usd: object,
) -> dict[str, Any]:
    """Measure drawdown from realized PnL at causal settlement times only.

    Rows sharing a millisecond are applied atomically because their within-timestamp order is
    unknown. Open-position marks are deliberately excluded; this is not a liquidation drawdown.
    Any malformed row makes the result unmeasurable instead of silently shrinking the sample.
    """
    initial = decimal_value(initial_equity_usd)
    if initial is None or isinstance(initial_equity_usd, bool) or initial <= 0:
        return {
            "schema_version": SCHEMA_VERSION,
            "status": "UNMEASURABLE",
            "reason": "INVALID_INITIAL_EQUITY",
            "rows_received": 0,
            "invalid_rows": 0,
            "settlement_curve": [],
            "max_realized_drawdown_usd": None,
            "max_realized_drawdown_usd_exact_decimal": None,
            "max_realized_drawdown_pct": None,
            "open_position_liquidation_included": False,
        }

    material = list(rows)
    by_timestamp: dict[int, list[Decimal]] = defaultdict(list)
    invalid_rows = 0
    for row in material:
        if not isinstance(row, Mapping):
            invalid_rows += 1
            continue
        raw_value = row.get(f"{value_key}_exact_decimal")
        value = decimal_value(raw_value if raw_value is not None else row.get(value_key))
        raw_timestamp = row.get(settlement_timestamp_key)
        timestamp = decimal_value(raw_timestamp)
        if (
            value is None
            or float_not_above(value) is None
            or timestamp is None
            or isinstance(raw_timestamp, bool)
            or timestamp <= 0
            or timestamp != timestamp.to_integral_value()
        ):
            invalid_rows += 1
            continue
        by_timestamp[int(timestamp)].append(value)

    def unmeasurable(reason: str) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "status": "UNMEASURABLE",
            "reason": reason,
            "rows_received": len(material),
            "invalid_rows": invalid_rows,
            "settlement_count": len(by_timestamp),
            "settlement_curve": [],
            "max_realized_drawdown_usd": None,
            "max_realized_drawdown_usd_exact_decimal": None,
            "max_realized_drawdown_pct": None,
            "open_position_liquidation_included": False,
        }

    if invalid_rows:
        return unmeasurable("INVALID_OR_MISSING_SETTLEMENT_DATA")
    if not by_timestamp:
        return unmeasurable("NO_REALIZED_SETTLEMENTS")

    curve: list[dict[str, Any]] = [{
        "settlement_ts_ms": None,
        "net_pnl_usd_exact_decimal": "0",
        "equity_usd_exact_decimal": format(initial, "f"),
        "high_watermark_usd_exact_decimal": format(initial, "f"),
        "drawdown_usd_exact_decimal": "0",
    }]
    equity = initial
    high_watermark = initial
    maximum_drawdown = Decimal(0)
    maximum_drawdown_pct = Decimal(0)
    with localcontext() as context:
        context.prec = LCB_DECIMAL_PRECISION
        for timestamp in sorted(by_timestamp):
            pnl = decimal_sum(by_timestamp[timestamp])
            if pnl is None:
                return unmeasurable("SETTLEMENT_SUM_UNREPRESENTABLE")
            equity += pnl
            high_watermark = max(high_watermark, equity)
            drawdown = max(Decimal(0), high_watermark - equity)
            drawdown_pct = drawdown * Decimal(100) / high_watermark
            maximum_drawdown = max(maximum_drawdown, drawdown)
            maximum_drawdown_pct = max(maximum_drawdown_pct, drawdown_pct)
            curve.append({
                "settlement_ts_ms": timestamp,
                "net_pnl_usd_exact_decimal": format(pnl, "f"),
                "equity_usd_exact_decimal": format(equity, "f"),
                "high_watermark_usd_exact_decimal": format(high_watermark, "f"),
                "drawdown_usd_exact_decimal": format(drawdown, "f"),
            })

    drawdown_float = float_not_above(maximum_drawdown)
    drawdown_pct_float = float_not_above(maximum_drawdown_pct)
    if drawdown_float is None or drawdown_pct_float is None:
        return unmeasurable("DRAWDOWN_NOT_NUMERICALLY_REPRESENTABLE")
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "MEASURABLE",
        "reason": None,
        "rows_received": len(material),
        "invalid_rows": 0,
        "settlement_count": len(by_timestamp),
        "settlement_curve": curve,
        "max_realized_drawdown_usd": drawdown_float,
        "max_realized_drawdown_usd_exact_decimal": format(maximum_drawdown, "f"),
        "max_realized_drawdown_pct": drawdown_pct_float,
        "open_position_liquidation_included": False,
        "same_timestamp_policy": "AGGREGATE_PNL_AT_TIMESTAMP_NO_INTRATIMESTAMP_ORDER",
    }


__all__ = ["summarize_realized_drawdown"]
