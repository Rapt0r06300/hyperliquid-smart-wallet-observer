"""V13 #158 — Panneau risque PAPER (lecture seule), langage simple.

Compose : VaR/CVaR (risk.var_cvar) sur les derniers trades réels, stress test
(risk.stress_test) sur les positions ouvertes, alertes de seuils (risk.breach_alerts) et
disjoncteur (kill switch). Phrases claires pour débutant ; état vide honnête ; 0 ordre.
"""

from __future__ import annotations

import math
from typing import Any

from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.risk.breach_alerts import check_breaches
from hl_observer.risk.stress_test import worst_case
from hl_observer.risk.var_cvar import historical_cvar, historical_var


def risk_context_from_snapshot(
    snapshot: dict[str, Any],
    *,
    snapshot_age_ms: int,
    max_mark_age_ms: int,
) -> dict[str, Any]:
    """Return a current risk context only when every snapshot mark is provable.

    The file timestamp is not itself evidence of a fresh market mark. For open
    positions, freshness is the mark age recorded in the snapshot plus the time
    elapsed since that snapshot was exported.
    """

    def finite_number(value: Any) -> float | None:
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    def unavailable(reason: str) -> dict[str, Any]:
        return {"available": False, "reason": reason, "positions": None, "equity": None}

    if (
        isinstance(snapshot_age_ms, bool)
        or not isinstance(snapshot_age_ms, int)
        or isinstance(max_mark_age_ms, bool)
        or not isinstance(max_mark_age_ms, int)
        or snapshot_age_ms < 0
        or max_mark_age_ms <= 0
        or snapshot_age_ms > max_mark_age_ms
    ):
        return unavailable("SNAPSHOT_STALE_OR_INVALID_AGE")

    equity_row = snapshot.get("equity")
    bot = snapshot.get("bot_simulation")
    if not isinstance(equity_row, dict) or not isinstance(bot, dict):
        return unavailable("SNAPSHOT_MISSING_CANONICAL_EQUITY_CONTEXT")
    if equity_row.get("valuation_status") != "COMPLETE":
        return unavailable("SNAPSHOT_EQUITY_NOT_COMPLETE")

    equity = finite_number(equity_row.get("current_equity_usdt"))
    net_pnl = finite_number(equity_row.get("current_pnl_usdc"))
    realized_pnl = finite_number(equity_row.get("realized_pnl_usdc"))
    unrealized_pnl = finite_number(equity_row.get("unrealized_pnl_usdc"))
    starting_equity = finite_number(snapshot.get("starting_equity_usdt"))
    available_marks = equity_row.get("market_marks_available")
    missing_marks = equity_row.get("market_marks_missing")
    positions = bot.get("open_positions")
    if (
        equity is None
        or equity <= 0.0
        or net_pnl is None
        or realized_pnl is None
        or unrealized_pnl is None
        or starting_equity is None
        or starting_equity <= 0.0
        or abs(net_pnl - realized_pnl - unrealized_pnl) > 0.02
        or abs(equity - starting_equity - net_pnl) > 0.02
        or isinstance(available_marks, bool)
        or not isinstance(available_marks, int)
        or isinstance(missing_marks, bool)
        or not isinstance(missing_marks, int)
        or not isinstance(positions, list)
        or missing_marks != 0
        or available_marks != len(positions)
    ):
        return unavailable("SNAPSHOT_EQUITY_OR_MARK_COUNTS_INVALID")

    normalized_positions: list[dict[str, Any]] = []
    for position in positions:
        if not isinstance(position, dict) or position.get("market_mark_available") is not True:
            return unavailable("OPEN_POSITION_MARK_NOT_PROVEN")
        side = str(position.get("direction") or position.get("side") or "").upper()
        mark = finite_number(position.get("mark_price"))
        mark_age = finite_number(position.get("mark_age_ms"))
        notional = finite_number(position.get("notional_usdt"))
        if (
            side not in {"LONG", "SHORT"}
            or mark is None
            or mark <= 0.0
            or mark_age is None
            or mark_age < 0.0
            or mark_age + snapshot_age_ms > max_mark_age_ms
            or notional is None
            or notional <= 0.0
        ):
            return unavailable("OPEN_POSITION_MARK_STALE_OR_INVALID")
        normalized_positions.append({"side": side, "notional_usdt": notional})

    return {
        "available": True,
        "reason": None,
        "positions": normalized_positions,
        "equity": equity,
    }


def build_risk_panel(
    *,
    recent_trade_pnls: list[float] | None = None,
    open_positions: list[dict] | None = None,
    equity: float | None = None,
    start_equity: float = PAPER_EQUITY_USD,
    daily_loss_pct: float | None = None,
    monthly_loss_pct: float | None = None,
    drawdown_pct: float | None = None,
    kill_switch_tripped: bool | None = None,
    confidence: float = 0.95,
    positions_available: bool | None = None,
    equity_available: bool | None = None,
    valuation_unavailable_reason: str | None = None,
) -> dict:
    pnls = []
    for value in recent_trade_pnls or []:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(number):
            pnls.append(number)
    positions = list(open_positions or [])
    explicit_context_unavailable = (
        positions_available is False
        or equity_available is False
        or bool(valuation_unavailable_reason)
    )
    if positions_available is None:
        positions_available = open_positions is not None
    if equity_available is None:
        equity_available = equity is not None

    var = historical_var(pnls, confidence=confidence) if len(pnls) >= 2 else None
    cvar = historical_cvar(pnls, confidence=confidence) if len(pnls) >= 2 else None
    worst = worst_case(positions) if positions_available and positions else None
    exposure = (
        round(sum(abs(float(p.get("notional_usdt") or p.get("open_exposure_usdt") or 0.0))
                  for p in positions), 2)
        if positions_available
        else None
    )

    total_loss_pct = None
    if equity_available and equity is not None and start_equity > 0:
        total_loss_pct = max(0.0, (float(start_equity) - float(equity)) / float(start_equity) * 100.0)

    unassessed_components = [
        name
        for name, value in (
            ("daily_loss", daily_loss_pct),
            ("monthly_loss", monthly_loss_pct),
            ("drawdown", drawdown_pct),
            ("kill_switch", kill_switch_tripped),
        )
        if value is None
    ]
    alerts = check_breaches(
        daily_loss_pct=daily_loss_pct if daily_loss_pct is not None else 0.0,
        monthly_loss_pct=monthly_loss_pct if monthly_loss_pct is not None else 0.0,
        drawdown_pct=drawdown_pct if drawdown_pct is not None else 0.0,
        total_loss_pct=total_loss_pct if total_loss_pct is not None else 0.0,
    )
    breached = [a for a in alerts if str(a.get("severity", "")).upper() == "BREACH"]
    valuation_available = bool(positions_available and equity_available and equity is not None)
    assessment_available = valuation_available and not unassessed_components
    halted = (
        True
        if kill_switch_tripped is True or breached
        else False
        if assessment_available
        else None
    )

    empty = (
        len(pnls) < 2
        and not positions
        and equity is None
        and not explicit_context_unavailable
    )
    if empty:
        plain = ("Pas encore assez de trades pour mesurer le risque. Le panneau se remplira "
                 "au fil de la simulation.")
    elif not assessment_available:
        bits = []
        if var is not None:
            bits.append(f"VaR historique des trades clos : {var:.2f} $")
        if not valuation_available:
            bits.append("les positions ouvertes ou leur valorisation sont indisponibles")
        if unassessed_components:
            bits.append("contrôles non mesurés : " + ", ".join(unassessed_components))
        bits.append(
            "disjoncteur DÉCLENCHÉ"
            if halted is True
            else "disjoncteur non évalué avec les données actuelles"
        )
        plain = "Risque partiel : " + " ; ".join(bits) + "."
    else:
        bits = []
        if var is not None:
            bits.append(f"95% du temps, une perte sur un trade ne dépasse pas {var:.2f} $")
        if worst is not None:
            bits.append(f"dans le pire choc simulé ({int(worst['shock_pct']*100)}%), "
                        f"le portefeuille bougerait de {worst['pnl_usdc']:.2f} $")
        bits.append("disjoncteur DÉCLENCHÉ (trading en pause)" if halted else "disjoncteur OK")
        plain = "Risque : " + " ; ".join(bits) + "."

    return {
        "var_usdc": None if var is None else round(var, 4),
        "cvar_usdc": None if cvar is None else round(cvar, 4),
        "confidence": confidence,
        "worst_case": worst,
        "open_exposure_usdc": exposure,
        "total_loss_pct": round(total_loss_pct, 4) if total_loss_pct is not None else None,
        "halted": halted,
        "valuation_available": valuation_available,
        "risk_assessment_available": assessment_available,
        "unassessed_components": unassessed_components,
        "valuation_unavailable_reason": valuation_unavailable_reason,
        "alerts": alerts,
        "n_trades": len(pnls),
        "plain_summary": plain,
        "empty": empty,
        "context_only": True,
    }


__all__ = ["build_risk_panel"]
