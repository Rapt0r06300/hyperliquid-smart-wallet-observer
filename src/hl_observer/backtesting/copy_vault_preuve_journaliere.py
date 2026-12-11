"""Preuve journaliere d un candidat gele : construction, LCB, moyenne de jours actifs.

EXTRAIT DE copy_vault_local_lab.py LE 21/11/2026. Ce fichier etait a 5 124 lignes pour un
plafond historique de 5 009 : je l avais moi-meme fait grossir de ~115 lignes la veille en
y ajoutant la comparaison de segments. L invariant #13 du depot refuse exactement cela, et
sa regle est d EXTRAIRE, jamais de relever le plafond -- le plafond est donc BAISSE a la
taille reelle apres extraction, ce qui rend le gain definitif.

POURQUOI CES NEUF-LA. Elles forment une seule etape du pipeline : geler un candidat et
porter la preuve journaliere qui l accompagne. _candidate batit l enregistrement ;
_daily_lcb et _daily_lcb_rank en tirent la borne inferieure de confiance ;
_train_active_day_mean la moyenne des jours actifs ; _daily_exact_values valide les jours
decimaux canoniques avant le classement de campagne ; _pnl_uplift_freeze_count le nombre
de gels ; _latest_daily, _daily_du_segment et _segment_commun_le_plus_profond comparent
deux cotes sur le segment commun le plus profond (sans quoi on comparait des periodes
differentes). record_frozen_candidate, qui reste dans le module d origine, les consomme.

AUCUN CYCLE POSSIBLE : mesure avant de deplacer, ces neuf fonctions ne dependent d aucun
nom interne du module d origine (la seule dependance, _segment_commun_le_plus_profond vers
_daily_du_segment, part elle aussi). La dependance ne va donc que dans un sens.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from hl_observer.backtesting.leader_quality_signal import SEUIL_LEADER_OFF_USD
from hl_observer.backtesting.train_statistics import summarize_daily_values
from hl_observer.contrat_paper import PAPER_EQUITY_USD, PAPER_LEVERAGE
from hl_observer.economics.numeric import decimal_difference, decimal_sum, decimal_value
from hl_observer.simulation.economic_freeze_registry import parameter_hash


def _candidate(
    params: dict[str, Any], bounds: Mapping[str, Any], frozen_at_ms: int,
    candidate_id: str, trial_count: int,
) -> dict[str, Any]:
    parameters = {
        "protocol": "copy_v21_entry_capacity_daily_lock_v1",
        "training_selection_eligible": True,
        "paper_read_only": True,
        "real_execution": False,
        "minimum_leader_fill_notional_usd": params["minimum_leader_fill_notional_usd"],
        "signed_depth_imbalance_minimum": params["signed_depth_imbalance_minimum"],
        "core_notional_usd": params["core_notional_usd"],
        "probe_notional_usd": params["probe_notional_usd"],
        "daily_profit_lock_usd": params["daily_profit_lock_usd"],
        "daily_loss_cap_usd": params["daily_loss_cap_usd"],
        "vol_target_move_frac": params["vol_target_move_frac"],
        "stop_loss_bps": params["stop_loss_bps"],
        "take_profit_bps": params["take_profit_bps"],
        "horizon_ms": params["horizon_ms"],
        "vault_daily_limit": params["vault_daily_limit"],
        "coin_daily_limit": params["coin_daily_limit"],
        "max_open_positions": params["max_open_positions"],
        # défaut 1_000_000 (= sans filtre) pour les candidats gelés d'AVANT cette dimension.
        "overshoot_seuil_bps": params.get("overshoot_seuil_bps", 1_000_000.0),
        # #6 — concentration cherchable. Défauts = constantes gelées (0.65/0.60/0.60) ->
        # les candidats d'AVANT cette dimension reproduisent v21 à l'identique.
        "max_coin_trade_share": params.get("max_coin_trade_share", 0.65),
        "max_vault_trade_share": params.get("max_vault_trade_share", 0.60),
        "max_top_positive_share": params.get("max_top_positive_share", 0.60),
        # #3 — levier cherchable. Défaut 1.0 (= v21 pur) pour les candidats d'AVANT ;
        # le cliquet peut prouver une stratégie au levier du moteur (10x) -> preuve = déploiement.
        "paper_leverage": params.get("paper_leverage", 1.0),
        # #5 — fenêtre causale (lag L2) cherchable. Défaut 30_000 ms (= v21 pur) ; un lag
        # plus large admet un carnet de référence plus ancien (toujours causal) quand le L2
        # frais manque -> moins de fills jetés, sans fuite look-ahead.
        "reference_lag_ms": params.get("reference_lag_ms", 30_000),
        # #10 — sélection des leaders cherchable. Défaut OFF (= copie tous les leaders, v21
        # pur) ; un seuil > OFF ne copie qu'un leader au track-record causal (closedPnl cumulé
        # <= signal) prouvé >= seuil. Signal causal, gelable.
        "leader_min_prior_closed_pnl_usd": params.get(
            "leader_min_prior_closed_pnl_usd", SEUIL_LEADER_OFF_USD
        ),
        "bonferroni_trial_count": max(1, int(trial_count)),
        "bounds": dict(bounds),
    }
    return {"freeze": {
        "schema_version": "hypersmart.economic_parameter_freeze.v1",
        "campaign_id": candidate_id,
        "family": "copy_vault",
        "frozen_at_ms": frozen_at_ms,
        "selected_before_final_evaluation": True,
        "parameters": parameters,
        "parameters_sha256": parameter_hash(parameters),
    }}

def _daily_lcb(daily_values: object, trial_count: int) -> dict[str, Any]:
    if not isinstance(daily_values, (list, tuple)):
        return summarize_daily_values((), trial_count=trial_count)
    return summarize_daily_values(daily_values, trial_count=trial_count)


def _daily_exact_values(statistics: object) -> list[str] | None:
    """Return only a complete canonical Decimal series; never rank float fallbacks."""
    if not isinstance(statistics, Mapping):
        return None
    values = statistics.get("daily_net_pnl_usd_exact_decimal")
    distinct_days = statistics.get("distinct_days")
    if (
        not isinstance(values, list)
        or type(distinct_days) is not int
        or distinct_days != len(values)
    ):
        return None
    parsed = [decimal_value(value) if isinstance(value, str) else None for value in values]
    if any(value is None or not value.is_finite() for value in parsed):
        return None
    return [format(value, "f") for value in parsed]


def _daily_lcb_rank(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Adapt the active-day score and error bound to the shared rank guard."""
    return {
        "total_lcb_usd_exact_decimal": summary.get(
            "daily_mean_lcb_usd_exact_decimal"
        ),
        "total_lcb_numeric_error_bound_usd_exact_decimal": summary.get(
            "daily_mean_lcb_numeric_error_bound_usd_exact_decimal"
        ),
    }

def _train_active_day_mean(train: object) -> Decimal | None:
    if not isinstance(train, Mapping):
        return None
    statistics = train.get("statistics")
    statistics = statistics if isinstance(statistics, Mapping) else {}
    exact_values = statistics.get("daily_net_pnl_usd_exact_decimal")
    distinct_days = statistics.get("distinct_days")
    if "daily_net_pnl_usd_exact_decimal" in statistics:
        if (
            not isinstance(exact_values, list)
            or not exact_values
            or type(distinct_days) is not int
            or distinct_days != len(exact_values)
        ):
            return None
        values = [decimal_value(value) for value in exact_values]
        if not all(value is not None for value in values):
            return None
        total = decimal_sum(values)
        if total is None:
            return None
        return total / Decimal(len(values))
    mean = train.get("active_day_mean_net_pnl_usd")
    if mean is None:
        mean = statistics.get("mean_net_pnl_usd_per_active_day")
    return decimal_value(mean)

def _pnl_uplift_freeze_count(rows: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        (
            row.get("train_pnl_improved_vs_baseline") is True
            or row.get("new_train_pnl_high") is True
        )
        and isinstance(row.get("frozen_record"), Mapping)
        for row in rows
    )

def _latest_daily(source: Mapping[str, Any]) -> tuple[str | None, float | None]:
    for segment in ("forward", "oos", "validation", "train"):
        row = source.get(segment)
        if not isinstance(row, Mapping):
            continue
        measured = row.get("daily_mean_net_pnl_usd")
        if measured is not None:
            try:
                value = float(measured)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value):
                return segment, value
    return None, None

def _daily_du_segment(source: Mapping[str, Any], segment: str) -> float | None:
    """Le PnL journalier net d un segment donne, ou None s il est absent/non fini."""
    row = source.get(segment)
    if not isinstance(row, Mapping):
        return None
    measured = row.get("daily_mean_net_pnl_usd")
    if measured is None:
        return None
    try:
        value = float(measured)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None

def _segment_commun_le_plus_profond(
    baseline: Mapping[str, Any], candidat: Mapping[str, Any],
) -> tuple[str | None, float | None, float | None]:
    """Le segment le plus profond MESURE DES DEUX COTES, et ses deux chiffres.

    LE DEFAUT CORRIGE (20/11/2026). La comparaison prenait le segment le plus profond
    de CHAQUE cote, independamment : un candidat evalue jusqu au `forward` face a une
    baseline arretee a `validation` etait declare NON COMPARABLE, alors que les deux
    portaient un chiffre de `validation` parfaitement comparable. Pire, le recu
    publiait alors deux montants issus de segments DIFFERENTS. On compare desormais
    sur le plus profond segment commun -- jamais des pommes et des poires, et jamais
    un refus de comparer quand il y a de quoi comparer.
    """
    for segment in ("forward", "oos", "validation", "train"):
        valeur_baseline = _daily_du_segment(baseline, segment)
        valeur_candidat = _daily_du_segment(candidat, segment)
        if valeur_baseline is not None and valeur_candidat is not None:
            return segment, valeur_baseline, valeur_candidat
    return None, None, None


def _paired_daily_comparison_receipt(
    baseline: Mapping[str, Any], candidat: Mapping[str, Any], *, root: Any = None,
) -> dict[str, Any]:
    """Compare exact UTC-day PnL only under one shared, explicit model contract.

    Segment labels and aggregate means alone do not identify a paired experiment.
    The caller must bind both results to the same dataset, source/cost/execution
    code, paper contract, window, trial count, and complete UTC-day index.
    TRAIN comparisons are explicitly exploratory and can never promote a champion.
    """
    missing = {
        "schema_version": "hypersmart.copy_vault_paired_daily_comparison.v1",
        "status": "UNMEASURABLE",
        "reason": "MATCHED_COMPARISON_CONTRACT_MISSING",
        "promotion_eligible": False,
        "paper_read_only": True,
        "real_execution": False,
    }
    if not isinstance(baseline, Mapping) or not isinstance(candidat, Mapping):
        return {**missing, "reason": "COMPARISON_INPUT_INVALID"}
    baseline_contracts = baseline.get("comparison_contracts")
    candidate_contracts = candidat.get("comparison_contracts")
    if not isinstance(baseline_contracts, Mapping) or not isinstance(
        candidate_contracts, Mapping
    ):
        return missing

    mismatch_reason = "MATCHED_COMPARISON_CONTRACT_MISSING"
    for segment_name in ("forward", "oos", "validation", "train"):
        baseline_contract = baseline_contracts.get(segment_name)
        candidate_contract = candidate_contracts.get(segment_name)
        if not isinstance(baseline_contract, Mapping) or not isinstance(
            candidate_contract, Mapping
        ):
            continue
        if dict(baseline_contract) != dict(candidate_contract):
            mismatch_reason = "MATCHED_COMPARISON_CONTRACT_MISMATCH"
            continue
        contract = dict(candidate_contract)
        if (
            contract.get("schema_version")
            != "hypersmart.copy_vault_paired_daily_contract.v1"
            or contract.get("segment") != segment_name
            or contract.get("promotion_eligible") is not False
        ):
            mismatch_reason = "MATCHED_COMPARISON_CONTRACT_INVALID"
            continue
        hash_fields = (
            "dataset_identity_sha256",
            "engine_source_sha256",
            "cost_model_sha256",
            "execution_model_sha256",
            "calendar_day_starts_ms_sha256",
        )
        if any(
            not isinstance(contract.get(field), str)
            or len(contract[field]) != 64
            or any(char not in "0123456789abcdef" for char in contract[field])
            for field in hash_fields
        ):
            mismatch_reason = "MATCHED_COMPARISON_IDENTITY_INVALID"
            continue
        if (
            decimal_value(contract.get("paper_capital_usd"))
            != decimal_value(PAPER_EQUITY_USD)
            or decimal_value(contract.get("paper_leverage"))
            != decimal_value(PAPER_LEVERAGE)
        ):
            mismatch_reason = "MATCHED_COMPARISON_PAPER_CONTRACT_MISMATCH"
            continue
        trial_count = contract.get("trial_count")
        start_ms = contract.get("window_start_ms")
        end_ms = contract.get("window_end_ms")
        if (
            type(trial_count) is not int
            or trial_count < 1
            or type(start_ms) is not int
            or type(end_ms) is not int
            or start_ms < 0
            or end_ms <= start_ms
        ):
            mismatch_reason = "MATCHED_COMPARISON_WINDOW_INVALID"
            continue

        baseline_segment = baseline.get(segment_name)
        candidate_segment = candidat.get(segment_name)
        if not isinstance(baseline_segment, Mapping) or not isinstance(
            candidate_segment, Mapping
        ):
            mismatch_reason = "MATCHED_COMPARISON_SEGMENT_MISSING"
            continue
        if any(
            row.get("start_ms") != start_ms or row.get("end_ms") != end_ms
            for row in (baseline_segment, candidate_segment)
        ):
            mismatch_reason = "MATCHED_COMPARISON_WINDOW_MISMATCH"
            continue
        if any(
            row.get("eligible") is not True
            or row.get("economic_valuation_status") != "MEASURED_OR_NO_SETTLEMENT"
            or row.get("paper_read_only") is not True
            or row.get("real_execution") is not False
            for row in (baseline_segment, candidate_segment)
        ):
            mismatch_reason = "MATCHED_COMPARISON_ECONOMIC_GATES_INVALID"
            continue
        if any(
            not isinstance(row.get("funding_receipt"), Mapping)
            or row["funding_receipt"].get("status")
            not in {"MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "MEASURED"}
            for row in (baseline_segment, candidate_segment)
        ):
            mismatch_reason = "MATCHED_COMPARISON_FUNDING_UNMEASURABLE"
            continue
        if segment_name != "train" and any(
            row.get("heldout_evaluated") is not True
            or row.get("retuned_on_heldout") is not False
            for row in (baseline_segment, candidate_segment)
        ):
            mismatch_reason = "MATCHED_COMPARISON_HELDOUT_INVALID"
            continue
        if segment_name == "forward":
            from hl_observer.backtesting.copy_vault_live_forward_receipt import (
                verify_direct_live_paper_receipt,
            )
            if not verify_direct_live_paper_receipt(candidat, root=root):
                mismatch_reason = "MATCHED_COMPARISON_FORWARD_NOT_AUTHENTICATED"
                continue
        strategy_hashes = (
            baseline.get("comparison_strategy_parameters_sha256"),
            candidat.get("comparison_strategy_parameters_sha256"),
        )
        candidate_selection = candidat.get("selected_candidate")
        candidate_freeze = (
            candidate_selection.get("freeze")
            if isinstance(candidate_selection, Mapping) else None
        )
        baseline_parameters = baseline.get("comparison_strategy_parameters")
        candidate_parameters = candidat.get("comparison_strategy_parameters")
        strategy_identity_valid = (
            not any(
                not isinstance(value, str)
                or len(value) != 64
                or any(char not in "0123456789abcdef" for char in value)
                for value in strategy_hashes
            )
            and isinstance(baseline_parameters, Mapping)
            and isinstance(candidate_parameters, Mapping)
            and isinstance(candidate_freeze, Mapping)
            and isinstance(candidate_freeze.get("parameters"), Mapping)
        )
        if strategy_identity_valid:
            try:
                strategy_identity_valid = (
                    dict(candidate_parameters) == dict(candidate_freeze["parameters"])
                    and parameter_hash(dict(baseline_parameters)) == strategy_hashes[0]
                    and parameter_hash(dict(candidate_parameters)) == strategy_hashes[1]
                    and candidate_freeze.get("parameters_sha256") == strategy_hashes[1]
                )
            except (TypeError, ValueError, OverflowError):
                strategy_identity_valid = False
        if not strategy_identity_valid:
            mismatch_reason = "MATCHED_COMPARISON_STRATEGY_IDENTITY_INVALID"
            continue

        baseline_stats = baseline_segment.get("calendar_day_statistics")
        candidate_stats = candidate_segment.get("calendar_day_statistics")
        if not isinstance(baseline_stats, Mapping) or not isinstance(
            candidate_stats, Mapping
        ):
            mismatch_reason = "MATCHED_COMPARISON_DAILY_STATISTICS_MISSING"
            continue
        if (
            baseline_stats.get("status") != "MEASURABLE"
            or candidate_stats.get("status") != "MEASURABLE"
        ):
            mismatch_reason = "MATCHED_COMPARISON_DAILY_STATISTICS_UNMEASURABLE"
            continue
        baseline_days = baseline_stats.get("calendar_day_starts_ms")
        candidate_days = candidate_stats.get("calendar_day_starts_ms")
        baseline_values = baseline_stats.get("calendar_day_net_pnl_usd_exact_decimal")
        candidate_values = candidate_stats.get("calendar_day_net_pnl_usd_exact_decimal")
        if (
            not isinstance(baseline_days, list)
            or not baseline_days
            or baseline_days != candidate_days
            or contract.get("calendar_day_starts_ms_sha256")
            != _canonical_json_sha256(baseline_days)
            or type(baseline_stats.get("calendar_day_count")) is not int
            or baseline_stats["calendar_day_count"] != len(baseline_days)
            or type(candidate_stats.get("calendar_day_count")) is not int
            or candidate_stats["calendar_day_count"] != len(candidate_days)
            or not isinstance(baseline_values, list)
            or not isinstance(candidate_values, list)
            or len(baseline_values) != len(baseline_days)
            or len(candidate_values) != len(candidate_days)
        ):
            mismatch_reason = "MATCHED_COMPARISON_DAY_INDEX_MISMATCH"
            continue
        day_ms = 86_400_000
        first_full_day_ms = ((start_ms + day_ms - 1) // day_ms) * day_ms
        expected_full_days = list(
            range(first_full_day_ms, end_ms - day_ms + 1, day_ms)
        )
        if (
            not expected_full_days
            or baseline_days != expected_full_days
            or any(
                type(day) is not int or day < 0 or day % day_ms != 0
                for day in baseline_days
            )
            or baseline_days != sorted(set(baseline_days))
            or any(
                current - previous != day_ms
                for previous, current in zip(
                    baseline_days, baseline_days[1:], strict=False
                )
            )
            or any(day < start_ms or day + day_ms > end_ms for day in baseline_days)
        ):
            mismatch_reason = "MATCHED_COMPARISON_DAY_COVERAGE_INVALID"
            continue
        if any(
            not isinstance(value, str)
            or decimal_value(value) is None
            or not decimal_value(value).is_finite()
            for value in (*baseline_values, *candidate_values)
        ):
            mismatch_reason = "MATCHED_COMPARISON_DAILY_VALUE_INVALID"
            continue

        baseline_decimals = [decimal_value(value) for value in baseline_values]
        candidate_decimals = [decimal_value(value) for value in candidate_values]
        differences = [
            decimal_difference(candidate_value, baseline_value)
            for baseline_value, candidate_value in zip(
                baseline_decimals, candidate_decimals, strict=True
            )
        ]
        baseline_total = decimal_sum(baseline_decimals)
        candidate_total = decimal_sum(candidate_decimals)
        difference_total = decimal_sum(differences)
        if (
            baseline_total is None
            or candidate_total is None
            or difference_total is None
            or any(value is None for value in differences)
        ):
            mismatch_reason = "MATCHED_COMPARISON_AGGREGATE_INVALID"
            continue
        baseline_mean = baseline_total / Decimal(len(baseline_days))
        candidate_mean = candidate_total / Decimal(len(candidate_days))
        mean_difference = difference_total / Decimal(len(baseline_days))
        try:
            lcb_summary = summarize_daily_values(
                [float(value) for value in differences], trial_count=trial_count
            )
        except (TypeError, ValueError, OverflowError):
            mismatch_reason = "MATCHED_COMPARISON_STATISTICS_INVALID"
            continue
        lcb = decimal_value(lcb_summary.get("daily_mean_lcb_usd_exact_decimal"))
        return {
            "schema_version": "hypersmart.copy_vault_paired_daily_comparison.v1",
            "status": (
                "PAIRED_TRAIN_EXPLORATORY"
                if segment_name == "train"
                else "PAIRED_HELDOUT"
            ),
            "reason": None,
            "segment": segment_name,
            "paired_day_count": len(baseline_days),
            "trial_count": trial_count,
            "baseline_daily_mean_net_pnl_usd_exact_decimal": format(
                baseline_mean, "f"
            ),
            "candidate_daily_mean_net_pnl_usd_exact_decimal": format(
                candidate_mean, "f"
            ),
            "reported_candidate_net_positive_vs_cash": candidate_mean > 0,
            "reported_candidate_outperforms_baseline": mean_difference > 0,
            "economic_interpretation": "DIAGNOSTIC_ONLY_NOT_PROOF",
            "daily_mean_improvement_usd_exact_decimal": format(
                mean_difference, "f"
            ),
            "daily_mean_improvement_lcb_usd_exact_decimal": (
                format(lcb, "f") if lcb is not None else None
            ),
            "baseline_strategy_parameters_sha256": baseline.get(
                "comparison_strategy_parameters_sha256"
            ),
            "candidate_strategy_parameters_sha256": candidat.get(
                "comparison_strategy_parameters_sha256"
            ),
            "comparison_contract_sha256": _canonical_json_sha256(contract),
            "same_dataset_costs_execution_and_window": True,
            "paper_capital_usd": contract["paper_capital_usd"],
            "paper_leverage": contract["paper_leverage"],
            # Observation v2 can authenticate decisions, not the paired
            # series of settled net daily PnL. Preserve the comparison as a
            # diagnostic without lending it an economic promotion claim.
            "promotion_eligible": False,
            "promotion_block_reason": (
                "PAPER_FORWARD_SETTLED_PNL_NOT_BOUND_TO_RECEIPT"
                if segment_name == "forward"
                else "AUTHENTICATED_FROZEN_FORWARD_RECEIPT_REQUIRED"
            ),
            "paper_read_only": True,
            "real_execution": False,
        }
    return {**missing, "reason": mismatch_reason}


def _canonical_json_sha256(value: object) -> str:
    import hashlib
    import json

    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
