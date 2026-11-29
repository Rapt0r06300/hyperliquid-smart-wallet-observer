from __future__ import annotations

import json
from pathlib import Path

from hl_observer.backtesting.copy_vault_executable import PROTOCOL_NAME
from hl_observer.backtesting.copy_vault_protocol import UNBOUND_L2_SOURCE_PROTOCOL
from hl_observer.collection.copy_vault_checkpoint_tail import COMPANION_PROTOCOL
from hl_observer.simulation.economic_collection_plan import (
    COLLECTION_SURFACE_GITHUB_HOSTED_EPOCH,
    COLLECTION_SURFACE_LOCAL_PAPER,
    COLLECTION_SURFACE_UNMEASURABLE,
    build_collection_plan,
    write_collection_plan,
)


def _campaign(family: str, **changes):
    row = {
        "family": family,
        "objective_status": "NON_ATTEINT",
        "objective_reasons": ["TARGET_NET_USD_NOT_REACHED"],
        "closed_positions": 0,
        "parameter_freeze": None,
    }
    row.update(changes)
    return row


def _raw_reports():
    return {
        "copy_vault": {
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "canonical_input_audit": {
                "raw_fills": 100,
                "alpha_entries": 12,
                "missing_or_stale_asof_nav_rejected": 7,
            },
            "metaorder_audit": {"metaorders": 9},
            "book_meta": {"valid_rows": 1000, "coins": 3},
            "causal_protocol_audit": {
                "causal_protocol_metaorders": 9,
                "causal_protocol_book_rows": 1000,
            },
            "calibration": {
                "selection_eligible": False,
                "minimum_train_trades": 8,
                "grid": [
                    {"diagnostics": {"STALE_OR_MISSING_REFERENCE_BOOK": 9}}
                ]
            },
        },
        "lead_lag": {
            "executable_campaign": {
                "schema_version": "hypersmart.lead_lag_executable_campaign.v1",
                "execution_model": "causal_marketable_top_v3",
                "diagnostics": {
                    "candidate_observations": 30,
                    "liquidatable_observations": 0,
                    "missing_top_sizes": 30,
                },
            }
        },
        "cross_venue_dislocation_v2": {
            "schema_version": "hypersmart.cross_venue_campaign.v2",
            "verdict_realiste_16bps": {
                "positions_fermees": 20,
                "net_total_usd": -2.0,
                "profit_factor": 0.5,
                "LIQUIDATABLE_NET": True,
                "all_positions_two_leg_closed": True,
            },
            "temporal_evidence": {
                "oos": {
                    "net_pnl_usd": -0.4,
                    "sample_count": 4,
                    "no_lookahead": True,
                    "liquidatable_net": True,
                },
                "forward": {"net_pnl_usd": None, "sample_count": 0},
                "placebos": {"beaten": False},
            },
        },
    }


def test_plan_distinguishes_future_data_from_killed_hypothesis() -> None:
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, _raw_reports(), now_ms=123)
    by_family = {row["family"]: row for row in plan["families"]}

    assert by_family["copy_vault"]["future_data_required_only"] is True
    assert set(by_family) == {"copy_vault"}
    assert "venues-collector" not in plan["required_collectors"]
    # carnet remains useful for Copy-Vault even though Cross itself is killed.
    assert "carnet-collector" in plan["required_collectors"]
    assert plan["safe_to_claim_future_data_required_only"] is True
    assert plan["goal_complete"] is False
    assert plan["real_execution"] is False
    assert plan["collection_surface"] == COLLECTION_SURFACE_UNMEASURABLE
    assert plan["paper_observer_active"] is True
    assert plan["cloud_revenue_simulation"] is False


def test_collection_surface_requires_explicit_local_or_hosted_epoch_contract() -> None:
    campaigns = [_campaign("copy_vault"), _campaign("lead_lag"), _campaign("cross_venue_dislocation_v2")]
    raw = _raw_reports()

    local = build_collection_plan(
        campaigns,
        raw,
        collector_state={
            "runner_surface": "LOCAL",
            "paper_read_only": True,
            "real_execution": False,
        },
        now_ms=123,
    )
    assert local["collection_surface"] == COLLECTION_SURFACE_LOCAL_PAPER

    hosted = build_collection_plan(
        campaigns,
        raw,
        collector_state={
            "runner_surface": "GITHUB_HOSTED",
            "phase": "COLLECT",
            "phase_epoch": 8,
            "paper_read_only": True,
            "real_execution": False,
        },
        now_ms=123,
    )
    assert hosted["collection_surface"] == COLLECTION_SURFACE_GITHUB_HOSTED_EPOCH

    ambiguous = build_collection_plan(
        campaigns,
        raw,
        collector_state={
            "runner_surface": "GITHUB_HOSTED",
            "phase": "COLLECT",
            "phase_epoch": 8,
            "paper_read_only": True,
            "real_execution": True,
        },
        now_ms=123,
    )
    assert ambiguous["collection_surface"] == COLLECTION_SURFACE_UNMEASURABLE


def test_plan_recognizes_prefreeze_maker_queue_pipeline_as_data_only() -> None:
    raw = _raw_reports()
    raw["lead_lag"] = {
        "canonical_mechanism": (
            "causal_eth_strong_shock_full_fifo_maker_entry_taker_exit_v1"
        ),
        "provisional_without_physical_freeze": True,
        "maker_queue_replay": {
            "schema_version": "hypersmart.lead_lag_queue_replay.v1",
            "mechanism": "lead_lag_v3_eth_strong_shock_queue_maker",
            "strong_shocks_seen": 0,
            "maker_queue_candidates": [],
            "paper_read_only": True,
            "real_execution": False,
        },
        "calibration": {
            "status": "NO_PREDECLARED_STRONG_SHOCKS",
            "queue_proven_fills": 0,
        },
        "next_hypothesis_v3": {
            "mechanism": "lead_lag_v3_eth_strong_shock_queue_maker",
            "status": "NO_PREDECLARED_STRONG_SHOCKS",
            "selection_eligible": False,
            "physical_freeze_allowed": False,
            "exact_next_evidence": [
                "ETH strong-shock candidates observed before any outcome is known",
                "multi-level L2 snapshot plus incremental trades at the passive price",
                "initial quantity ahead and queue replay proving each maker fill",
            ],
        },
    }
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    assert [row["family"] for row in plan["families"]] == ["copy_vault"]
    assert all(row["family"] != "lead_lag" for row in plan["families"])


def test_plan_records_exact_collectors_progress_and_freeze() -> None:
    campaigns = [
        _campaign("copy_vault"),
        _campaign(
            "lead_lag",
            parameter_freeze={
                "campaign_id": "lead-freeze",
                "frozen_at_ms": 100,
                "parameters_sha256": "a" * 64,
                "path": "freeze.json",
            },
        ),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(
        campaigns,
        _raw_reports(),
        collector_state={"profil": "harvest", "manquants": []},
        now_ms=123,
    )
    assert "bbo-collector" not in plan["required_collectors"]
    assert "vault-collector" in plan["required_collectors"]
    copy = next(row for row in plan["families"] if row["family"] == "copy_vault")
    assert "runtime/data/copy_vault_l2_tape.jsonl" in copy["required_artifacts"]
    assert "runtime/data/vault_fills_live.jsonl" in copy["required_artifacts"]
    assert copy["progress"]["causal_protocol_metaorders"] == 9
    assert copy["progress"]["causal_protocol_book_rows"] == 1000
    assert copy["progress"]["stale_or_missing_book_rejections_across_grid"] == 9
    assert copy["progress"]["book_rejections_across_grid"]["STALE_OR_MISSING_REFERENCE_BOOK"] == 9
    assert [row["family"] for row in plan["families"]] == ["copy_vault"]
    assert plan["collector_state"]["profil"] == "harvest"


def test_copy_plan_requires_running_causal_checkpoint_protocol() -> None:
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]
    stale = build_collection_plan(
        campaigns,
        _raw_reports(),
        collector_state={
            "actifs": {"userfills-live": 42},
            "protocols": {},
        },
        now_ms=123,
    )
    copy = next(row for row in stale["families"] if row["family"] == "copy_vault")
    assert copy["evidence_state"] == "CAUSAL_COLLECTOR_PROTOCOL_RESTART_REQUIRED"
    assert copy["running_collector_protocol_ready"] is False
    assert copy["future_data_required_only"] is False
    assert "restart userfills-live" in copy["exact_missing_evidence"][0]

    current = build_collection_plan(
        campaigns,
        _raw_reports(),
        collector_state={
            "actifs": {"userfills-live": 42},
            "protocols": {"userfills-live": UNBOUND_L2_SOURCE_PROTOCOL},
        },
        now_ms=123,
    )
    copy = next(row for row in current["families"] if row["family"] == "copy_vault")
    assert copy["evidence_state"] == "CAUSAL_COLLECTOR_PROTOCOL_RESTART_REQUIRED"
    assert copy["running_collector_protocol_ready"] is False
    assert copy["progress"]["active_collector_protocol"] == UNBOUND_L2_SOURCE_PROTOCOL

    companion = build_collection_plan(
        campaigns,
        _raw_reports(),
        collector_state={
            "actifs": {
                "userfills-live": 42,
                "copy-vault-checkpoints": 43,
            },
            "protocols": {
                "userfills-live": UNBOUND_L2_SOURCE_PROTOCOL,
                "copy-vault-checkpoints": COMPANION_PROTOCOL,
            },
        },
        now_ms=123,
    )
    copy = next(row for row in companion["families"] if row["family"] == "copy_vault")
    assert copy["evidence_state"] == "FUTURE_CAUSAL_BOOK_AND_VAULT_DATA_REQUIRED"
    assert copy["running_collector_protocol_ready"] is True
    assert copy["progress"]["active_companion_protocol"] == COMPANION_PROTOCOL
    assert "copy-vault-checkpoints" in copy["required_collectors"]

    conflict = build_collection_plan(
        campaigns,
        _raw_reports(),
        collector_state={
            "actifs": {
                "userfills-live": 42,
                "copy-vault-checkpoints": 43,
            },
            "protocols": {
                "userfills-live": PROTOCOL_NAME,
                "copy-vault-checkpoints": COMPANION_PROTOCOL,
            },
        },
        now_ms=123,
    )
    copy = next(row for row in conflict["families"] if row["family"] == "copy_vault")
    assert copy["evidence_state"] == "CHECKPOINT_WRITER_CONFLICT"
    assert copy["running_collector_protocol_ready"] is False
    assert copy["progress"]["checkpoint_writer_conflict"] is True


def test_plan_kills_frozen_lead_lag_negative_oos_and_forward() -> None:
    raw = _raw_reports()
    raw["lead_lag"]["executable_campaign"]["temporal_evidence"] = {
        "oos": {
            "net_pnl_usd": -0.21,
            "sample_count": 9,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": {
            "net_pnl_usd": -0.60,
            "sample_count": 15,
            "post_freeze": True,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "placebos": {"beaten": True},
    }
    campaigns = [
        _campaign("copy_vault"),
        _campaign(
            "lead_lag",
            closed_positions=24,
            net_pnl_usd=-0.81,
            profit_factor=0.02,
        ),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    assert [row["family"] for row in plan["families"]] == ["copy_vault"]
    assert "venues-collector" not in plan["required_collectors"]


def test_plan_kills_copy_vault_after_valid_negative_oos() -> None:
    raw = _raw_reports()
    raw["copy_vault"]["temporal_evidence"] = {
        "oos": {
            "net_pnl_usd": -1.85,
            "sample_count": 14,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": {
            "net_pnl_usd": 0.0,
            "sample_count": 0,
            "no_lookahead": True,
            "post_freeze": False,
            "liquidatable_net": False,
        },
        "placebos": {"beaten": True},
    }
    campaigns = [
        _campaign("copy_vault", closed_positions=49, net_pnl_usd=-9.84),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    copy = next(row for row in plan["families"] if row["family"] == "copy_vault")

    assert copy["evidence_state"] == "HYPOTHESIS_KILLED_OOS"
    assert copy["collection_actionable"] is False
    assert copy["future_data_required_only"] is False
    assert copy["methodology_action"] == "KILL_CURRENT_FROZEN_HYPOTHESIS_OR_DECLARE_NEW_MECHANISM"
    assert copy["progress"]["oos_sample_count"] == 14
    assert copy["progress"]["oos_passes"] is False
    assert copy["progress"]["post_freeze_trade_deficit_minimum"] == 1
    assert "vault-collector" not in plan["required_collectors"]


def test_plan_continue_v5_distinct_sans_reparer_l_ancien_oos() -> None:
    raw = _raw_reports()
    raw["copy_vault"]["temporal_evidence"] = {
        "oos": {
            "net_pnl_usd": -1.85,
            "sample_count": 14,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": {"net_pnl_usd": None, "sample_count": 0},
        "placebos": {"beaten": True},
    }
    raw["copy_vault"]["next_hypothesis_v5"] = {
        "mechanism": "copy_vault_v5_causal_leader_reduce_or_time_stop",
        "status": "NO_ROBUST_TRAIN_CANDIDATE",
        "selection_eligible": False,
        "collection_actionable": True,
        "heldout_evaluated": False,
        "paper_read_only": True,
        "real_execution": False,
        "exact_next_evidence": ["one more independent causal TRAIN trade"],
        "collection_diagnostic": {
            "best_sample_count": 7,
            "best_distinct_days": 2,
            "best_net_pnl_usd": 9.87,
        },
    }
    campaigns = [
        _campaign("copy_vault", closed_positions=49, net_pnl_usd=-9.84),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(
        campaigns,
        raw,
        collector_state={
            "actifs": {"userfills-live": 42, "copy-vault-checkpoints": 43},
            "protocols": {
                "userfills-live": UNBOUND_L2_SOURCE_PROTOCOL,
                "copy-vault-checkpoints": COMPANION_PROTOCOL,
            },
        },
        now_ms=123,
    )
    copy = next(row for row in plan["families"] if row["family"] == "copy_vault")

    assert copy["evidence_state"] == "NEW_HYPOTHESIS_V5_FUTURE_CAUSAL_DATA_REQUIRED"
    assert copy["collection_actionable"] is True
    assert copy["future_data_required_only"] is True
    assert copy["methodology_action"] == "CONTINUE_PREDECLARED_V5_CAUSAL_COLLECTION"
    assert copy["progress"]["next_hypothesis_v5"]["collection_actionable"] is True
    assert "userfills-live" in plan["required_collectors"]
    assert "old OOS" in copy["exact_missing_evidence"][1]


def test_plan_refuse_de_reactiver_v5_sans_preuve_read_only() -> None:
    raw = _raw_reports()
    raw["copy_vault"]["temporal_evidence"] = {
        "oos": {
            "net_pnl_usd": -1.85,
            "sample_count": 14,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": {"net_pnl_usd": None, "sample_count": 0},
    }
    raw["copy_vault"]["next_hypothesis_v5"] = {
        "status": "NO_ROBUST_TRAIN_CANDIDATE",
        "selection_eligible": False,
        "collection_actionable": True,
        "heldout_evaluated": False,
        "paper_read_only": False,
        "real_execution": False,
    }
    campaigns = [
        _campaign("copy_vault", closed_positions=49),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    copy = next(row for row in plan["families"] if row["family"] == "copy_vault")

    assert copy["evidence_state"] == "HYPOTHESIS_KILLED_OOS"
    assert copy["collection_actionable"] is False


def test_plan_kills_lead_lag_after_negative_oos_without_waiting_for_forward() -> None:
    raw = _raw_reports()
    raw["lead_lag"]["executable_campaign"]["temporal_evidence"] = {
        "oos": {
            "net_pnl_usd": -0.18,
            "sample_count": 5,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": None,
        "placebos": {"beaten": False},
    }
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag", closed_positions=27, net_pnl_usd=-1.20),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    assert [row["family"] for row in plan["families"]] == ["copy_vault"]


def test_plan_collects_only_predeclared_v3_queue_evidence_after_old_rule_dies() -> None:
    raw = _raw_reports()
    raw["lead_lag"]["executable_campaign"]["temporal_evidence"] = {
        "oos": {
            "net_pnl_usd": -0.18,
            "sample_count": 5,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": None,
        "placebos": {"beaten": False},
    }
    raw["lead_lag"]["next_hypothesis_v3"] = {
        "mechanism": "ETH_STRONG_SHOCK_QUEUE_AWARE_MAKER",
        "status": "MORE_DATA_QUEUE_EVIDENCE_REQUIRED",
        "selection_eligible": False,
        "physical_freeze_allowed": False,
        "exact_next_evidence": ["queue events proving price-time priority"],
        "selection_evidence_sha256": "b" * 64,
    }
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag", closed_positions=27, net_pnl_usd=-1.20),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    assert [row["family"] for row in plan["families"]] == ["copy_vault"]


def test_plan_does_not_restart_collection_for_v3_kill_verdict() -> None:
    raw = _raw_reports()
    raw["lead_lag"]["executable_campaign"]["temporal_evidence"] = {
        "oos": {
            "net_pnl_usd": -0.18,
            "sample_count": 5,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": None,
        "placebos": {"beaten": False},
    }
    raw["lead_lag"]["next_hypothesis_v3"] = {
        "mechanism": "ETH_STRONG_SHOCK_QUEUE_AWARE_MAKER",
        "status": "KILL_TRAIN_NON_POSITIVE_NET",
        "selection_eligible": False,
        "physical_freeze_allowed": False,
        "exact_next_evidence": [],
        "selection_evidence_sha256": "c" * 64,
    }
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag", closed_positions=27, net_pnl_usd=-1.20),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    assert [row["family"] for row in plan["families"]] == ["copy_vault"]


def test_copy_plan_counts_entry_exit_and_missing_coin_book_rejections() -> None:
    raw = _raw_reports()
    raw["copy_vault"]["calibration"]["grid"] = [
        {
            "summary": {"positions_fermees": 0},
            "diagnostics": {
                "NO_OBSERVED_BOOK_FOR_COIN": 1,
                "STALE_OR_MISSING_ENTRY_BOOK": 2,
                "STALE_OR_MISSING_EXIT_BOOK": 3,
            },
        }
    ]
    campaigns = [
        _campaign("copy_vault", closed_positions=1, net_pnl_usd=0.75),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    copy = next(row for row in plan["families"] if row["family"] == "copy_vault")

    assert copy["evidence_state"] == "FUTURE_CAUSAL_BOOK_AND_VAULT_DATA_REQUIRED"
    assert copy["future_data_required_only"] is True
    assert copy["progress"]["stale_or_missing_book_rejections_across_grid"] == 6
    assert copy["progress"]["book_rejections_across_grid"] == {
        "NO_OBSERVED_BOOK_FOR_COIN": 1,
        "STALE_OR_MISSING_REFERENCE_BOOK": 0,
        "STALE_OR_MISSING_ENTRY_BOOK": 2,
        "STALE_OR_MISSING_EXIT_BOOK": 3,
        "NON_CAUSAL_FORWARD_BOOK": 0,
    }
    assert copy["progress"]["parameters_frozen"] is False


def test_temporal_progress_rejects_fractional_and_text_counts() -> None:
    raw = _raw_reports()
    raw["copy_vault"]["temporal_evidence"] = {
        "oos": {
            "sample_count": 2.9,
            "net_pnl_usd": 1.0,
            "no_lookahead": True,
            "liquidatable_net": True,
        },
        "forward": {
            "sample_count": "3",
            "net_pnl_usd": 1.0,
            "no_lookahead": True,
            "post_freeze": True,
            "liquidatable_net": True,
        },
    }
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]

    plan = build_collection_plan(campaigns, raw, now_ms=123)
    copy = next(row for row in plan["families"] if row["family"] == "copy_vault")

    assert copy["progress"]["oos_sample_count"] == 0
    assert copy["progress"]["forward_sample_count"] == 0
    assert copy["progress"]["oos_valid"] is False
    assert copy["progress"]["forward_valid"] is False
    assert copy["evidence_state"] != "PROVEN"


def test_write_plan_is_strict_json_and_human_readable(tmp_path: Path) -> None:
    campaigns = [
        _campaign("copy_vault"),
        _campaign("lead_lag"),
        _campaign("cross_venue_dislocation_v2", closed_positions=20),
    ]
    plan = build_collection_plan(campaigns, _raw_reports(), now_ms=123)

    state_path, report_path = write_collection_plan(tmp_path, plan)
    decoded = json.loads(state_path.read_text(encoding="utf-8"))

    assert decoded["generated_at_ms"] == 123
    assert decoded["paper_read_only"] is True
    assert "NaN" not in state_path.read_text(encoding="utf-8")
    assert "Infinity" not in state_path.read_text(encoding="utf-8")
    rendered = report_path.read_text(encoding="utf-8")
    assert "## copy_vault" in rendered
    assert "## lead_lag" not in rendered
    assert "## cross_venue_dislocation_v2" not in rendered
    assert "Collecte encore actionnable" in rendered


def test_le_poll_REST_est_exige_car_il_capte_ce_que_le_WS_rate() -> None:
    """Mesure du 22/11/2026 : sur les MEMES vaults dans la MEME fenetre, le WS rate 16,6 %.

    `tools/couverture_live_contre_poll.py` restreint les deux sources a leur intersection
    stricte -- 14 vaults communs, 22,67 h de fenetre partagee -- parce que les comparer
    globalement n'a aucun sens (live : 17 vaults sur 13 jours ; poll : 27 vaults sur 1 jour,
    donc les « exclusifs » mesurent d'abord le perimetre). Sur l'intersection :

        fills live 26 864 | fills poll 31 500 | union 32 201
        manques par LIVE : 5 337  (16,57 %)   <- le flux « live » est le plus troue
        manques par POLL :   701  ( 2,18 %)
        couverture de la meilleure source : 97,82 %

    Un fill manquant a l'entree ou a la sortie rend l'episode incomplet, et le labo le rejette
    (1 045 `STALE_OR_MISSING_EXIT_BOOK` sur 1 613 candidats TRAIN). Exiger `userfills-live`
    sans `userfills-poll` laisserait donc l'operateur perdre un fill sur six en croyant avoir
    allume tout le necessaire. `slots_userfills.py` le disait deja en prose (« un autre
    collecteur voit deja tout le monde : le poll REST ») ; ce test en fait une exigence.
    """
    plan = build_collection_plan(
        [{"family": "copy_vault", "objective_status": "NON_ATTEINT"}], {"copy_vault": {}})
    requis = plan["required_collectors"]
    assert "userfills-poll" in requis, "le poll REST est la source de fills la plus complete"
    assert "userfills-live" in requis, "le WS reste requis : il capte 2,18 % que le poll rate"
    copy = next(row for row in plan["families"] if row["family"] == "copy_vault")
    assert "runtime/data/vault_fills_poll.jsonl" in copy["required_artifacts"]


def test_plan_does_not_require_historical_daily_reference_for_bound_positive_proof() -> None:
    campaign = _campaign(
        "copy_vault",
        objective_status="POSITIF_SOUS_REPERE",
        objective_reasons=["TARGET_NET_USD_NOT_REACHED"],
        eligible_net_pnl_usd=3.1,
        proof_economics={"net_pnl_usd": 3.1},
        economic_binding={"ready": True},
    )

    plan = build_collection_plan([campaign], _raw_reports(), now_ms=123)

    assert plan["goal_complete"] is True
    assert plan["target_is_gate"] is False
    assert "historical +5 USD/day reference only" in plan["promotion_rule"]


def test_plan_does_not_complete_on_unbound_legacy_positive_status() -> None:
    campaign = _campaign(
        "copy_vault",
        objective_status="POSITIF_SOUS_REPERE",
        eligible_net_pnl_usd=3.1,
        economic_binding={"ready": False},
    )

    plan = build_collection_plan([campaign], _raw_reports(), now_ms=123)

    assert plan["goal_complete"] is False
