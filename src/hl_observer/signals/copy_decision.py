"""Unified copy-decision gate (V12 H - deny-by-default, taxonomie §17).

A single pure function that runs the copy-eligibility gates IN ORDER, deny-by-default,
each failure expressed as a canonical NO_TRADE reason (the 7-attribute schema). It does
NOT replace the existing risk engine internals; it is the taxonomy-aligned facade the
dashboard / DecisionLedger can use uniformly. Composes lifecycle_gate + the taxonomy.

Pure / deterministic: takes already-computed features, returns a decision. No I/O, no
order, no fabricated data. Missing required inputs -> INSUFFICIENT_DATA (never guessed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from hl_observer.signals.lifecycle_gate import lifecycle_no_trade_code
from hl_observer.signals.no_trade_taxonomy import NoTradeReason, reason


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


@dataclass(frozen=True, slots=True)
class CopyInputs:
    # Optional evidence is preserved as optional in the contract; the decision gate
    # blocks when market quality has not actually been measured.
    source_usable: bool | None = True
    lifecycle_action: str | None = None      # PositionAction value, optional
    has_known_position: bool = True
    quotes_agree: bool | None = True
    mid_available: bool = True
    signal_age_ms: int | None = None
    max_signal_age_ms: int = 30_000
    liquidity_score: float | None = None
    min_liquidity_score: float = 0.0
    spread_bps: float | None = None
    max_spread_bps: float = 1e9
    net_edge_bps: float | None = None
    min_edge_bps: float = 0.0
    # V26 L1 — vetos funding/tendance (None = inconnu = ne bloque jamais)
    funding_spike: bool | None = None
    funding_warmup: bool | None = None
    edge_trend_decreasing: bool | None = None


@dataclass(frozen=True, slots=True)
class CopyDecision:
    accepted: bool
    reason: NoTradeReason | None
    checks_passed: tuple[str, ...]

    @property
    def reason_code(self) -> str | None:
        return self.reason.reason_code if self.reason is not None else None


def evaluate_copy_candidate(inp: CopyInputs) -> CopyDecision:
    passed: list[str] = []

    def block(code: str, **kw) -> CopyDecision:
        return CopyDecision(accepted=False, reason=reason(code, **kw), checks_passed=tuple(passed))

    # 1) source usable (deny-by-default upstream feeds this)
    if inp.source_usable is None:
        return block("INSUFFICIENT_DATA", missing_data=("usable_source",))
    if not inp.source_usable:
        return block("INSUFFICIENT_DATA", missing_data=("usable_source",))
    passed.append("source_usable")

    # 2) lifecycle (UNKNOWN / FLIP / ORPHAN_CLOSE)
    if inp.lifecycle_action is not None:
        lc = lifecycle_no_trade_code(inp.lifecycle_action, has_known_position=inp.has_known_position)
        if lc is not None:
            return block(lc)
        passed.append("lifecycle")

    # 3) Observed mark/book agreement (unknown is missing evidence, not agreement)
    if inp.quotes_agree is None:
        return block("INSUFFICIENT_DATA", missing_data=("quote_reconciliation",))
    if not inp.quotes_agree:
        return block("SOURCE_CONFLICT")
    passed.append("quotes_agree")

    # 4) mark available
    if not inp.mid_available:
        return block("MID_MISSING")
    passed.append("mid")

    # 5) signal freshness
    if inp.signal_age_ms is None:
        return block("INSUFFICIENT_DATA", missing_data=("signal_age_ms",))
    if inp.signal_age_ms > inp.max_signal_age_ms:
        return block("SIGNAL_TOO_OLD")
    passed.append("freshness")

    # 6) liquidity: an absent or malformed score is not a successful check.
    liquidity = _finite_number(inp.liquidity_score)
    if liquidity is None:
        missing = "liquidity_score" if inp.liquidity_score is None else "valid_liquidity_score"
        return block("INSUFFICIENT_DATA", missing_data=(missing,))
    min_liquidity = _finite_number(inp.min_liquidity_score)
    if min_liquidity is None or not 0.0 <= min_liquidity <= 1.0 or not 0.0 <= liquidity <= 1.0:
        return block("INSUFFICIENT_DATA", missing_data=("liquidity_score_in_[0,1]",))
    if liquidity < min_liquidity:
        return block("LIQUIDITY_TOO_LOW")
    passed.append("liquidity")

    # 7) spread: never call an unobserved quote acceptable.
    spread = _finite_number(inp.spread_bps)
    if spread is None:
        missing = "spread_bps" if inp.spread_bps is None else "valid_spread_bps"
        return block("INSUFFICIENT_DATA", missing_data=(missing,))
    max_spread = _finite_number(inp.max_spread_bps)
    if max_spread is None or max_spread < 0.0 or spread < 0.0:
        return block("INSUFFICIENT_DATA", missing_data=("nonnegative_finite_spread_bps",))
    if spread > max_spread:
        return block("SPREAD_TOO_WIDE")
    passed.append("spread")

    # 8) net edge after costs
    if inp.net_edge_bps is None:
        return block("EDGE_UNMEASURABLE")
    if inp.net_edge_bps < inp.min_edge_bps:
        return block("EDGE_REMAINING_TOO_LOW")
    passed.append("edge")

    # 9) funding sain (V26 L1, repo 32) — None (inconnu) ne bloque jamais
    if inp.funding_spike is True:
        return block("FUNDING_SPIKE")
    if inp.funding_warmup is True:
        return block("FUNDING_HISTORY_WARMUP")
    passed.append("funding_sane")

    # 10) edge stable (V26 L1, repo 32) — None (pas assez d'historique) ne bloque jamais
    if inp.edge_trend_decreasing is True:
        return block("EDGE_TRENDING_DOWN")
    passed.append("edge_trend")

    return CopyDecision(accepted=True, reason=None, checks_passed=tuple(passed))


__all__ = ["CopyInputs", "CopyDecision", "evaluate_copy_candidate"]
