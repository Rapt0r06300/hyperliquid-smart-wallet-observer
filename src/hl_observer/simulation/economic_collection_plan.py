"""Truthful, resumable collection plan for active economic campaigns.

The plan is deliberately diagnostic.  It never creates observations or turns
an unmeasured/negative campaign into a success.  Its purpose is to distinguish
missing future market evidence from a hypothesis that has already failed OOS.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_executable import PROTOCOL_NAME as COPY_VAULT_PROTOCOL
from hl_observer.backtesting.copy_vault_protocol import UNBOUND_L2_SOURCE_PROTOCOL
from hl_observer.collection.copy_vault_checkpoint_tail import (
    COMPANION_PROTOCOL as COPY_VAULT_COMPANION_PROTOCOL,
)

from .copy_vault_collection_contract import (
    COPY_VAULT_REQUIRED_ARTIFACTS,
    COPY_VAULT_REQUIRED_COLLECTORS,
)
from .economic_campaigns import REPORT_DIR
from .economic_objective import (
    CANONICAL_FAMILIES,
    STARTING_CAPITAL_USD,
    TARGET_NET_USD_PER_DAY,
    canonical_family,
)

SCHEMA_VERSION = "hypersmart.economic_collection_resume.v2"
STATE_FILENAME = "collection_resume_state.json"
REPORT_FILENAME = "HYPERSMART_ECONOMIC_COLLECTION_RESUME.md"
COPY_BOOK_REJECTION_REASONS = (
    "NO_OBSERVED_BOOK_FOR_COIN",
    "STALE_OR_MISSING_REFERENCE_BOOK",
    "STALE_OR_MISSING_ENTRY_BOOK",
    "STALE_OR_MISSING_EXIT_BOOK",
    "NON_CAUSAL_FORWARD_BOOK",
)
COLLECTION_SURFACE_LOCAL_PAPER = "LOCAL_PAPER_READ_ONLY"
COLLECTION_SURFACE_GITHUB_HOSTED_EPOCH = "GITHUB_HOSTED_EPOCH"
COLLECTION_SURFACE_UNMEASURABLE = "UNMEASURABLE"


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _collection_surface(collector_state: Mapping[str, Any] | None) -> str:
    """Classify the execution surface only from explicit, safe declarations.

    Missing or contradictory fields must stay UNMEASURABLE; a local process is
    never upgraded to hosted evidence by inference from a generic status field.
    """
    state = _mapping(collector_state)
    surface = state.get("runner_surface")
    paper_read_only = state.get("paper_read_only")
    real_execution = state.get("real_execution")
    if paper_read_only is not True or real_execution is not False:
        return COLLECTION_SURFACE_UNMEASURABLE
    if surface == "LOCAL":
        return COLLECTION_SURFACE_LOCAL_PAPER
    if surface == "GITHUB_HOSTED":
        phase = state.get("phase")
        epoch = state.get("phase_epoch")
        if phase == "COLLECT" and type(epoch) is int and epoch >= 1:
            return COLLECTION_SURFACE_GITHUB_HOSTED_EPOCH
    return COLLECTION_SURFACE_UNMEASURABLE


def _integer(value: object) -> int:
    """Read a non-negative JSON counter without coercion or truncation."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _freeze(campaign: Mapping[str, Any]) -> dict[str, Any] | None:
    value = campaign.get("parameter_freeze")
    if not isinstance(value, Mapping):
        return None
    return {
        "campaign_id": value.get("campaign_id"),
        "frozen_at_ms": value.get("frozen_at_ms"),
        "parameters_sha256": value.get("parameters_sha256"),
        "path": value.get("path"),
    }


def _next_hypothesis(raw: Mapping[str, Any]) -> dict[str, Any]:
    hypothesis = _mapping(raw.get("next_hypothesis_v3"))
    status = str(hypothesis.get("status") or "")
    return {
        "mechanism": hypothesis.get("mechanism"),
        "status": status or None,
        "selection_eligible": hypothesis.get("selection_eligible") is True,
        "physical_freeze_allowed": hypothesis.get("physical_freeze_allowed") is True,
        "collection_actionable": status.startswith("MORE_DATA_"),
        "exact_next_evidence": list(hypothesis.get("exact_next_evidence") or []),
        "selection_evidence_sha256": hypothesis.get("selection_evidence_sha256"),
    }


def _temporal_progress(temporal: Mapping[str, Any]) -> dict[str, Any]:
    """Return the immutable pass/fail state of OOS and forward evidence.

    A frozen protocol whose valid OOS segment is non-positive can never meet
    the campaign contract requiring positive OOS.  More future observations
    may support a *new* predeclared mechanism, but cannot repair that segment.
    """

    oos = _mapping(temporal.get("oos"))
    forward = _mapping(temporal.get("forward"))
    oos_count = _integer(oos.get("sample_count"))
    forward_count = _integer(forward.get("sample_count"))
    oos_net = _number(oos.get("net_pnl_usd"))
    forward_net = _number(forward.get("net_pnl_usd"))
    oos_valid = bool(
        oos_count > 0
        and oos_net is not None
        and oos.get("no_lookahead") is True
        and oos.get("liquidatable_net") is True
    )
    forward_valid = bool(
        forward_count > 0
        and forward_net is not None
        and forward.get("no_lookahead") is True
        and forward.get("post_freeze") is True
        and forward.get("liquidatable_net") is True
    )
    return {
        "oos_sample_count": oos_count,
        "oos_net_pnl_usd": oos_net,
        "oos_valid": oos_valid,
        "oos_passes": bool(oos_valid and oos_net is not None and oos_net > 0.0),
        "forward_sample_count": forward_count,
        "forward_net_pnl_usd": forward_net,
        "forward_valid": forward_valid,
        "forward_passes": bool(
            forward_valid and forward_net is not None and forward_net > 0.0
        ),
        "post_freeze_trade_deficit_minimum": max(0, 1 - forward_count),
    }


def _campaign_proof_complete(campaign: Mapping[str, Any]) -> bool:
    """A proof is complete on strict positive net, independent of the old daily reference."""

    status = campaign.get("objective_status")
    binding = _mapping(campaign.get("economic_binding"))
    eligible_net = _number(campaign.get("eligible_net_pnl_usd"))
    proof = _mapping(campaign.get("proof_economics"))
    proof_net = _number(proof.get("net_pnl_usd"))
    return bool(
        status in {"ATTEINT", "POSITIF_SOUS_REPERE"}
        and eligible_net is not None
        and eligible_net > 0.0
        and proof_net is not None
        and proof_net > 0.0
        and binding.get("ready") is True
    )


def _copy_state(
    campaign: Mapping[str, Any],
    raw: Mapping[str, Any],
    collector_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    audit = _mapping(raw.get("canonical_input_audit"))
    metaorders = _mapping(raw.get("metaorder_audit"))
    books = _mapping(raw.get("book_meta"))
    causal = _mapping(raw.get("causal_protocol_audit"))
    temporal = _mapping(raw.get("temporal_evidence"))
    temporal_progress = _temporal_progress(temporal)
    next_hypothesis = _next_hypothesis(raw)
    v5_raw = _mapping(raw.get("next_hypothesis_v5"))
    v5_collection_actionable = bool(
        v5_raw.get("status") == "NO_ROBUST_TRAIN_CANDIDATE"
        and v5_raw.get("collection_actionable") is True
        and v5_raw.get("selection_eligible") is not True
        and v5_raw.get("heldout_evaluated") is False
        and v5_raw.get("paper_read_only") is True
        and v5_raw.get("real_execution") is False
    )
    v5_progress = {
        "mechanism": v5_raw.get("mechanism"),
        "status": v5_raw.get("status"),
        "selection_eligible": v5_raw.get("selection_eligible") is True,
        "collection_actionable": v5_collection_actionable,
        "exact_next_evidence": list(v5_raw.get("exact_next_evidence") or []),
        "collection_diagnostic": dict(
            _mapping(v5_raw.get("collection_diagnostic"))
        ),
    }
    placebos = _mapping(temporal.get("placebos"))
    calibration = _mapping(raw.get("calibration"))
    grid = calibration.get("grid") if isinstance(calibration.get("grid"), list) else []
    book_rejections = {
        reason: sum(
            _integer(_mapping(_mapping(row).get("diagnostics")).get(reason))
            for row in grid
            if isinstance(row, Mapping)
        )
        for reason in COPY_BOOK_REJECTION_REASONS
    }
    book_rejection_total = sum(book_rejections.values())
    train_executable_episodes_max = max(
        (
            _integer(_mapping(_mapping(row).get("summary")).get("positions_fermees"))
            for row in grid
            if isinstance(row, Mapping)
        ),
        default=0,
    )
    minimum_train_episodes = max(
        1,
        _integer(calibration.get("minimum_train_trades")) or 8,
    )
    training_selection_eligible = calibration.get("selection_eligible") is True
    parameters_frozen = bool(
        campaign.get("parameters_frozen") is True or _freeze(campaign) is not None
    )
    causal_metaorders = _integer(causal.get("causal_protocol_metaorders"))
    closed = _integer(campaign.get("closed_positions"))
    schema_ready = raw.get("schema_version") == "hypersmart.copy_vault_executable_campaign.v1"
    objective_met = _campaign_proof_complete(campaign)
    measured_negative = bool(
        closed > 0
        and temporal_progress["oos_valid"]
        and _number(temporal_progress["oos_net_pnl_usd"]) is not None
        and float(temporal_progress["oos_net_pnl_usd"]) <= 0.0
    )
    collector = _mapping(collector_state)
    active_collectors = _mapping(collector.get("actifs"))
    protocols = _mapping(collector.get("protocols"))
    active_protocol = str(protocols.get("userfills-live") or "")
    companion_protocol = str(protocols.get("copy-vault-checkpoints") or "")
    legacy_userfills_bound_writer = bool(
        "userfills-live" in active_collectors
        and active_protocol == COPY_VAULT_PROTOCOL
    )
    companion_bound_writer = bool(
        "copy-vault-checkpoints" in active_collectors
        and companion_protocol == COPY_VAULT_COMPANION_PROTOCOL
    )
    checkpoint_writer_conflict = bool(
        legacy_userfills_bound_writer and companion_bound_writer
    )
    unbound_source_ready = bool(
        "userfills-live" in active_collectors
        and active_protocol == UNBOUND_L2_SOURCE_PROTOCOL
    )
    collector_protocol_ready: bool | None = None
    protocol_collectors_active = bool(
        "userfills-live" in active_collectors
        or "copy-vault-checkpoints" in active_collectors
    )
    if protocol_collectors_active:
        collector_protocol_ready = bool(
            unbound_source_ready
            and companion_bound_writer
            and not checkpoint_writer_conflict
        )
    data_only = bool(
        schema_ready
        and not objective_met
        and not measured_negative
        and not parameters_frozen
        and not training_selection_eligible
        and (
            causal_metaorders < minimum_train_episodes
            or train_executable_episodes_max < minimum_train_episodes
            or book_rejection_total > 0
        )
    )
    v5_data_only = bool(schema_ready and not objective_met and v5_collection_actionable)
    state = (
        "PROVEN"
        if objective_met
        else "CHECKPOINT_WRITER_CONFLICT"
        if checkpoint_writer_conflict
        else "CAUSAL_COLLECTOR_PROTOCOL_RESTART_REQUIRED"
        if v5_data_only and collector_protocol_ready is False
        else "NEW_HYPOTHESIS_V5_FUTURE_CAUSAL_DATA_REQUIRED"
        if v5_data_only
        else "HYPOTHESIS_KILLED_OOS"
        if measured_negative
        else "CAUSAL_COLLECTOR_PROTOCOL_RESTART_REQUIRED"
        if collector_protocol_ready is False
        else "FUTURE_CAUSAL_BOOK_AND_VAULT_DATA_REQUIRED"
        if data_only
        else "CONTROLLED_BLOCKER_REMAINS"
    )
    return {
        "family": "copy_vault",
        "evidence_state": state,
        "collection_actionable": bool(
            not objective_met
            and (
                not measured_negative
                or next_hypothesis["collection_actionable"]
                or v5_data_only
            )
        ),
        "software_pipeline_ready": schema_ready,
        "running_collector_protocol_ready": collector_protocol_ready,
        "future_data_required_only": bool(
            (data_only or v5_data_only) and collector_protocol_ready is not False
        ),
        "objective_status": campaign.get("objective_status"),
        "proof_complete": objective_met,
        "objective_reasons": list(campaign.get("objective_reasons") or []),
        "freeze": _freeze(campaign),
        "progress": {
            "raw_fills": _integer(audit.get("raw_fills")),
            "canonical_alpha_entries": _integer(audit.get("alpha_entries")),
            "missing_or_stale_nav_rejected": _integer(
                audit.get("missing_or_stale_asof_nav_rejected")
            ),
            "metaorders": _integer(metaorders.get("metaorders")),
            "historical_metaorders_audit_only": _integer(metaorders.get("all_metaorders")),
            "causal_protocol_metaorders": causal_metaorders,
            "observed_book_rows": _integer(books.get("valid_rows")),
            "causal_protocol_book_rows": _integer(
                causal.get("causal_protocol_book_rows")
            ),
            "book_coins": _integer(books.get("coins")),
            "book_rejections_across_grid": book_rejections,
            "stale_or_missing_book_rejections_across_grid": book_rejection_total,
            "train_executable_episodes_max": train_executable_episodes_max,
            "minimum_train_episodes": minimum_train_episodes,
            "training_selection_eligible": training_selection_eligible,
            "parameters_frozen": parameters_frozen,
            "closed_liquidatable_episodes": closed,
            "expected_collector_protocol": UNBOUND_L2_SOURCE_PROTOCOL,
            "active_collector_protocol": active_protocol or None,
            "expected_companion_protocol": COPY_VAULT_COMPANION_PROTOCOL,
            "active_companion_protocol": companion_protocol or None,
            "checkpoint_writer_conflict": checkpoint_writer_conflict,
            "legacy_bound_userfills_protocol": COPY_VAULT_PROTOCOL,
            **temporal_progress,
            "placebo_beaten": placebos.get("beaten") is True,
            "next_hypothesis_v3": next_hypothesis,
            "next_hypothesis_v5": v5_progress,
        },
        # Le CONTRAT (quoi allumer, quoi avoir produit) vit dans son propre module avec la
        # mesure qui le justifie : `copy_vault_collection_contract`. Extrait le 22/11/2026
        # plutot que de relever un plafond de lignes.
        "required_collectors": list(COPY_VAULT_REQUIRED_COLLECTORS),
        "required_artifacts": list(COPY_VAULT_REQUIRED_ARTIFACTS),
        "exact_missing_evidence": (
            [
                "stop the legacy bound checkpoint scheduler in userfills-live",
                "restart userfills-live with the unbound L2 source protocol",
                "keep copy-vault-checkpoints as the sole bound checkpoint writer",
            ]
            if checkpoint_writer_conflict
            else
            [
                "the frozen canonical Copy-Vault rule remains killed in valid purged OOS",
                "V5 is a separate TRAIN-only lifecycle hypothesis and cannot reuse that old OOS",
                *v5_progress["exact_next_evidence"],
            ]
            if v5_data_only
            else [
                "the frozen Copy-Vault rule is negative in valid purged OOS",
                "additional forward observations cannot repair its immutable OOS segment",
                "a materially new causal mechanism must be declared and frozen before evaluation",
            ]
            if measured_negative
            else (
                [
                    "restart userfills-live or attach copy-vault-checkpoints so a heartbeat proves the causal-checkpoint protocol",
                    "capture REFERENCE, ENTRY and EXIT books from live WS or causal /info l2Book checkpoints",
                ]
                if collector_protocol_ready is False
                else []
            )
            + [
                "at least 8 causal train metaorders with observed executable BBO",
                "entry and exit books no more than 30 seconds from each copied event",
                "purged positive OOS, positive post-freeze forward, placebo beaten",
            ]
            + next_hypothesis["exact_next_evidence"]
        ),
        "methodology_action": (
            "CONTINUE_PREDECLARED_V5_CAUSAL_COLLECTION"
            if v5_data_only
            else "KILL_CURRENT_FROZEN_HYPOTHESIS_OR_DECLARE_NEW_MECHANISM"
            if measured_negative
            else "CONTINUE_CAUSAL_TRAIN_OR_FORWARD_COLLECTION"
        ),
        "rerun_condition": (
            "new independent causal V5 leader reductions and matching executable books exist; rerun TRAIN without opening heldouts"
            if v5_data_only
            else "do not promote by waiting: test only a new predeclared mechanism against the same ledger"
            if measured_negative
            else "new causal vault metaorders and matching observed books exist after the latest "
            "input boundary; rerun then freeze only if train selection is eligible"
        ),
    }


def _lead_state(
    campaign: Mapping[str, Any],
    raw: Mapping[str, Any],
    collector_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    del collector_state
    executable = _mapping(raw.get("executable_campaign"))
    maker_replay = _mapping(raw.get("maker_queue_replay"))
    calibration = _mapping(raw.get("calibration"))
    maker_schema_ready = bool(
        raw.get("canonical_mechanism")
        == "causal_eth_strong_shock_full_fifo_maker_entry_taker_exit_v1"
        and maker_replay.get("schema_version")
        == "hypersmart.lead_lag_queue_replay.v1"
        and maker_replay.get("mechanism")
        == "lead_lag_v3_eth_strong_shock_queue_maker"
        and maker_replay.get("paper_read_only") is True
        and maker_replay.get("real_execution") is False
    )
    diagnostics = _mapping(
        maker_replay.get("diagnostics") if maker_schema_ready else executable.get("diagnostics")
    )
    temporal = _mapping(
        maker_replay.get("temporal_evidence")
        if maker_schema_ready
        else executable.get("temporal_evidence")
    )
    temporal_progress = _temporal_progress(temporal)
    next_hypothesis = _next_hypothesis(raw)
    placebos = _mapping(temporal.get("placebos"))
    candidate = _integer(diagnostics.get("candidate_observations"))
    liquidatable = _integer(diagnostics.get("liquidatable_observations"))
    missing_sizes = _integer(diagnostics.get("missing_top_sizes"))
    closed = _integer(campaign.get("closed_positions"))
    legacy_schema_ready = (
        executable.get("schema_version") == "hypersmart.lead_lag_executable_campaign.v1"
        and executable.get("execution_model") in {
            "causal_marketable_top_v3",
            "causal_marketable_top_v4_horizon_bounded_freshness",
        }
    )
    schema_ready = maker_schema_ready or legacy_schema_ready
    objective_met = campaign.get("objective_status") == "ATTEINT"
    oos_net = _number(temporal_progress["oos_net_pnl_usd"])
    forward_net = _number(temporal_progress["forward_net_pnl_usd"])
    measured_negative = bool(
        closed > 0
        and temporal_progress["oos_valid"]
        and oos_net is not None
        and oos_net <= 0.0
    )
    forward_negative = bool(
        temporal_progress["forward_valid"]
        and forward_net is not None
        and forward_net <= 0.0
    )
    data_only = bool(
        (
            maker_schema_ready
            and not objective_met
            and not measured_negative
            and closed == 0
        )
        or (
            legacy_schema_ready
            and not objective_met
            and not measured_negative
            and closed == 0
            and candidate > 0
            and missing_sizes >= candidate
        )
    )
    state = (
        "PROVEN"
        if objective_met
        else "NEW_HYPOTHESIS_QUEUE_DATA_REQUIRED"
        if measured_negative and next_hypothesis["collection_actionable"]
        else (
            "HYPOTHESIS_KILLED_OOS_FORWARD"
            if forward_negative
            else "HYPOTHESIS_KILLED_OOS"
        )
        if measured_negative
        else "FUTURE_QUEUE_EVIDENCE_REQUIRED"
        if data_only and maker_schema_ready
        else "FUTURE_SIZED_BBO_REQUIRED"
        if data_only
        else "CONTROLLED_BLOCKER_REMAINS"
    )
    return {
        "family": "lead_lag",
        "evidence_state": state,
        "collection_actionable": bool(
            not objective_met
            and (not measured_negative or next_hypothesis["collection_actionable"])
        ),
        "software_pipeline_ready": schema_ready,
        "future_data_required_only": data_only,
        "objective_status": campaign.get("objective_status"),
        "objective_reasons": list(campaign.get("objective_reasons") or []),
        "freeze": _freeze(campaign),
        "progress": {
            "canonical_path": "MAKER_FIFO_QUEUE" if maker_schema_ready else "LEGACY_TAKER",
            "strong_shocks_seen": (
                _integer(maker_replay.get("strong_shocks_seen"))
                if maker_schema_ready
                else None
            ),
            "queue_proven_fills": (
                _integer(calibration.get("queue_proven_fills"))
                if maker_schema_ready
                else None
            ),
            "candidate_observations": candidate,
            "liquidatable_observations": liquidatable,
            "missing_top_sizes": missing_sizes,
            "purged_or_unassigned": _integer(diagnostics.get("purged_or_unassigned")),
            "closed_liquidatable_episodes": closed,
            "net_pnl_usd": _number(campaign.get("net_pnl_usd")),
            "profit_factor": _number(campaign.get("profit_factor")),
            **temporal_progress,
            "placebo_beaten": placebos.get("beaten") is True,
            "next_hypothesis_v3": next_hypothesis,
        },
        "required_collectors": [
            "bbo-collector",
            "allmids-collector",
            *(
                ["carnet-collector"]
                if maker_schema_ready or next_hypothesis["collection_actionable"]
                else []
            ),
        ],
        "required_artifacts": [
            "runtime/data/bbo_tape.jsonl",
            "runtime/data/bbo_shards/*.jsonl.gz",
            *(["runtime/data/carnet_venues.jsonl"] if maker_schema_ready else []),
        ],
        "exact_missing_evidence": (
            [
                "the frozen lead-lag rule is negative in valid purged OOS",
                "additional forward observations cannot repair its immutable OOS segment",
                "a materially new causal mechanism must be declared and frozen before evaluation",
                "positive purged OOS and true post-freeze forward remain mandatory",
            ]
            if measured_negative
            else next_hypothesis["exact_next_evidence"]
            if maker_schema_ready
            else [
                "at least 30 post-code shocks with observed bid_sz and ask_sz",
                "causal pre-signal, entry and exit BBO for each certified episode",
                "purged positive OOS, positive post-freeze forward, placebo beaten",
            ]
        )
        + ([] if maker_schema_ready else next_hypothesis["exact_next_evidence"]),
        "economic_prior_warning": (
            "maker evidence remains provisional until queue-proven TRAIN selection and a physical freeze"
            if maker_schema_ready
            else "legacy observations without top sizes are diagnostic only and cannot certify edge"
        ),
        "methodology_action": (
            "COLLECT_PREDECLARED_V3_QUEUE_EVIDENCE"
            if maker_schema_ready or next_hypothesis["collection_actionable"]
            else "KILL_CURRENT_FROZEN_HYPOTHESIS_OR_DECLARE_NEW_MECHANISM"
            if measured_negative
            else "CONTINUE_FROZEN_FORWARD_COLLECTION"
        ),
        "rerun_condition": (
            "do not promote by waiting: test only a new predeclared mechanism against the same ledger"
            if measured_negative
            else "new ETH strong shocks have multi-level L2 and public-trade queue evidence"
            if maker_schema_ready
            else "at least 30 new sized BBO shocks exist after the physical freeze boundary"
        ),
    }


def _cross_state(
    campaign: Mapping[str, Any],
    raw: Mapping[str, Any],
    collector_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    del collector_state
    verdict = _mapping(raw.get("verdict_realiste_16bps"))
    temporal = _mapping(raw.get("temporal_evidence"))
    temporal_progress = _temporal_progress(temporal)
    next_hypothesis = _next_hypothesis(raw)
    placebo = _mapping(temporal.get("placebos"))
    closed = _integer(verdict.get("positions_fermees"))
    schema_ready = (
        raw.get("schema_version") == "hypersmart.cross_venue_campaign.v2"
        and verdict.get("LIQUIDATABLE_NET") is True
        and verdict.get("all_positions_two_leg_closed") is True
    )
    objective_met = campaign.get("objective_status") == "ATTEINT"
    measured_negative = bool(
        closed > 0
        and temporal_progress["oos_valid"]
        and _number(temporal_progress["oos_net_pnl_usd"]) is not None
        and float(temporal_progress["oos_net_pnl_usd"]) <= 0.0
    )
    state = (
        "PROVEN"
        if objective_met
        else "NEW_HYPOTHESIS_ATOMIC_DATA_REQUIRED"
        if measured_negative and next_hypothesis["collection_actionable"]
        else "HYPOTHESIS_KILLED_OOS"
        if measured_negative
        else "FUTURE_POST_FREEZE_DATA_REQUIRED"
    )
    return {
        "family": "cross_venue_dislocation_v2",
        "evidence_state": state,
        # More observations of the same frozen, negative-OOS mechanism cannot
        # repair it. Collection resumes only after a materially new mechanism
        # is declared and frozen; shared collectors may still run for Copy/Lead.
        "collection_actionable": bool(
            not objective_met
            and (not measured_negative or next_hypothesis["collection_actionable"])
        ),
        "software_pipeline_ready": schema_ready,
        "future_data_required_only": bool(
            schema_ready and not objective_met and not measured_negative and closed > 0
        ),
        "objective_status": campaign.get("objective_status"),
        "objective_reasons": list(campaign.get("objective_reasons") or []),
        "freeze": _freeze(campaign),
        "progress": {
            "closed_atomic_two_leg_positions": closed,
            "net_pnl_usd": verdict.get("net_total_usd"),
            "profit_factor": verdict.get("profit_factor", verdict.get("pf")),
            **temporal_progress,
            "placebo_beaten": placebo.get("beaten") is True,
            "next_hypothesis_v3": next_hypothesis,
        },
        "required_collectors": ["carnet-collector", "venues-collector"],
        "required_artifacts": ["runtime/data/carnet_venues.jsonl"],
        "exact_missing_evidence": (
            [
                "the frozen v2 rule is negative OOS and loses to placebo",
                "a materially new mechanism must be declared and frozen before evaluation",
                "positive purged OOS and true post-freeze forward are still mandatory",
            ]
            if measured_negative
            else ["positive post-freeze forward and placebo-beating evidence"]
        ) + next_hypothesis["exact_next_evidence"],
        "methodology_action": (
            "COLLECT_PREDECLARED_V3_ATOMIC_EVIDENCE"
            if next_hypothesis["collection_actionable"]
            else "KILL_CURRENT_FROZEN_HYPOTHESIS_OR_DECLARE_NEW_MECHANISM"
            if measured_negative
            else "CONTINUE_FROZEN_FORWARD_COLLECTION"
        ),
        "rerun_condition": (
            "do not promote by waiting: test only a new predeclared mechanism against the same "
            "atomic two-leg ledger"
            if measured_negative
            else "new atomic four-side books exist after the physical freeze boundary"
        ),
    }


def build_collection_plan(
    campaigns: Iterable[Mapping[str, Any]],
    raw_reports: Mapping[str, Mapping[str, Any]],
    *,
    collector_state: Mapping[str, Any] | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Build one fail-closed, reproducible resume state."""

    by_family = {canonical_family(row.get("family")): row for row in campaigns}
    builders = {
        "copy_vault": _copy_state,
        "lead_lag": _lead_state,
        "cross_venue_dislocation_v2": _cross_state,
    }
    families = [
        builders[name](
            by_family.get(name, {}),
            _mapping(raw_reports.get(name)),
            collector_state,
        )
        for name in CANONICAL_FAMILIES
    ]
    required_collectors = sorted(
        {
            collector
            for row in families
            if row.get("proof_complete") is not True
            and row.get("collection_actionable") is True
            for collector in row["required_collectors"]
        }
    )
    goal_complete = all(row.get("proof_complete") is True for row in families)
    unmet = [row for row in families if row.get("proof_complete") is not True]
    collection_surface = _collection_surface(collector_state)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_ms": int(now_ms if now_ms is not None else time.time() * 1000),
        "paper_read_only": True,
        "real_execution": False,
        "collection_surface": collection_surface,
        "paper_observer_active": True,
        "cloud_revenue_simulation": False,
        "starting_capital_usd_per_family": STARTING_CAPITAL_USD,
        "target_net_usd_per_family": TARGET_NET_USD_PER_DAY,  # legacy display field
        "reference_target_net_usd_per_family": TARGET_NET_USD_PER_DAY,
        "target_is_gate": False,
        "current_campaign_proof_complete": goal_complete,
        "goal_complete": goal_complete,  # backwards-compatible alias; not a terminal research stop
        "all_software_pipelines_ready": all(
            row["software_pipeline_ready"] for row in families
        ),
        "safe_to_claim_future_data_required_only": bool(
            unmet and all(row["future_data_required_only"] for row in unmet)
        ),
        "required_collectors": required_collectors,
        "collector_state": dict(collector_state or {}),
        "families": families,
        "rerun_command": (
            "portable_runtime\\python\\python.exe "
            "tools\\run_economic_objective_campaigns.py"
        ),
        "promotion_rule": (
            "positive causal net after all required costs, positive purged OOS, positive true "
            "post-freeze forward, liquidatable evidence and placebo beaten; historical +5 USD/day "
            "reference only, never a gate"
        ),
    }


def render_collection_plan(plan: Mapping[str, Any]) -> str:
    lines = [
        "# Reprise des campagnes economiques",
        "",
        f"- Preuve economique de la campagne courante complete : **{plan.get('current_campaign_proof_complete')}**",
        f"- Logiciels de preuve prets : **{plan.get('all_software_pipelines_ready')}**",
        "- Seules des donnees futures manquent : "
        f"**{plan.get('safe_to_claim_future_data_required_only')}**",
        "- Mode : PAPER / READ-ONLY ; execution reelle : false",
        f"- Surface de collecte : **{plan.get('collection_surface')}**",
        f"- Observateur paper actif : **{plan.get('paper_observer_active')}**",
        f"- Simulation de revenus cloud : **{plan.get('cloud_revenue_simulation')}**",
        "",
    ]
    for row in plan.get("families") or []:
        progress = row.get("progress") or {}
        lines.extend(
            [
                f"## {row.get('family')}",
                "",
                f"- Verdict objectif : **{row.get('objective_status')}**",
                f"- Etat de preuve : **{row.get('evidence_state')}**",
                f"- Pipeline logiciel pret : **{row.get('software_pipeline_ready')}**",
                f"- Donnees futures uniquement : **{row.get('future_data_required_only')}**",
                f"- Collecte encore actionnable : **{row.get('collection_actionable')}**",
                f"- Action methodologique : **{row.get('methodology_action')}**",
                f"- Progression : `{json.dumps(progress, ensure_ascii=False, sort_keys=True)}`",
                "- Manque exact : " + "; ".join(row.get("exact_missing_evidence") or []),
                f"- Condition de relance : {row.get('rerun_condition')}",
                "",
            ]
        )
    lines.extend(
        [
            "## Collecte",
            "",
            "Collecteurs requis : " + ", ".join(plan.get("required_collectors") or []),
            "",
            "Commande : `" + str(plan.get("rerun_command")) + "`",
            "",
        ]
    )
    return "\n".join(lines)


def write_collection_plan(root: str | Path, plan: Mapping[str, Any]) -> tuple[Path, Path]:
    project_root = Path(root).resolve()
    target = project_root / REPORT_DIR / STATE_FILENAME
    report = project_root / REPORT_DIR / REPORT_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    for path, content in (
        (target, json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True) + "\n"),
        (report, render_collection_plan(plan)),
    ):
        temporary = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    return target, report


__all__ = [
    "REPORT_FILENAME",
    "SCHEMA_VERSION",
    "STATE_FILENAME",
    "build_collection_plan",
    "render_collection_plan",
    "write_collection_plan",
]
