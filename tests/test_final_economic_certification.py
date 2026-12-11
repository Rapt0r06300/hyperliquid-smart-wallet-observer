from __future__ import annotations

import hashlib
import json
from pathlib import Path

from hl_observer.backtesting.cross_venue_certified import (
    FOUR_FILL_CONTRACT_VERSION,
    SOURCE_MODE,
)
from hl_observer.economics.assumptions import EconomicRunMode
from hl_observer.economics.families import (
    build_copy_vault_contract,
    build_cross_venue_contract,
    build_lead_lag_contract,
)
from hl_observer.ops.final_economic_certification import (
    certify_campaign,
    certify_workspace,
)
from hl_observer.simulation.economic_objective import evaluate_objective
from hl_observer.simulation.vnext_promotion_protocol import (
    build_freeze_manifest,
    build_window_coverage_receipt,
)
from hl_observer.simulation.economic_objective import STARTING_CAPITAL_USD

FAMILIES = ("copy_vault",)


_EVALUATION_TIME_MS = 1_900_000_000_000
_FROZEN_AT_MS = 1_799_999_999_999
_DATASET_SHA256 = "d" * 64
_CAMPAIGN_ID = "fixture-copy-vault-campaign"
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
        "validation": (1_800_000_000_000, 1_800_000_000_100),
        "oos": (1_800_000_000_100, 1_800_000_000_200),
        "forward": (1_800_000_000_200, 1_800_000_000_300),
        "placebo": (1_800_000_000_300, 1_800_000_000_400),
    }
    return {
        name: {
            **build_window_coverage_receipt(
                {"start_ms": start_ms, "end_ms": end_ms},
                observed_start_ms=start_ms,
                observed_through_ms=end_ms + 100,
                execution_buffer_ms=100,
                dataset_sha256=_DATASET_SHA256,
            )
        }
        for name, (start_ms, end_ms) in bounds.items()
    }


def _certified_campaign(family: str) -> dict:
    if family == "copy_vault":
        economic_contract = build_copy_vault_contract(
            mode=EconomicRunMode.CERTIFIABLE,
            notional_usd=150.0,
            copy_delay_ms=60_000.0,
            max_reference_lag_ms=30_000.0,
            max_target_lag_ms=30_000.0,
        ).receipt()
    elif family == "lead_lag":
        economic_contract = build_lead_lag_contract(
            mode=EconomicRunMode.CERTIFIABLE
        ).receipt()
    else:
        economic_contract = build_cross_venue_contract(
            mode=EconomicRunMode.CERTIFIABLE
        ).receipt()
    oos_id = f"{family}-native-oos"
    forward_id = f"{family}-native-forward"
    row = {
        "family": family,
        "starting_capital_usd": STARTING_CAPITAL_USD,
        "paper_read_only": True,
        "real_execution": False,
        "economic_contract": economic_contract,
        "assumption_snapshot_hash": economic_contract["assumption_snapshot_hash"],
        "parameters_frozen": True,
        "parameter_freeze": {
            "campaign_id": _CAMPAIGN_ID,
            "frozen_at_ms": _FROZEN_AT_MS,
            "selected_before_final_evaluation": True,
            "parameters_sha256": _PARAMS_SHA256,
            "path": f"runtime/reports/economic_campaigns/freezes/{family}/freeze.json",
        },
        "dataset_provenance": {"dataset_fingerprint": _DATASET_SHA256},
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
        "forward": _segment(
            net=2.6, trade_id=forward_id, post_freeze=True, no_lookahead=True
        ),
        "placebos": {"beaten": True},
    }
    if family == "copy_vault":
        row["vault_generalization"] = {"sample_count": 20, "net_bps": 1.0}
        row["copy_checkpoint_integrity"] = {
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
        }
    if family == "cross_venue_dislocation_v2":
        row["all_positions_two_leg_closed"] = True
        row["period"] = {
            "collection_meta": {
                "source_mode": SOURCE_MODE,
                "certified_snapshots": 2,
                "mapping_verified": True,
                "skew_verified": True,
                "four_fill_contract_version": FOUR_FILL_CONTRACT_VERSION,
            }
        }
    freeze_manifest = build_freeze_manifest(
        family=family,
        freeze_candidate=_PARAMS,
        dataset_fingerprint=_DATASET_SHA256,
        config={"fixture": True, "family": family},
        frozen_at_ms=_FROZEN_AT_MS,
        campaign_id=_CAMPAIGN_ID,
        candidate_sha256=_PARAMS_SHA256,
        config_sha256=row["assumption_snapshot_hash"],
    )
    row["vnext_promotion"] = {
        "certification_status": "CERTIFICATION_READY",
        "freeze_hash": freeze_manifest["freeze_hash"],
        "freeze_manifest": freeze_manifest,
        "observed_dataset_sha256": freeze_manifest["dataset_sha256"],
        "observed_config_sha256": freeze_manifest["config_sha256"],
        "consumed_freeze_hash": freeze_manifest["freeze_hash"],
        "post_freeze_oos_consumed": True,
        "paper_read_only": True,
        "real_execution": False,
        "frozen_at_ms": freeze_manifest["frozen_at_ms"],
        "evaluated_at_ms": _EVALUATION_TIME_MS,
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
    row.update(evaluate_objective(row))
    assert row["objective_status"] == "ATTEINT"
    return row


def _raw_proof(row: dict, *, source_lineage_override: str | None = None) -> dict:
    windows = row["vnext_promotion"]["temporal_windows"]
    trades = []
    for segment in ("oos", "forward"):
        window = windows[segment]
        entry_ms = window["start_ms"] + 10
        exit_ms = entry_ms + 20
        trade_id = f"{row['family']}-native-{segment}"
        net = row[segment]["net_pnl_usd"]
        trade = {
            "trade_id": trade_id,
            "source_lineage_id": (
                source_lineage_override
                if source_lineage_override is not None
                else f"{row['family']}|{segment}|{trade_id}"
            ),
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
        }
        trades.append(trade)
    datasets = row["dataset_provenance"]
    freeze = row["parameter_freeze"]
    return {
        "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
        "family": row["family"],
        "campaign_id": freeze["campaign_id"],
        "parameters_sha256": freeze["parameters_sha256"],
        "dataset_fingerprint": datasets.get("dataset_fingerprint"),
        "dataset_provenance": dict(datasets),
        "assumption_snapshot_hash": row["assumption_snapshot_hash"],
        "params": _PARAMS,
        "trades": trades,
    }


def _write_certified_workspace(root: Path) -> None:
    campaign_dir = root / "runtime" / "reports" / "economic_campaigns"
    campaign_dir.mkdir(parents=True, exist_ok=True)
    family = "copy_vault"
    campaign = _certified_campaign(family)
    (campaign_dir / f"{family}.json").write_text(
        json.dumps(campaign), encoding="utf-8"
    )
    raw_dir = campaign_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / f"{family}.json").write_text(
        json.dumps(_raw_proof(campaign)), encoding="utf-8"
    )



def _certify_fixture(row: dict, raw_proof: dict | None = None) -> dict:
    return certify_campaign(
        "copy_vault",
        row,
        raw_proof=raw_proof if raw_proof is not None else _raw_proof(row),
        evaluation_time_ms=_EVALUATION_TIME_MS,
    )


def test_d445_refuse_redistribution_oos_forward_a_total_egal() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    raw["trades"][0]["walk_forward_segment"] = "forward"

    result = _certify_fixture(row, raw)

    assert result["certified"] is False
    assert "OOS_RAW_SAMPLE_COUNT_MISMATCH" in result["reasons"]
    assert "FORWARD_RAW_SAMPLE_COUNT_MISMATCH" in result["reasons"]


def test_d445_refuse_segment_brut_inconnu() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    raw["trades"][1]["walk_forward_segment"] = "unclassified"

    result = _certify_fixture(row, raw)

    assert result["certified"] is False
    assert "RAW_TRADE_SEGMENT_UNKNOWN" in result["reasons"]


def test_d446_refuse_decision_antérieure_au_gel() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    raw["trades"][0]["signal_ts_ms"] = _FROZEN_AT_MS
    raw["trades"][0]["source_decision_ts_ms"] = _FROZEN_AT_MS

    result = _certify_fixture(row, raw)

    assert result["certified"] is False
    assert "OOS_TRADE_OUTSIDE_FROZEN_WINDOW" in result["reasons"]


def test_d446_refuse_sortie_apres_tampon_et_accepte_borne_inclusive() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    window = row["vnext_promotion"]["temporal_windows"]["oos"]
    raw["trades"][0]["exit_ts_ms"] = window["end_ms"] + window["execution_buffer_ms"] + 1

    rejected = _certify_fixture(row, raw)
    assert rejected["certified"] is False
    assert "OOS_TRADE_OUTSIDE_FROZEN_WINDOW" in rejected["reasons"]

    raw = _raw_proof(row)
    raw["trades"][0]["exit_ts_ms"] = window["end_ms"] + window["execution_buffer_ms"]
    accepted = _certify_fixture(row, raw)
    assert accepted["certified"] is True



def test_d446_refuse_forward_reconstruit_sans_reception_live() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    raw["trades"][1]["signal_source"] = "REST_BACKFILL"
    raw["trades"][1]["signal_time_basis"] = "EXCHANGE_EVENT_TIME_REPLAY_ONLY"
    raw["trades"][1]["causal_forward_eligible"] = False

    result = _certify_fixture(row, raw)

    assert result["certified"] is False
    assert "FORWARD_DECISION_NOT_OBSERVED_LIVE" in result["reasons"]



def test_d447_recalcule_le_net_brut_et_refuse_un_pnl_agrégé_falsifié() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    for trade in raw["trades"]:
        trade["gross_pnl_usd"] = -49.6
        trade["net_pnl_usd"] = -50.0
        trade["net_after_carry_usd"] = -50.0
        trade["net_after_carry_usd_exact_decimal"] = "-50"

    result = _certify_fixture(row, raw)

    assert result["certified"] is False
    assert "OOS_RAW_NET_PNL_USD_MISMATCH" in result["reasons"]
    assert "FORWARD_RAW_NET_PNL_USD_MISMATCH" in result["reasons"]


def test_d447_refuse_funding_non_mesure_ou_non_integre_au_net() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    raw["trades"][0].pop("carry_pnl_usd_exact_decimal")

    missing = _certify_fixture(row, raw)
    assert missing["certified"] is False
    assert "OOS_FUNDING_UNMEASURED" in missing["reasons"]

    raw = _raw_proof(row)
    trade = raw["trades"][0]
    trade.update({
        "carry_status": "MEASURED",
        "carry_pnl_usd": -3.0,
        "carry_pnl_usd_exact_decimal": "-3",
        "settlement_crossing_count": 1,
        "carry_provenance": "observed-settlement-fixture",
        "net_after_carry_usd": -0.4,
        "net_after_carry_usd_exact_decimal": "-0.4",
    })
    row["oos"].update({
        "funding_pnl_usd": -3.0,
        "funding_pnl_usd_exact_decimal": "-3",
        "net_after_carry_usd": -0.4,
        "net_after_carry_usd_exact_decimal": "-0.4",
    })
    rejected = _certify_fixture(row, raw)
    assert rejected["certified"] is False
    assert "OOS_FUNDING_NOT_IN_OBJECTIVE_NET" in rejected["reasons"]
    assert "RAW_PROOF_NET_AFTER_FUNDING_MISMATCH" in rejected["reasons"]


def test_d447_refuse_quantite_et_notional_incoherents() -> None:
    row = _certified_campaign("copy_vault")
    raw = _raw_proof(row)
    raw["trades"][0]["quantity"] = 0.20

    result = _certify_fixture(row, raw)

    assert result["certified"] is False
    assert "OOS_TRADE_NOTIONAL_RECONCILIATION_FAILED" in result["reasons"]


def test_d448_refuse_un_recu_vnext_valide_pour_une_autre_campagne() -> None:
    row = _certified_campaign("copy_vault")
    candidate = row["vnext_promotion"]
    other_dataset = "9" * 64
    other_manifest = build_freeze_manifest(
        family="copy_vault",
        freeze_candidate={"different_campaign": True},
        dataset_fingerprint=other_dataset,
        config={"different_config": True},
        frozen_at_ms=_FROZEN_AT_MS,
        campaign_id="another-campaign",
        candidate_sha256="f" * 64,
        config_sha256="8" * 64,
    )
    candidate.update({
        "freeze_manifest": other_manifest,
        "freeze_hash": other_manifest["freeze_hash"],
        "consumed_freeze_hash": other_manifest["freeze_hash"],
        "observed_dataset_sha256": other_dataset,
        "observed_config_sha256": other_manifest["config_sha256"],
    })
    for name, old_window in list(candidate["temporal_windows"].items()):
        start_ms, end_ms = old_window["start_ms"], old_window["end_ms"]
        candidate["temporal_windows"][name] = build_window_coverage_receipt(
            {"start_ms": start_ms, "end_ms": end_ms},
            observed_start_ms=start_ms,
            observed_through_ms=end_ms + 100,
            execution_buffer_ms=100,
            dataset_sha256=other_dataset,
        )

    result = _certify_fixture(row)

    assert result["certified"] is False
    assert "VNEXT_CAMPAIGN_BINDING_MISMATCH:campaign_id" in result["reasons"]
    assert "VNEXT_CAMPAIGN_BINDING_MISMATCH:candidate_sha256" in result["reasons"]
    assert "VNEXT_CAMPAIGN_BINDING_MISMATCH:dataset_sha256" in result["reasons"]
    assert "VNEXT_CAMPAIGN_BINDING_MISMATCH:config_sha256" in result["reasons"]


def test_d449_refuse_oos_en_cours_tampon_incomplet_et_placebo_futur() -> None:
    row = _certified_campaign("copy_vault")
    candidate = row["vnext_promotion"]
    oos = candidate["temporal_windows"]["oos"]
    candidate["temporal_windows"]["oos"] = build_window_coverage_receipt(
        oos,
        observed_start_ms=oos["start_ms"],
        observed_through_ms=oos["end_ms"] + oos["execution_buffer_ms"] - 1,
        execution_buffer_ms=oos["execution_buffer_ms"],
        dataset_sha256=_DATASET_SHA256,
    )
    in_progress = _certify_fixture(row)
    assert in_progress["certified"] is False
    assert "VNEXT_PROMOTION_NOT_CERTIFIED" in in_progress["reasons"]

    row = _certified_campaign("copy_vault")
    candidate = row["vnext_promotion"]
    placebo = candidate["temporal_windows"]["placebo"]
    future_end = _EVALUATION_TIME_MS + 100
    candidate["temporal_windows"]["placebo"] = build_window_coverage_receipt(
        {"start_ms": placebo["start_ms"], "end_ms": future_end},
        observed_start_ms=placebo["start_ms"],
        observed_through_ms=future_end + 100,
        execution_buffer_ms=100,
        dataset_sha256=_DATASET_SHA256,
    )
    future = _certify_fixture(row)
    assert future["certified"] is False
    assert "VNEXT_PROMOTION_NOT_CERTIFIED" in future["reasons"]



def test_certification_refuse_provenance_incomplete() -> None:
    row = _certified_campaign("copy_vault")
    row["dataset_provenance"] = {}
    result = certify_campaign(
        "copy_vault", row, raw_proof=_raw_proof(row),
        evaluation_time_ms=_EVALUATION_TIME_MS,
    )
    assert result["certified"] is False
    assert result["proof_provenance"]["complete"] is False
    assert "PROOF_PROVENANCE_INCOMPLETE" in result["reasons"]


def test_certification_refuse_un_statut_atteint_falsifie() -> None:
    row = _certified_campaign("copy_vault")
    row["forward"]["post_freeze"] = False
    row["objective_status"] = "ATTEINT"
    result = certify_campaign(
        "copy_vault", row, raw_proof=_raw_proof(row),
        evaluation_time_ms=_EVALUATION_TIME_MS,
    )
    assert result["certified"] is False
    assert result["status"] == "NO_GO"
    assert "OBJECTIVE_STATUS_DRIFT" in result["reasons"]
    assert "FORWARD_NOT_PROVEN_POST_FREEZE" in result["reasons"]


def test_certification_refuse_eligible_net_falsifie() -> None:
    row = _certified_campaign("copy_vault")
    row["eligible_net_pnl_usd"] = 999.0
    result = certify_campaign(
        "copy_vault", row, raw_proof=_raw_proof(row),
        evaluation_time_ms=_EVALUATION_TIME_MS,
    )
    assert result["certified"] is False
    assert "ELIGIBLE_NET_DRIFT" in result["reasons"]


def test_certification_refuse_famille_incoherente() -> None:
    row = _certified_campaign("copy_vault")
    row["family"] = "lead_lag"
    result = certify_campaign(
        "copy_vault", row, raw_proof=_raw_proof(row),
        evaluation_time_ms=_EVALUATION_TIME_MS,
    )
    assert result["certified"] is False
    assert any(reason.startswith("FAMILY_MISMATCH:") for reason in result["reasons"])


def test_certification_refuse_couts_incomplets() -> None:
    row = _certified_campaign("copy_vault")
    row["latency_cost_usd"] = None
    row.update(evaluate_objective(row))
    result = certify_campaign(
        "copy_vault", row, raw_proof=_raw_proof(row),
        evaluation_time_ms=_EVALUATION_TIME_MS,
    )
    assert result["certified"] is False
    assert result["costs_complete"] is False
    assert "COSTS_INCOMPLETE" in result["reasons"]
    assert "UNMEASURED:latency_cost_usd" in result["reasons"]


def test_certification_absente_reste_fail_closed() -> None:
    result = certify_campaign("copy_vault", None)
    assert result["certified"] is False
    assert result["eligible_net_pnl_usd"] is None
    assert result["reasons"] == ["CAMPAIGN_MISSING_OR_UNREADABLE"]


def test_workspace_certifie_uniquement_copy_vault(tmp_path: Path) -> None:
    _write_certified_workspace(tmp_path)
    campaign_dir = tmp_path / "runtime" / "reports" / "economic_campaigns"

    certified = certify_workspace(tmp_path, evaluation_time_ms=_EVALUATION_TIME_MS)
    assert certified["all_families_certified"] is True
    assert certified["status"] == "ALL_FAMILIES_CERTIFIED"
    assert certified["cross_family_pnl_compensation_allowed"] is False
    assert certified["cross_family_trade_reuse_allowed"] is False
    assert certified["cross_family_trade_reuse_audit"]["no_reuse"] is True
    assert certified["paper_only"] is True
    assert certified["real_execution"] is False
    assert set(certified["families"]) == {"copy_vault"}

    weak = _certified_campaign("copy_vault")
    weak["forward"]["net_pnl_usd"] = -10.0
    weak.update(evaluate_objective(weak))
    (campaign_dir / "copy_vault.json").write_text(json.dumps(weak), encoding="utf-8")

    refused = certify_workspace(tmp_path, evaluation_time_ms=_EVALUATION_TIME_MS)
    assert refused["all_families_certified"] is False
    assert refused["status"] == "NO_GO"
    assert refused["families"]["copy_vault"]["certified"] is False


def test_workspace_ignore_les_rapports_pauses_stockes(tmp_path: Path) -> None:
    campaign_dir = tmp_path / "runtime" / "reports" / "economic_campaigns"
    campaign_dir.mkdir(parents=True)
    campaign = _certified_campaign("copy_vault")
    (campaign_dir / "copy_vault.json").write_text(json.dumps(campaign), encoding="utf-8")
    raw_dir = campaign_dir / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "copy_vault.json").write_text(json.dumps(_raw_proof(campaign)), encoding="utf-8")
    (campaign_dir / "lead_lag.json").write_text("{json-invalide", encoding="utf-8")

    result = certify_workspace(tmp_path, evaluation_time_ms=_EVALUATION_TIME_MS)
    assert set(result["families"]) == {"copy_vault"}
    assert result["all_families_certified"] is True


def test_direct_paused_family_certification_fails_closed() -> None:
    result = certify_campaign("lead_lag", {"family": "lead_lag"})
    assert result["certified"] is False
    assert result["reasons"] == ["DISABLED_BY_SCOPE"]


def test_paused_family_trade_collisions_do_not_enter_active_proof(tmp_path: Path) -> None:
    _write_certified_workspace(tmp_path)
    shared = (1_800_001_000_000, 1_800_001_000_100)
    raw_dir = tmp_path / "runtime" / "reports" / "economic_campaigns" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    shared_trade = {
        "trade_id": "paused-only",
        "source_lineage_id": "paused-only-lineage",
        "coin": "ETH",
        "direction": 1,
        "entry_ts_ms": shared[0],
        "exit_ts_ms": shared[1],
        "walk_forward_segment": "oos",
    }
    for family in ("lead_lag", "cross_venue_dislocation_v2"):
        (raw_dir / f"{family}.json").write_text(
            json.dumps({"trades": [shared_trade]}), encoding="utf-8"
        )
    result = certify_workspace(tmp_path, evaluation_time_ms=_EVALUATION_TIME_MS)
    assert set(result["families"]) == {"copy_vault"}
    assert result["cross_family_trade_reuse_audit"]["pairwise"] == {}


def test_workspace_refuse_reutilisation_oos_forward_dans_une_meme_famille(tmp_path: Path) -> None:
    _write_certified_workspace(tmp_path)
    raw_path = tmp_path / "runtime" / "reports" / "economic_campaigns" / "raw" / "copy_vault.json"
    campaign = _certified_campaign("copy_vault")
    duplicate_lineage = "same-native-source-event"
    raw_path.write_text(json.dumps(_raw_proof(campaign, source_lineage_override=duplicate_lineage)), encoding="utf-8")
    result = certify_workspace(tmp_path, evaluation_time_ms=_EVALUATION_TIME_MS)
    assert result["all_families_certified"] is False
    assert "GLOBAL_TRADE_IDENTITY_PROOF_INCOMPLETE" in result["families"]["copy_vault"]["reasons"]
    assert "GLOBAL_SOURCE_LINEAGE_DUPLICATE" in result["families"]["copy_vault"]["reasons"]
    assert result["cross_family_trade_reuse_audit"]["intra_family_duplicate_global_events"]["copy_vault"] == 0
    assert result["cross_family_trade_reuse_audit"]["intra_family_duplicate_source_lineages"]["copy_vault"] == 1
