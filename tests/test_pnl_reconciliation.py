from __future__ import annotations

from dataclasses import replace

import pytest

from hl_observer.simulation.pnl_reconciliation import (
    pnl_reconciliation_safety_receipt,
    reconcile_pnl,
)


def test_pnl_reconciliation_accepts_exact_equation():
    result = reconcile_pnl(
        starting_balance_usdc=1000,
        realized_pnl_usdc=12,
        unrealized_pnl_usdc=-3,
        fees_paid_usdc=1.5,
        funding_net_usdc=0.25,
        actual_equity_usdc=1007.75,
    )

    assert result.ok
    assert result.diff_usdc == 0


def test_pnl_reconciliation_warns_on_mismatch():
    result = reconcile_pnl(
        starting_balance_usdc=1000,
        realized_pnl_usdc=1,
        unrealized_pnl_usdc=1,
        fees_paid_usdc=0,
        funding_net_usdc=0,
        actual_equity_usdc=1000,
    )

    assert not result.ok
    assert result.warnings == ("PNL_RECONCILIATION_MISMATCH",)


def test_safety_receipt_rejects_mismatch_and_nonfinite_evidence():
    mismatch = reconcile_pnl(
        starting_balance_usdc=100,
        realized_pnl_usdc=0,
        unrealized_pnl_usdc=0,
        fees_paid_usdc=0,
        funding_net_usdc=0,
        actual_equity_usdc=90,
    )
    nonfinite = reconcile_pnl(
        starting_balance_usdc=100,
        realized_pnl_usdc=float("nan"),
        unrealized_pnl_usdc=0,
        fees_paid_usdc=0,
        funding_net_usdc=0,
        actual_equity_usdc=100,
    )

    assert pnl_reconciliation_safety_receipt(mismatch)["status"] == "REJECTED"
    assert pnl_reconciliation_safety_receipt(nonfinite)["status"] == "REJECTED"


def test_safety_receipt_exposes_equation_inputs_and_tolerance():
    result = reconcile_pnl(
        starting_balance_usdc=100,
        realized_pnl_usdc=2,
        unrealized_pnl_usdc=-1,
        fees_paid_usdc=0.25,
        funding_net_usdc=-0.1,
        actual_equity_usdc=100.65,
        tolerance_usdc=0.001,
    )

    receipt = pnl_reconciliation_safety_receipt(result)

    assert receipt["status"] == "PROVEN"
    assert receipt["components_usdc"] == {
        "starting_balance": 100.0,
        "realized_pnl": 2.0,
        "unrealized_pnl": -1.0,
        "fees_paid": 0.25,
        "funding_net": -0.1,
        "actual_equity": 100.65,
    }
    assert receipt["tolerance_usdc"] == 0.001
    assert receipt["warnings"] == []


def test_safety_receipt_rejects_forged_inconsistent_result():
    valid = reconcile_pnl(
        starting_balance_usdc=100,
        realized_pnl_usdc=1,
        unrealized_pnl_usdc=0,
        fees_paid_usdc=0,
        funding_net_usdc=0,
        actual_equity_usdc=101,
    )

    forged = replace(valid, diff_usdc=0.5)

    assert pnl_reconciliation_safety_receipt(forged)["status"] == "REJECTED"


@pytest.mark.parametrize(
    "field",
    [
        "starting_balance_usdc",
        "realized_pnl_usdc",
        "unrealized_pnl_usdc",
        "fees_paid_usdc",
        "funding_net_usdc",
        "actual_equity_usdc",
        "tolerance_usdc",
    ],
)
def test_reconciliation_rejects_boolean_components(field):
    values = {
        "starting_balance_usdc": 100,
        "realized_pnl_usdc": 0,
        "unrealized_pnl_usdc": 0,
        "fees_paid_usdc": 0,
        "funding_net_usdc": 0,
        "actual_equity_usdc": 100,
        "tolerance_usdc": 0.0001,
    }
    values[field] = True

    result = reconcile_pnl(**values)

    assert result.ok is False
    assert result.expected_equity_usdc is None
    assert result.actual_equity_usdc is None


@pytest.mark.parametrize("fees_paid_usdc", [-1, -0.01])
def test_reconciliation_rejects_unexplained_negative_fees(fees_paid_usdc):
    result = reconcile_pnl(
        starting_balance_usdc=100,
        realized_pnl_usdc=0,
        unrealized_pnl_usdc=0,
        fees_paid_usdc=fees_paid_usdc,
        funding_net_usdc=0,
        actual_equity_usdc=100 - fees_paid_usdc,
    )

    assert result.ok is False
    assert "PNL_FEE_NEGATIVE" in result.warnings


def test_negative_funding_is_valid_when_the_equity_equation_matches():
    result = reconcile_pnl(
        starting_balance_usdc=100,
        realized_pnl_usdc=0,
        unrealized_pnl_usdc=0,
        fees_paid_usdc=0,
        funding_net_usdc=-0.25,
        actual_equity_usdc=99.75,
    )

    assert result.ok is True
