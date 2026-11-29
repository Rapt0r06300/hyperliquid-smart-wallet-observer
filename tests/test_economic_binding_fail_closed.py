from __future__ import annotations

import hashlib
import json

from hl_observer.simulation.economic_campaigns import ANTI_LOOKAHEAD_SCHEMA, _finish
from hl_observer.simulation.economic_family_scoreboard import _finalize
from hl_observer.simulation.economic_objective import evaluate_objective


def _anti_lookahead_receipt() -> dict[str, object]:
    receipt: dict[str, object] = {
        "schema_version": ANTI_LOOKAHEAD_SCHEMA,
        "method": "ONLINE_PRIOR_ALIGNED_RETURNS_ONLY",
        "future_exit_excluded_from_entry": True,
        "paper_read_only": True,
        "real_execution": False,
    }
    receipt["receipt_sha256"] = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return receipt


def _segment(
    *,
    gross: float,
    net: float,
    trade_hash: str,
    fees: float,
    spread: float,
    slippage: float,
    latency: float,
    **flags,
) -> dict[str, object]:
    return {
        "gross_pnl_usd": gross,
        "fees_usd": fees,
        "spread_cost_usd": spread,
        "slippage_cost_usd": slippage,
        "latency_cost_usd": latency,
        "net_pnl_usd": net,
        "sample_count": 2,
        "liquidatable_net": True,
        "duplicate_trade_ids": 0,
        "trade_ids_count": 2,
        "trade_ids_sha256": trade_hash * 64,
        **flags,
    }


def _positive_below_reference_without_binding() -> dict[str, object]:
    receipt = _anti_lookahead_receipt()
    return {
        "family": "copy_vault",
        "paper_read_only": True,
        "real_execution": False,
        "starting_capital_usd": 100.0,
        "parameters_frozen": True,
        "opened_positions": 4,
        "closed_positions": 4,
        "gross_pnl_usd": 4.0,
        "fees_usd": 0.3,
        "spread_cost_usd": 0.2,
        "slippage_cost_usd": 0.2,
        "latency_cost_usd": 0.2,
        "net_pnl_usd": 3.1,
        "LIQUIDATABLE_NET": True,
        "duplicate_trade_ids": 0,
        "trade_ids_count": 4,
        "trade_ids_sha256": "a" * 64,
        "oos": _segment(
            gross=1.7,
            net=1.3,
            trade_hash="b",
            fees=0.2,
            spread=0.1,
            slippage=0.1,
            latency=0.0,
            no_lookahead=True,
            anti_lookahead_receipt=receipt,
        ),
        "forward": _segment(
            gross=2.3,
            net=1.8,
            trade_hash="c",
            fees=0.1,
            spread=0.1,
            slippage=0.1,
            latency=0.2,
            post_freeze=True,
            no_lookahead=True,
            anti_lookahead_receipt=receipt,
        ),
        "placebos": {"beaten": True},
        "vault_generalization": {"sample_count": 20, "net_bps": 3.0},
        "copy_checkpoint_integrity": {
            "schema_version": "hypersmart.copy_vault_checkpoint_integrity.v1",
            "receipt_valid": True,
            "writer_role": "BOUND_WRITER",
            "writer_run_id": "writer-clean-1",
            "clean_epoch_ms": 1_000,
            "duplicate_checkpoint_ids": 0,
            "quarantined_checkpoint_metaorders": 0,
            "proof_trade_count": 4,
            "expected_proof_trade_count": 4,
            "all_proof_trades_exact_checkpoint_bound": True,
            "all_proof_trades_same_writer_run": True,
            "all_proof_trades_post_clean_epoch": True,
        },
        "daily_target_required": False,
        "economic_contract": None,
    }


def _assert_binding_blocks_eligibility(result: dict[str, object]) -> None:
    assert result["economic_binding"]["ready"] is False
    assert result["objective_status"] == "NON_ATTEINT"
    assert result["eligible_net_pnl_usd"] is None
    assert result["quality_gates_passed"] is False
    assert any(
        reason.startswith("ECONOMIC_BINDING_INVALID:")
        for reason in result["objective_reasons"]
    )


def test_campaign_does_not_admit_positive_net_when_economic_binding_is_missing() -> None:
    evidence = _positive_below_reference_without_binding()
    baseline = evaluate_objective(evidence)
    assert baseline["objective_status"] == "POSITIF_SOUS_REPERE"
    assert abs(baseline["eligible_net_pnl_usd"] - 3.1) < 1e-9
    _assert_binding_blocks_eligibility(_finish(evidence))


def test_scoreboard_does_not_admit_positive_net_when_economic_binding_is_missing() -> None:
    evidence = _positive_below_reference_without_binding()
    baseline = evaluate_objective(evidence)
    assert baseline["objective_status"] == "POSITIF_SOUS_REPERE"
    assert abs(baseline["eligible_net_pnl_usd"] - 3.1) < 1e-9
    _assert_binding_blocks_eligibility(_finalize(evidence))
