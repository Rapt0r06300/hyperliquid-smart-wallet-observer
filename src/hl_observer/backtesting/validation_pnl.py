"""Extraction du PnL net et mesures de base des gates de validation (paper-only, pur).

10/12/2026 : extrait tel quel de ``validation_gates`` (le fichier dépassait 800 lignes) ; tous ces noms
restent importables depuis ``hl_observer.backtesting.validation_gates`` (ré-export).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

_PNL_FIELDS = ("net_pnl_usdc", "net_pnl_usd", "net_pnl", "pnl")


def _finite_pnl(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if math.isfinite(numeric) else None


def _extract_pnl(trade: Any) -> tuple[float | None, bool]:
    """Return one consistent net value and whether aliases contradict."""
    if isinstance(trade, (int, float)) and not isinstance(trade, bool):
        return _finite_pnl(trade), False
    if isinstance(trade, Mapping):
        supplied = [trade[field] for field in _PNL_FIELDS if field in trade and trade[field] is not None]
    else:
        supplied = [
            value
            for field in _PNL_FIELDS
            if (value := getattr(trade, field, None)) is not None
        ]
    if not supplied:
        return None, False
    parsed = [_finite_pnl(value) for value in supplied]
    if any(value is None for value in parsed):
        return None, False
    values = [value for value in parsed if value is not None]
    if any(not math.isclose(value, values[0], rel_tol=0.0, abs_tol=1e-12) for value in values[1:]):
        return None, True
    return values[0], False


def _pnls(trades: Any) -> list[float]:
    """Extract only finite, internally consistent net PnL values."""
    out: list[float] = []
    for t in trades or ():
        value, _conflict = _extract_pnl(t)
        if value is not None:
            out.append(value)
    return out


def profit_factor(pnls: list[float]) -> float:
    if any(not math.isfinite(float(p)) for p in pnls):
        return float("nan")
    wins = sum(p for p in pnls if p > 0)
    losses = -sum(p for p in pnls if p < 0)
    if losses <= 0:
        return float("inf") if wins > 0 else 0.0
    return wins / losses


def max_drawdown(pnls: list[float]) -> float:
    eq = peak = dd = 0.0
    for p in pnls:
        eq += p
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def _pf_str(pf: float):
    if math.isnan(float(pf)):
        return "nan"
    return "inf" if pf == float("inf") else round(pf, 3)


__all__ = ["_PNL_FIELDS", "_extract_pnl", "_finite_pnl", "_pf_str", "_pnls", "max_drawdown", "profit_factor"]
