from __future__ import annotations

from hl_observer.risk import risk_gate_runtime as runtime
from hl_observer.risk.risk_gate import RiskGateConfig, RiskGateState, evaluate_risk_gate


def test_d524_runtime_forwards_var_limit_and_fails_closed_when_missing() -> None:
    runtime.set_risk_state(RiskGateState(var_bps=200.0))
    ok, reasons = runtime.risk_gate_check(
        {runtime.FLAG: "1", "HYPERSMART_RISK_MAX_VAR_BPS": "100"}
    )
    assert not ok
    assert "VAR_BUDGET_EXCEEDED>=100.0" in reasons

    runtime.set_risk_state(RiskGateState(var_bps=None))
    ok, reasons = runtime.risk_gate_check(
        {runtime.FLAG: "1", "HYPERSMART_RISK_MAX_VAR_BPS": "100"}
    )
    assert not ok
    assert "VAR_UNMEASURED" in reasons


def test_d524_var_is_disabled_only_when_unconfigured_and_invalid_is_visible() -> None:
    runtime.set_risk_state(RiskGateState(var_bps=None))
    ok, reasons = runtime.risk_gate_check({runtime.FLAG: "1"})
    assert ok
    assert reasons == ()

    ok, reasons = runtime.risk_gate_check(
        {runtime.FLAG: "1", "HYPERSMART_RISK_MAX_VAR_BPS": "unknown"}
    )
    assert not ok
    assert "VAR_LIMIT_INVALID" in reasons


def test_d525_fractional_loss_streak_limit_is_not_truncated() -> None:
    runtime.set_risk_state(RiskGateState(loss_streak=1))
    ok, reasons = runtime.risk_gate_check(
        {runtime.FLAG: "1", "HYPERSMART_RISK_MAX_LOSS_STREAK": "1.9"}
    )
    assert not ok
    assert "LOSS_STREAK_LIMIT_INVALID" in reasons


def test_d525_integer_and_zero_loss_streak_policies_are_explicit() -> None:
    runtime.set_risk_state(RiskGateState(loss_streak=0))
    ok, reasons = runtime.risk_gate_check(
        {runtime.FLAG: "1", "HYPERSMART_RISK_MAX_LOSS_STREAK": "1"}
    )
    assert ok
    assert reasons == ()

    ok, reasons = runtime.risk_gate_check(
        {runtime.FLAG: "1", "HYPERSMART_RISK_MAX_LOSS_STREAK": "0"}
    )
    assert not ok
    assert "LOSS_STREAK_HALT>=0" in reasons


def test_d526_boolean_and_missing_losses_are_unmeasured() -> None:
    verdict = evaluate_risk_gate(RiskGateState(daily_loss_pct=True))
    assert not verdict.ok
    assert "DAILY_LOSS_UNMEASURED" in verdict.reasons

    verdict = evaluate_risk_gate(RiskGateState(daily_loss_pct=None))
    assert not verdict.ok
    assert "DAILY_LOSS_UNMEASURED" in verdict.reasons


def test_d526_numeric_loss_boundary_is_measured() -> None:
    below = evaluate_risk_gate(
        RiskGateState(daily_loss_pct=1.0), RiskGateConfig(max_daily_loss_pct=5.0)
    )
    at_limit = evaluate_risk_gate(
        RiskGateState(daily_loss_pct=5.0), RiskGateConfig(max_daily_loss_pct=5.0)
    )
    assert below.ok
    assert not at_limit.ok
    assert any(reason.startswith("DAILY_LOSS_HALT") for reason in at_limit.reasons)
