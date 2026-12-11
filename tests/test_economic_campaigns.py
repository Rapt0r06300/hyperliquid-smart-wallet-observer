from __future__ import annotations

import json
from pathlib import Path

import pytest

from hl_observer.backtesting.copy_vault_executable import PROTOCOL_NAME, protocol_signature
from hl_observer.economics.assumptions import EconomicRunMode
from hl_observer.economics.families import (
    build_copy_vault_contract,
    build_lead_lag_contract,
)
from hl_observer.simulation.economic_campaign_provenance import (
    _sha256,
    audit_frozen_dataset_provenance,
)
from hl_observer.simulation.economic_campaigns import (
    build_copy_campaign,
    build_cross_campaign,
    build_lead_lag_campaign,
    dataset_provenance,
    find_oldest_parameter_freeze,
    freeze_or_reuse_parameters,
    freeze_parameters,
    freeze_train_selected_parameters,
    merge_sources_with_frozen_provenance,
    render_campaign_report,
)


def test_dataset_provenance_names_partial_hash_honestly(tmp_path: Path) -> None:
    data = tmp_path / "events.jsonl"
    data.write_text('{"ts":1}\n', encoding="utf-8")

    result = dataset_provenance(tmp_path, ("events.jsonl", "missing.jsonl"))

    assert len(result["dataset_fingerprint"]) == 64
    assert result["files"][0]["fingerprint_method"] == "FULL_SHA256"
    # 10/12/2026 : la provenance dit aussi si le fichier manquant était REQUIS (contrat durci par Codex).
    assert result["files"][1] == {"path": "missing.jsonl", "exists": False, "required": True}


def test_protocole_copy_vault_v9_ne_reutilise_pas_un_gel_v8(tmp_path: Path) -> None:
    freeze_parameters(
        tmp_path,
        "copy_vault",
        {
            "calibration_protocol": "copy_vault_executable_walk_forward_v8_explicit_l2_gap_identity",
            "paper_read_only": True,
            "real_execution": False,
        },
        {"dataset_fingerprint": "historical"},
        campaign_id="old-v8-freeze",
        frozen_at_ms=1_000,
    )

    reusable = find_oldest_parameter_freeze(
        tmp_path,
        "copy_vault",
        required_parameters=protocol_signature(),
    )

    assert reusable is None


def test_frozen_dataset_audit_allows_only_exact_full_hash_matches(tmp_path: Path) -> None:
    data = tmp_path / "events.jsonl"
    data.write_bytes(b'{"ts":1}\n')
    frozen = {"freeze": {"dataset_provenance": dataset_provenance(tmp_path, ("events.jsonl",))}}

    exact = audit_frozen_dataset_provenance(tmp_path, frozen)
    assert exact["status"] == "EXACT_INPUT_MATCH"
    assert exact["reproduction_allowed"] is True
    assert exact["files"] == [{"path": "events.jsonl", "status": "MATCHED_FULL_SHA256"}]

    data.write_bytes(b'{"ts":2}\n')
    changed = audit_frozen_dataset_provenance(tmp_path, frozen)
    assert changed["status"] == "FROZEN_INPUTS_MISMATCH"
    assert changed["reproduction_allowed"] is False
    assert changed["files"][0]["status"] == "INPUT_FINGERPRINT_MISMATCH"


def test_frozen_dataset_audit_never_promotes_matching_edge_hash_to_exact(tmp_path: Path) -> None:
    data = tmp_path / "large-tape.jsonl"
    data.write_bytes(b"a" * 32)
    digest, method = _sha256(data, full_limit_bytes=0)
    frozen = {
        "dataset_provenance": {
            "files": [
                {
                    "path": "large-tape.jsonl",
                    "exists": True,
                    "size_bytes": data.stat().st_size,
                    "fingerprint": digest,
                    "fingerprint_method": method,
                }
            ]
        }
    }

    audit = audit_frozen_dataset_provenance(tmp_path, frozen)

    assert audit["status"] == "UNMEASURABLE_PARTIAL_FINGERPRINT"
    assert audit["reproduction_allowed"] is False
    assert audit["files"][0]["status"] == "MATCHED_PARTIAL_EDGE_SHA256"


def test_frozen_dataset_audit_rejects_paths_outside_root(tmp_path: Path) -> None:
    frozen = {
        "dataset_provenance": {
            "files": [{"path": "../outside.jsonl", "exists": False}]
        }
    }

    audit = audit_frozen_dataset_provenance(tmp_path, frozen)

    assert audit["reproduction_allowed"] is False
    assert audit["files"][0]["status"] == "PATH_OUTSIDE_ROOT"


def test_parameter_freeze_is_physical_and_immutable(tmp_path: Path) -> None:
    datasets = {"dataset_fingerprint": "d" * 64, "files": []}
    first = freeze_parameters(
        tmp_path,
        "copy_vault",
        {"threshold": 0.1},
        datasets,
        campaign_id="fixed",
        frozen_at_ms=123,
    )
    target = tmp_path / first["path"]

    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8"))["frozen_at_ms"] == 123
    assert freeze_parameters(
        tmp_path,
        "copy_vault",
        {"threshold": 0.1},
        datasets,
        campaign_id="fixed",
        frozen_at_ms=123,
    ) == first
    with pytest.raises(RuntimeError, match="immutable freeze collision"):
        freeze_parameters(
            tmp_path,
            "copy_vault",
            {"threshold": 0.2},
            datasets,
            campaign_id="fixed",
            frozen_at_ms=123,
        )


def test_parameter_freeze_rejects_unsafe_identifiers_and_non_exact_timestamps(tmp_path: Path) -> None:
    datasets = {"dataset_fingerprint": "d" * 64, "files": []}

    with pytest.raises(ValueError, match="exact non-negative integer"):
        freeze_parameters(
            tmp_path,
            "copy_vault",
            {"threshold": 0.1},
            datasets,
            frozen_at_ms=1.5,
        )

    with pytest.raises(ValueError, match="safe filename identifier"):
        freeze_parameters(
            tmp_path,
            "copy_vault",
            {"threshold": 0.1},
            datasets,
            campaign_id="../escape",
            frozen_at_ms=123,
        )

    with pytest.raises(ValueError, match="Out of range float values"):
        freeze_parameters(
            tmp_path,
            "copy_vault",
            {"threshold": float("nan")},
            datasets,
            campaign_id="nan-parameter",
            frozen_at_ms=123,
        )


def test_killed_train_candidate_never_creates_a_physical_freeze(tmp_path: Path) -> None:
    freeze = freeze_train_selected_parameters(
        tmp_path,
        "cross_venue_dislocation_v2",
        {
            "training_selection_eligible": False,
            "selection_status": "KILL_TRAIN",
        },
        {"dataset_fingerprint": "d" * 64, "files": []},
        selection_eligible=False,
    )

    assert freeze is None
    assert not (
        tmp_path
        / "runtime/reports/economic_campaigns/freezes/cross_venue_dislocation_v2"
    ).exists()


def test_selected_train_freeze_requires_matching_declared_gate(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="training_selection_eligible must be true"):
        freeze_train_selected_parameters(
            tmp_path,
            "copy_vault",
            {"training_selection_eligible": False},
            {"dataset_fingerprint": "d" * 64, "files": []},
            selection_eligible=True,
        )


def test_freeze_identique_est_reutilise_sans_deplacer_frontiere_forward(tmp_path: Path) -> None:
    datasets = {"dataset_fingerprint": "d" * 64, "files": []}
    original = freeze_parameters(
        tmp_path,
        "lead_lag",
        {"threshold": 7.0},
        datasets,
        campaign_id="physical-freeze",
        frozen_at_ms=123,
    )

    reused = freeze_or_reuse_parameters(
        tmp_path,
        "lead_lag",
        {"threshold": 7.0},
        {"dataset_fingerprint": "new-data", "files": []},
    )

    assert reused == original
    assert reused["frozen_at_ms"] == 123
    assert len(list((tmp_path / "runtime/reports/economic_campaigns/freezes/lead_lag").glob("*.json"))) == 1


def test_frozen_sources_are_preserved_when_latest_window_moves(tmp_path: Path) -> None:
    frozen = tmp_path / "runtime/data/bbo_shards/frozen.jsonl.gz"
    current = tmp_path / "runtime/data/bbo_shards/current.jsonl.gz"
    frozen.parent.mkdir(parents=True)
    frozen.write_bytes(b"frozen")
    current.write_bytes(b"current")
    freeze = {
        "dataset_provenance": {
            "files": [
                {"path": "runtime/data/bbo_shards/frozen.jsonl.gz", "exists": True},
                {"path": "../../outside.jsonl", "exists": True},
            ]
        }
    }

    merged = merge_sources_with_frozen_provenance(tmp_path, [current], freeze)

    assert merged == [current.resolve(), frozen.resolve()]


def test_copy_campaign_never_promotes_without_measured_costs_and_forward() -> None:
    report = {
        "n_entrees_alpha": 50,
        "source_prix": "candles_5m",
        "mesure": {
            "statut": "VALIDATION",
            "decision": "SCALE",
            "oos": {"net_bps": 8.0, "placebo_bps": 1.0, "edge_vs_placebo_bps": 7.0},
        },
        "simulation_paper_oos": {
            "positions_ouvertes": 10,
            "positions_fermees": 10,
            "pnl_brut_realise_usd": 5.0,
            "fees_usd": None,
            "spread_usd": None,
            "slippage_usd": None,
            "latency_usd": None,
            "pnl_net_usd": 4.5,
            "roi_cumulatif_pct": 0.45,
            "drawdown_usd": 0.5,
            "winrate_pct": 60.0,
            "profit_factor": 1.5,
            "LIQUIDATABLE_NET": False,
            "trade_ids_count": 10,
            "trade_ids_sha256": "a" * 64,
            "duplicate_events_rejected": 2,
        },
    }
    campaign = build_copy_campaign(report, freeze=None, datasets={"files": []})

    assert campaign["net_pnl_usd"] == 4.5
    assert campaign["objective_status"] == "NON_ATTEINT"
    assert campaign["forward"] is None
    assert campaign["fees_usd"] is None
    assert "FORWARD_POST_FREEZE_PROOF_MISSING" in campaign["objective_reasons"]


def test_executable_copy_campaign_maps_only_closed_liquidatable_evidence(tmp_path: Path) -> None:
    datasets = {"dataset_fingerprint": "d" * 64, "files": []}
    freeze = freeze_parameters(
        tmp_path,
        "copy_vault",
        {"calibration_protocol": PROTOCOL_NAME},
        datasets,
        campaign_id="copy-executable",
        frozen_at_ms=10,
    )
    economic_contract = build_copy_vault_contract(
        mode=EconomicRunMode.CERTIFIABLE,
        notional_usd=150.0,
        copy_delay_ms=60_000.0,
        max_reference_lag_ms=30_000.0,
        max_target_lag_ms=30_000.0,
    ).receipt()
    report = {
        "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
        "economic_contract": economic_contract,
        "params": {
            "walk_forward_bounds": {
                "train_start_ms": 1,
                "train_end_ms": 99,
                "validation_start_ms": 100,
                "validation_end_ms": 149,
                "oos_start_ms": 150,
                "oos_end_ms": 199,
            }
        },
        "proof_window": {
            "frozen_at_ms": 100,
            "proof_start_ms": 200,
            "completed_cutoff_exclusive_ms": 400,
            "oos_day_start_ms": 200,
            "oos_day_end_ms": 299,
            "forward_start_ms": 300,
            "forward_end_ms": 399,
        },
        "vault_generalization": {"sample_count": 20, "net_bps": 3.0},
        "metaorder_audit": {"metaorders": 3},
        "book_meta": {
            "clean_epoch_receipt": {
                "schema_version": "hypersmart.copy_vault_checkpoint_integrity.v1",
                "receipt_valid": True,
                "writer_role": "BOUND_WRITER",
                "writer_run_id": "copy-writer-clean",
                "clean_epoch_ms": 10,
                "duplicate_checkpoint_ids": 0,
                "quarantined_checkpoint_metaorders": 0,
            }
        },
        "trades": [
            {
                "walk_forward_segment": "oos",
                "book_binding_method": "EXACT_METAORDER_CHECKPOINTS",
                "checkpoint_writer_run_id": "copy-writer-clean",
                "checkpoint_clean_epoch_ms": 10,
                "all_checkpoints_post_clean_epoch": True,
                "exit_ts_ms": 1_725_571_200_000,
                "net_pnl_usd": 4.1,
                "liquidatable_net": True,
            },
            {
                "walk_forward_segment": "forward",
                "book_binding_method": "EXACT_METAORDER_CHECKPOINTS",
                "checkpoint_writer_run_id": "copy-writer-clean",
                "checkpoint_clean_epoch_ms": 10,
                "all_checkpoints_post_clean_epoch": True,
                "exit_ts_ms": 1_725_657_600_100,
                "net_pnl_usd": 4.3,
                "liquidatable_net": True,
            },
        ],
        "summary": {
            "positions_ouvertes": 2,
            "positions_fermees": 2,
            "gross_pnl_usd": 9.0,
            "fees_usd": 0.2,
            "spread_cost_usd": 0.3,
            "slippage_cost_usd": 0.0,
            "latency_cost_usd": 0.1,
            "net_pnl_usd": 8.4,
            "roi_pct": 0.84,
            "max_drawdown_usd": 0.1,
            "hit_rate": 1.0,
            "profit_factor": float("inf"),
            "LIQUIDATABLE_NET": True,
            "duplicate_trade_ids": 0,
            "trade_ids_count": 2,
            "trade_ids_sha256": "c" * 64,
        },
        "temporal_evidence": {
            "oos": {
                "gross_pnl_usd": 4.3,
                "fees_usd": 0.05,
                "spread_cost_usd": 0.05,
                "slippage_cost_usd": 0.05,
                "latency_cost_usd": 0.05,
                "net_pnl_usd": 4.1,
                "sample_count": 1,
                "liquidatable_net": True,
                "duplicate_trade_ids": 0,
                "trade_ids_count": 1,
                "trade_ids_sha256": "d" * 64,
                "no_lookahead": True,
            },
            "forward": {
                "gross_pnl_usd": 4.5,
                "fees_usd": 0.05,
                "spread_cost_usd": 0.05,
                "slippage_cost_usd": 0.05,
                "latency_cost_usd": 0.05,
                "net_pnl_usd": 4.3,
                "sample_count": 1,
                "liquidatable_net": True,
                "duplicate_trade_ids": 0,
                "trade_ids_count": 1,
                "trade_ids_sha256": "e" * 64,
                "post_freeze": True,
            },
            "placebos": {"beaten": True},
        },
    }

    campaign = build_copy_campaign(
        report, freeze=freeze, datasets=datasets, require_daily=True
    )

    assert campaign["net_pnl_usd"] == 8.4
    assert campaign["liquidatable_net"] is True
    assert campaign["objective_status"] == "NON_ATTEINT"
    assert "OOS_NO_LOOKAHEAD_PROOF_MISSING" in campaign["objective_reasons"]
    assert campaign["copy_checkpoint_integrity"]["proof_trade_count"] == 2
    assert campaign["daily_evidence"]["min_daily_net_pnl_usd"] == 4.1
    assert campaign["period"]["proof_window"] == report["proof_window"]


def test_executable_copy_campaign_zero_closed_is_non_mesurable() -> None:
    report = {
        "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
        "metaorder_audit": {"metaorders": 21},
        "summary": {
            "positions_ouvertes": 0,
            "positions_fermees": 0,
            "gross_pnl_usd": 0.0,
            "fees_usd": 0.0,
            "spread_cost_usd": 0.0,
            "slippage_cost_usd": 0.0,
            "latency_cost_usd": 0.0,
            "net_pnl_usd": 0.0,
            "LIQUIDATABLE_NET": False,
            "duplicate_trade_ids": 0,
            "trade_ids_count": 0,
            "trade_ids_sha256": "e" * 64,
        },
    }
    campaign = build_copy_campaign(report, freeze=None, datasets={"files": []})

    assert campaign["net_pnl_usd"] is None
    assert campaign["gross_pnl_usd"] is None
    assert "UNMEASURED:net_pnl_usd" in campaign["objective_reasons"]


def test_executable_lead_lag_campaign_maps_closed_ledger_and_temporal_proof(
    tmp_path: Path,
) -> None:
    datasets = {"dataset_fingerprint": "d" * 64, "files": []}
    freeze = freeze_parameters(
        tmp_path,
        "lead_lag",
        {"execution_model": "causal_marketable_top_v3"},
        datasets,
        campaign_id="lead-executable",
        frozen_at_ms=10,
    )
    economic_contract = build_lead_lag_contract(
        mode=EconomicRunMode.CERTIFIABLE
    ).receipt()
    report = {
        "statut": "PROMETTEUR",
        "chocs_test": 4,
        "executable_campaign": {
            "economic_contract": economic_contract,
            "execution_model": "causal_marketable_top_v3",
            "diagnostics": {"candidate_observations": 4, "missing_top_sizes": 0},
            "summary": {
                "positions_ouvertes": 4,
                "positions_fermees": 4,
                "gross_pnl_usd": 5.0,
                "fees_usd": 0.2,
                "spread_cost_usd": 0.2,
                "slippage_cost_usd": 0.0,
                "latency_cost_usd": 0.1,
                "net_pnl_usd": 4.5,
                "roi_pct": 0.45,
                "max_drawdown_usd": 0.1,
                "hit_rate": 0.75,
                "profit_factor": 3.0,
                "LIQUIDATABLE_NET": True,
                "duplicate_trade_ids": 0,
                "trade_ids_count": 4,
                "trade_ids_sha256": "f" * 64,
            },
            "temporal_evidence": {
                "oos": {
                    "gross_pnl_usd": 2.3,
                    "fees_usd": 0.1,
                    "spread_cost_usd": 0.1,
                    "slippage_cost_usd": 0.05,
                    "latency_cost_usd": 0.05,
                    "net_pnl_usd": 2.0,
                    "sample_count": 2,
                    "liquidatable_net": True,
                    "duplicate_trade_ids": 0,
                    "trade_ids_count": 2,
                    "trade_ids_sha256": "g" * 64,
                    "no_lookahead": True,
                },
                "forward": {
                    "gross_pnl_usd": 2.8,
                    "fees_usd": 0.1,
                    "spread_cost_usd": 0.1,
                    "slippage_cost_usd": 0.05,
                    "latency_cost_usd": 0.05,
                    "net_pnl_usd": 2.5,
                    "sample_count": 2,
                    "liquidatable_net": True,
                    "duplicate_trade_ids": 0,
                    "trade_ids_count": 2,
                    "trade_ids_sha256": "h" * 64,
                    "post_freeze": True,
                },
                "placebos": {"beaten": True},
            },
        },
    }

    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        build_lead_lag_campaign(report, freeze=freeze, datasets=datasets)


def test_lead_lag_without_sized_closed_episodes_remains_unmeasured() -> None:
    report = {
        "statut": "PAS_D_EDGE",
        "executable_campaign": {
            "diagnostics": {"candidate_observations": 20, "missing_top_sizes": 20},
            "summary": {
                "positions_ouvertes": 0,
                "positions_fermees": 0,
                "gross_pnl_usd": 0.0,
                "fees_usd": 0.0,
                "spread_cost_usd": 0.0,
                "slippage_cost_usd": 0.0,
                "latency_cost_usd": 0.0,
                "net_pnl_usd": 0.0,
                "LIQUIDATABLE_NET": False,
                "duplicate_trade_ids": 0,
                "trade_ids_count": 0,
                "trade_ids_sha256": "0" * 64,
            },
        },
    }

    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        build_lead_lag_campaign(report, freeze=None, datasets={"files": []})


def test_lead_lag_daily_proof_uses_only_liquidatable_proof_trades() -> None:
    report = {
        "statut": "PROMETTEUR",
        "executable_campaign": {
            "trades": [
                {
                    "exit_ts_ns": 1_725_571_200_000_000_000,
                    "net_pnl_usd": 5.5,
                    "liquidatable_net": True,
                    "walk_forward_segment": "oos",
                },
                {
                    "exit_ts_ns": 1_725_657_600_000_000_000,
                    "net_pnl_usd": 5.1,
                    "liquidatable_net": True,
                    "walk_forward_segment": "forward",
                },
                {
                    "exit_ts_ns": 1_725_571_200_000_000_000,
                    "net_pnl_usd": 99.5,
                    "liquidatable_net": False,
                    "walk_forward_segment": "oos",
                },
            ],
        },
    }

    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        build_lead_lag_campaign(
            report,
            freeze=None,
            datasets={"files": []},
            require_daily=True,
        )


def test_cross_campaign_keeps_unmeasured_slippage_and_two_leg_proof(tmp_path: Path) -> None:
    datasets = {"dataset_fingerprint": "d" * 64, "files": []}
    freeze = freeze_parameters(
        tmp_path,
        "cross_venue_dislocation_v2",
        {"threshold": 15},
        datasets,
        campaign_id="cross",
        frozen_at_ms=1,
    )
    report = {
        "verdict_realiste_16bps": {
            "verdict": "KILL",
            "n_trades": 2,
            "positions_ouvertes": 2,
            "positions_fermees": 2,
            "gross_pnl_usd": 1.0,
            "fees_usd": 0.2,
            "spread_cost_usd": 0.1,
            "slippage_cost_usd": None,
            "latency_cost_usd": 0.1,
            "net_total_usd": 0.6,
            "roi_pct": 0.06,
            "max_drawdown_usd": 0.2,
            "hit_rate": 0.5,
            "profit_factor": 1.0,
            "LIQUIDATABLE_NET": False,
            "all_positions_two_leg_closed": True,
            "duplicate_trade_ids": 0,
            "trade_ids_count": 2,
            "trade_ids_sha256": "b" * 64,
        },
        "trades": [
            {"ts_detect": 10, "ts_out": 20},
            {"ts_detect": 30, "ts_out": 40},
        ],
        "hypothesis_audit": {
            "frozen_mechanism_status": "KILL",
            "retrospective_direction_switch_forbidden": True,
            "inverted_direction_control": {"promotable": False},
        },
    }
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        build_cross_campaign(report, freeze=freeze, datasets=datasets)


def test_campaign_json_has_no_case_insensitive_duplicate_keys(tmp_path: Path) -> None:
    campaign = build_copy_campaign({}, freeze=None, datasets={"files": []})
    lowered = [key.lower() for key in campaign]

    assert len(lowered) == len(set(lowered))
    assert "liquidatable_net" in campaign
    assert "LIQUIDATABLE_NET" not in campaign


def test_protocol_freeze_reuses_oldest_boundary_after_dataset_growth(tmp_path: Path) -> None:
    protocol = {"calibration_protocol": "wf-v1", "grid_sha256": "a" * 64}
    old = freeze_parameters(
        tmp_path,
        "cross_venue_dislocation_v2",
        {**protocol, "walk_forward_bounds": {"oos_start_ms": 100}},
        {"dataset_fingerprint": "old"},
        campaign_id="old",
        frozen_at_ms=1000,
    )
    freeze_parameters(
        tmp_path,
        "cross_venue_dislocation_v2",
        {**protocol, "walk_forward_bounds": {"oos_start_ms": 999}},
        {"dataset_fingerprint": "new"},
        campaign_id="new",
        frozen_at_ms=2000,
    )

    from hl_observer.simulation.economic_campaigns import find_oldest_parameter_freeze

    reused = find_oldest_parameter_freeze(
        tmp_path,
        "cross_venue_dislocation_v2",
        required_parameters=protocol,
    )

    assert reused == old
    assert reused["parameters"]["walk_forward_bounds"]["oos_start_ms"] == 100


def test_markdown_separates_proof_status_from_the_informational_daily_reference() -> None:
    rows = [
        {"family": "copy_vault", "objective_status": "NON_ATTEINT", "objective_reasons": []},
        {"family": "lead_lag", "objective_status": "NON_ATTEINT", "objective_reasons": []},
        {
            "family": "cross_venue_dislocation_v2",
            "objective_status": "NON_ATTEINT",
            "objective_reasons": [],
        },
    ]
    report = render_campaign_report(rows)

    assert "Le repere historique de +5 USD nets/jour est informatif" in report
    assert "Copy-Vault - STATUT DE PREUVE : NON_ATTEINT" in report
    assert "Cross-Venue (Lead-Lag) - STATUT DE PREUVE : NON_ATTEINT" in report
    assert "Arbitrage (Cross-Venue Dislocation v2) - STATUT DE PREUVE : NON_ATTEINT" in report
    assert "Repere journalier utilise comme gate: False" in report
    assert "Carry OFF" in report
    assert "PnL net eligible a la preuve: NON ELIGIBLE A LA PREUVE" in report


def test_markdown_never_presents_provisional_positive_pnl_as_proven() -> None:
    report = render_campaign_report(
        [
            {
                "family": "copy_vault",
                "objective_status": "NON_ATTEINT",
                "objective_reasons": [
                    "PARAMETERS_NOT_FROZEN_BEFORE_EVALUATION",
                    "TARGET_NET_USD_NOT_REACHED",
                ],
                "net_pnl_usd": 9.0,
                "eligible_net_pnl_usd": None,
                "parameters_frozen": False,
                "oos": {"sample_count": 1, "net_pnl_usd": 9.0, "no_lookahead": True},
                "forward": {"sample_count": 0, "net_pnl_usd": None},
                "placebos": {"beaten": True},
            }
        ]
    )

    assert "PnL net observe (diagnostic): +9.000000 USD" in report
    assert "PnL net eligible a la preuve: NON ELIGIBLE A LA PREUVE" in report
    assert "Raisons bloquantes: PARAMETERS_NOT_FROZEN_BEFORE_EVALUATION" in report
    assert "Reperes informatifs non atteints: TARGET_NET_USD_NOT_REACHED" in report
    assert "STATUT DE PREUVE : ATTEINT" not in report


def test_markdown_separe_les_couts_de_preuve_des_couts_globaux() -> None:
    campaign = build_copy_campaign({}, freeze=None, datasets={"files": []})
    campaign.update(
        {
            "proof_economics": {
                "gross_pnl_usd": 5.5,
                "fees_usd": 0.2,
                "spread_cost_usd": 0.2,
                "slippage_cost_usd": 0.1,
                "latency_cost_usd": 0.1,
                "trade_ids_count": 4,
                "trade_ids_sha256": "f" * 64,
            }
        }
    )

    report = render_campaign_report([campaign])

    assert "PnL brut realise (diagnostic global)" in report
    assert "Preuve OOS+forward brut: 5.5" in report
    assert "Preuve OOS+forward frais: 0.2" in report
    assert f"Preuve OOS+forward trades/hash: 4 / {'f' * 64}" in report
