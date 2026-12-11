from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from hl_observer.economics.assumptions import EconomicRunMode
from hl_observer.economics.families import build_copy_vault_contract
from hl_observer.ops import autonomous_research_job as canonical_job
from hl_observer.ops.family_economic_job import FAMILY_ECONOMIC_SUITES, validate_family_request
from hl_observer.simulation.economic_objective import evaluate_objective
from hl_observer.simulation.vnext_promotion_protocol import (
    build_freeze_manifest,
    build_window_coverage_receipt,
)
from hl_observer.simulation.economic_objective import STARTING_CAPITAL_USD


def _request(suite: str = "copy-vault-full") -> dict[str, object]:
    return {
        "schema": canonical_job.SCHEMA,
        "job_id": "family-economic-test",
        "suite": suite,
        "mode": "economic",
        "project_ref": "main",
        "project_sha": "a" * 40,
        "release_id": canonical_job.CANONICAL_RELEASE_ID,
        "dataset_repository": canonical_job.CANONICAL_DATASET_REPOSITORY,
        "paper_only": True,
        "real_execution": False,
        "start_live_collection": False,
        "download": True,
        "max_download_gib": 20.0,
        "stage_timeout_seconds": 3600,
        "cross_budget_s": 20.0,
        "lead_history_sources": 8,
    }


@pytest.mark.parametrize("suite", sorted(FAMILY_ECONOMIC_SUITES))
def test_family_validator_est_pur_et_conserve_la_suite(suite: str) -> None:
    before = set(canonical_job.ECONOMIC_SUITES)
    first = validate_family_request(_request(suite))
    second = validate_family_request(_request(suite))
    assert first == second
    assert first["suite"] == suite
    assert first["mode"] == "economic"
    assert set(canonical_job.ECONOMIC_SUITES) == before


@pytest.mark.parametrize("suite", ["lead-lag-full", "cross-venue-full"])
def test_family_validator_refuse_les_familles_desactivees(suite: str) -> None:
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        validate_family_request(_request(suite))


def test_family_validator_refuse_les_suites_non_actives_sans_mutation_globale() -> None:
    before = set(canonical_job.ECONOMIC_SUITES)
    with pytest.raises(ValueError, match="active-family"):
        validate_family_request(_request("sqlite-all-safe"))
    assert set(canonical_job.ECONOMIC_SUITES) == before


def test_family_validator_conserve_tous_les_gardes_canonique() -> None:
    bad = _request()
    bad["real_execution"] = True
    with pytest.raises(ValueError, match="real_execution=false"):
        validate_family_request(bad)


_FROZEN_AT_MS = 1_786_552_000_000
_EVALUATED_AT_MS = _FROZEN_AT_MS + 1_000
_DATASET_SHA256 = "b" * 64
_CAMPAIGN_ID = "copy-vault-fixture-v1"
_PARAMS = {"horizon_ms": 1_000, "threshold_bps": 2.0}
_PARAMS_SHA256 = hashlib.sha256(
    json.dumps(_PARAMS, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
).hexdigest()


def _trade_hash(trade_id: str) -> str:
    return hashlib.sha256(trade_id.encode("utf-8")).hexdigest()


def _segment(
    *,
    net: float,
    trade_id: str,
    post_freeze: bool = False,
    no_lookahead: bool = False,
) -> dict:
    return {
        "sample_count": 1,
        "gross_pnl_usd": net + 0.4,
        "fees_usd": 0.1,
        "spread_cost_usd": 0.1,
        "slippage_cost_usd": 0.1,
        "latency_cost_usd": 0.1,
        "funding_pnl_usd": 0.0,
        "funding_pnl_usd_exact_decimal": "0",
        "net_after_carry_usd": net,
        "net_after_carry_usd_exact_decimal": str(net),
        "funding_reconciliation_ok": True,
        "net_pnl_usd": net,
        "liquidatable_net": True,
        "duplicate_trade_ids": 0,
        "trade_ids_count": 1,
        "trade_ids_sha256": _trade_hash(trade_id),
        "post_freeze": post_freeze,
        "no_lookahead": no_lookahead,
        "anti_lookahead_receipt_valid": no_lookahead,
    }


def _temporal_windows() -> dict[str, dict]:
    bounds = {
        "validation": (_FROZEN_AT_MS + 1, _FROZEN_AT_MS + 101),
        "oos": (_FROZEN_AT_MS + 101, _FROZEN_AT_MS + 201),
        "forward": (_FROZEN_AT_MS + 201, _FROZEN_AT_MS + 301),
        "placebo": (_FROZEN_AT_MS + 301, _FROZEN_AT_MS + 401),
    }
    return {
        name: build_window_coverage_receipt(
            {"start_ms": start_ms, "end_ms": end_ms},
            observed_start_ms=start_ms,
            observed_through_ms=end_ms + 100,
            execution_buffer_ms=100,
            dataset_sha256=_DATASET_SHA256,
        )
        for name, (start_ms, end_ms) in bounds.items()
    }


def _vnext_fixture() -> dict:
    manifest = build_freeze_manifest(
        family="copy_vault",
        freeze_candidate=_PARAMS,
        dataset_fingerprint=_DATASET_SHA256,
        config={"fixture": True},
        frozen_at_ms=_FROZEN_AT_MS,
        campaign_id=_CAMPAIGN_ID,
        candidate_sha256=_PARAMS_SHA256,
        config_sha256=_COPY_ASSUMPTION_HASH,
    )
    return {
        "certification_status": "CERTIFICATION_READY",
        "freeze_hash": manifest["freeze_hash"],
        "freeze_manifest": manifest,
        "observed_dataset_sha256": manifest["dataset_sha256"],
        "observed_config_sha256": manifest["config_sha256"],
        "consumed_freeze_hash": manifest["freeze_hash"],
        "post_freeze_oos_consumed": True,
        "paper_read_only": True,
        "real_execution": False,
        "frozen_at_ms": _FROZEN_AT_MS,
        "evaluated_at_ms": _EVALUATED_AT_MS,
        "temporal_windows": _temporal_windows(),
        "costs_complete": True,
        "liquidability_complete": True,
        "provenance_complete": True,
        "positions_flat": True,
        "economic_reconciliation_ok": True,
        "validation_without_recalibration": True,
        "temporal_disjointness_ok": True,
        "forward_post_freeze_complete": True,
        "placebo_complete": True,
    }


_COPY_ASSUMPTION_HASH = build_copy_vault_contract(
    mode=EconomicRunMode.CERTIFIABLE,
    notional_usd=150.0,
    copy_delay_ms=60_000.0,
    max_reference_lag_ms=30_000.0,
    max_target_lag_ms=30_000.0,
).receipt()["assumption_snapshot_hash"]


def _valid_copy_campaign() -> dict:
    economic_contract = build_copy_vault_contract(
        mode=EconomicRunMode.CERTIFIABLE,
        notional_usd=150.0,
        copy_delay_ms=60_000.0,
        max_reference_lag_ms=30_000.0,
        max_target_lag_ms=30_000.0,
    ).receipt()
    assert economic_contract["certification"]["ready"] is True
    assert economic_contract["assumption_snapshot_hash"] == _COPY_ASSUMPTION_HASH
    oos_id = "copy-vault-native-oos"
    forward_id = "copy-vault-native-forward"
    campaign = {
        "family": "copy_vault",
        "starting_capital_usd": STARTING_CAPITAL_USD,
        "paper_read_only": True,
        "real_execution": False,
        "economic_contract": economic_contract,
        "assumption_snapshot_hash": economic_contract["assumption_snapshot_hash"],
        "parameters_frozen": True,
        "opened_positions": 2,
        "closed_positions": 2,
        "gross_pnl_usd": 6.0,
        "fees_usd": 0.2,
        "spread_cost_usd": 0.2,
        "slippage_cost_usd": 0.2,
        "latency_cost_usd": 0.2,
        "net_pnl_usd": 5.2,
        "liquidatable_net": True,
        "duplicate_trade_ids": 0,
        "trade_ids_count": 2,
        "trade_ids_sha256": "a" * 64,
        "oos": _segment(net=2.6, trade_id=oos_id, no_lookahead=True),
        "forward": _segment(net=2.6, trade_id=forward_id, post_freeze=True, no_lookahead=True),
        "placebos": {"beaten": True},
        "vault_generalization": {"sample_count": 20, "net_bps": 1.0},
        "copy_checkpoint_integrity": {
            "schema_version": "hypersmart.copy_vault_checkpoint_integrity.v1",
            "receipt_valid": True,
            "writer_role": "BOUND_WRITER",
            "writer_run_id": "writer-fixture",
            "clean_epoch_ms": 1,
            "duplicate_checkpoint_ids": 0,
            "quarantined_checkpoint_metaorders": 0,
            "proof_trade_count": 2,
            "expected_proof_trade_count": 2,
            "all_proof_trades_exact_checkpoint_bound": True,
            "all_proof_trades_same_writer_run": True,
            "all_proof_trades_post_clean_epoch": True,
        },
        "dataset_provenance": {"dataset_fingerprint": _DATASET_SHA256},
        "parameter_freeze": {
            "parameters_sha256": _PARAMS_SHA256,
            "campaign_id": _CAMPAIGN_ID,
            "frozen_at_ms": _FROZEN_AT_MS,
            "selected_before_final_evaluation": True,
            "path": "runtime/reports/economic_campaigns/freezes/copy-vault-fixture-v1.json",
        },
    }
    campaign["vnext_promotion"] = _vnext_fixture()
    campaign.update(evaluate_objective(campaign))
    assert campaign["objective_status"] == "ATTEINT"
    assert campaign["eligible_net_pnl_usd"] == pytest.approx(5.2)
    return campaign


def _raw_copy_proof(campaign: dict) -> dict:
    trades = []
    windows = campaign["vnext_promotion"]["temporal_windows"]
    for segment in ("oos", "forward"):
        window = windows[segment]
        entry_ms = window["start_ms"] + 10
        exit_ms = entry_ms + 20
        trade_id = f"copy-vault-native-{segment}"
        net = campaign[segment]["net_pnl_usd"]
        trades.append({
            "trade_id": trade_id,
            "source_lineage_id": f"copy-vault|{segment}|{trade_id}",
            "coin": "ETH",
            "direction": 1,
            "walk_forward_segment": segment,
            "signal_ts_ms": entry_ms - 1,
            "source_decision_ts_ms": entry_ms - 1,
            "signal_time_basis": "LOCAL_RECEIPT" if segment == "forward" else "EXCHANGE_EVENT_TIME_REPLAY_ONLY",
            "signal_source": "LIVE_WS" if segment == "forward" else "REST_BACKFILL",
            "causal_forward_eligible": segment == "forward",
            "entry_ts_ms": entry_ms,
            "exit_ts_ms": exit_ms,
            "quantity": 0.15,
            "notional_usd": 15.0,
            "entry_price": 100.0,
            "exit_price": 100.1,
            "gross_pnl_usd": net + 0.4,
            "fees_usd": 0.1,
            "spread_cost_usd": 0.1,
            "slippage_cost_usd": 0.1,
            "latency_cost_usd": 0.1,
            "net_pnl_usd": net,
            "carry_status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
            "carry_pnl_usd": 0.0,
            "carry_pnl_usd_exact_decimal": "0",
            "settlement_crossing_count": 0,
            "net_after_carry_usd": net,
            "net_after_carry_usd_exact_decimal": str(net),
        })
    dataset = campaign["dataset_provenance"]
    freeze = campaign["parameter_freeze"]
    return {
        "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
        "family": "copy_vault",
        "campaign_id": freeze["campaign_id"],
        "parameters_sha256": freeze["parameters_sha256"],
        "dataset_fingerprint": dataset["dataset_fingerprint"],
        "dataset_provenance": dict(dataset),
        "assumption_snapshot_hash": campaign["assumption_snapshot_hash"],
        "params": _PARAMS,
        "trades": trades,
    }


def _workspace(tmp_path, *, mode: str = "valid", full: bool = True) -> Path:
    workspace = Path(tmp_path) / "workspace"
    campaign_dir = workspace / "runtime" / "reports" / "economic_campaigns"
    coverage_dir = workspace / "runtime" / "reports" / "datasets"
    raw_dir = campaign_dir / "raw"
    campaign_dir.mkdir(parents=True)
    coverage_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)

    campaign = _valid_copy_campaign()
    if mode == "non_attained":
        campaign["forward"]["net_pnl_usd"] = -10.0
        campaign.update(evaluate_objective(campaign))
        assert campaign["objective_status"] == "NON_ATTEINT"
    elif mode == "fake_atteint":
        campaign["forward"]["post_freeze"] = False
        campaign["objective_status"] = "ATTEINT"
    elif mode == "fake_eligible":
        campaign["eligible_net_pnl_usd"] = 999.0
    elif mode != "valid":
        raise AssertionError(f"unknown fixture mode: {mode}")

    (campaign_dir / "copy_vault.json").write_text(json.dumps(campaign), encoding="utf-8")
    (raw_dir / "copy_vault.json").write_text(
        json.dumps(_raw_copy_proof(campaign)), encoding="utf-8"
    )
    coverage = {
        "families": {
            "copy_vault": {
                "status": "FULL" if full else "PARTIAL",
                "discovered_files": 2,
            }
        }
    }
    (coverage_dir / "SOURCE_CONSUMPTION_COVERAGE.json").write_text(
        json.dumps(coverage), encoding="utf-8"
    )
    return workspace


def test_economic_memory_est_branchee_sur_une_preuve_recertifiee_full(tmp_path) -> None:
    from hl_observer.datasets.economic_memory import load_memory
    from hl_observer.ops.family_economic_job import record_family_economic_memory

    lab = tmp_path / "lab"
    workspace = _workspace(tmp_path)
    record = record_family_economic_memory(
        lab_root=lab, workspace=workspace, suite="copy-vault-full", project_sha="a" * 40
    )
    assert record is not None and record["family"] == "copy_vault"
    assert record["net_pnl_usd"] == pytest.approx(5.2)
    memory = load_memory(lab)
    assert memory["proof_count"] == 1


def test_preuve_reellement_sous_cible_ne_rentre_pas_dans_la_memoire_certifiee(tmp_path) -> None:
    from hl_observer.datasets.economic_memory import load_memory
    from hl_observer.ops.family_economic_job import record_family_economic_memory

    lab = tmp_path / "lab"
    workspace = _workspace(tmp_path, mode="non_attained")
    assert record_family_economic_memory(
        lab_root=lab, workspace=workspace, suite="copy-vault-full", project_sha="a" * 40
    ) is None
    assert load_memory(lab)["proofs"] == {}


def test_faux_atteint_est_refuse_par_recalcul_canonique(tmp_path) -> None:
    from hl_observer.ops.family_economic_job import record_family_economic_memory

    workspace = _workspace(tmp_path, mode="fake_atteint")
    with pytest.raises(RuntimeError, match="failed canonical recertification"):
        record_family_economic_memory(
            lab_root=tmp_path / "lab", workspace=workspace,
            suite="copy-vault-full", project_sha="a" * 40,
        )


def test_faux_net_eligible_est_refuse_par_recalcul_canonique(tmp_path) -> None:
    from hl_observer.ops.family_economic_job import record_family_economic_memory

    workspace = _workspace(tmp_path, mode="fake_eligible")
    with pytest.raises(RuntimeError, match="failed canonical recertification"):
        record_family_economic_memory(
            lab_root=tmp_path / "lab", workspace=workspace,
            suite="copy-vault-full", project_sha="a" * 40,
        )


def test_claim_atteint_sans_couverture_full_est_refuse(tmp_path) -> None:
    from hl_observer.ops.family_economic_job import record_family_economic_memory

    workspace = _workspace(tmp_path, full=False)
    with pytest.raises(RuntimeError, match="not FULL"):
        record_family_economic_memory(
            lab_root=tmp_path / "lab", workspace=workspace,
            suite="copy-vault-full", project_sha="a" * 40,
        )
