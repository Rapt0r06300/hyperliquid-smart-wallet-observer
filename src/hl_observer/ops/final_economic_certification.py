from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hl_observer.collection.forward_poll_fills import is_local_forward_source
from hl_observer.economics.numeric import (
    USD_RECONCILIATION_ABS_TOLERANCE,
    decimal_difference,
    decimal_sum,
    decimal_value,
)
from hl_observer.economics.proof_binding import audit_economic_contract_receipt
from hl_observer.simulation.economic_objective import (
    CANONICAL_FAMILIES,
    TARGET_NET_USD,
    canonical_family,
    evaluate_objective,
)
from hl_observer.simulation.economic_proof_identity import (
    audit_family_event_sets,
    canonical_trade_event,
    proof_events,
)
from hl_observer.simulation.vnext_promotion_protocol import validate_certification_entry
from hl_observer.strategies.active_scope import strategy_can_materialize

SCHEMA = "hypersmart.final_economic_certification.v2"
#: Raisons liées au seul repère chiffré historique : rapportées, jamais bloquantes (spec canonique).
_REFERENCE_ONLY_REASONS = frozenset({"TARGET_NET_USD_NOT_REACHED", "DAILY_NET_TARGET_NOT_REACHED"})
CAMPAIGN_DIR = Path("runtime") / "reports" / "economic_campaigns"
RAW_DIR = CAMPAIGN_DIR / "raw"


def _load_object(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def _number(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _sample_count(segment: object) -> int:
    if not isinstance(segment, Mapping):
        return 0
    value = segment.get("sample_count")
    return value if type(value) is int and value >= 0 else 0


def _exact_timestamp(value: object) -> int | None:
    return value if type(value) is int and value > 0 else None


def _segment_label(row: Mapping[str, Any]) -> str:
    return str(row.get("walk_forward_segment") or row.get("segment") or "").strip().lower()


def _reconciles(left: object, right: object) -> bool:
    difference = decimal_difference(left, right)
    return difference is not None and difference.copy_abs() <= USD_RECONCILIATION_ABS_TOLERANCE


def _trade_id_digest(trade_ids: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(set(trade_ids))).encode("utf-8")).hexdigest()


def _raw_campaign_proof_audit(
    expected_family: str,
    payload: Mapping[str, Any],
    raw: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Bind final economic aggregates to the exact raw OOS/forward rows."""
    reasons: list[str] = []
    if not isinstance(raw, Mapping):
        return {"complete": False, "reasons": ["RAW_PROOF_MISSING"], "segments": {}}

    freeze = payload.get("parameter_freeze")
    freeze = freeze if isinstance(freeze, Mapping) else {}
    datasets = payload.get("dataset_provenance")
    datasets = datasets if isinstance(datasets, Mapping) else {}
    expected_identity = {
        "family": expected_family,
        "campaign_id": freeze.get("campaign_id"),
        "dataset_fingerprint": datasets.get("dataset_fingerprint"),
        "parameters_sha256": freeze.get("parameters_sha256"),
        "assumption_snapshot_hash": payload.get("assumption_snapshot_hash"),
    }
    for field, expected_value in expected_identity.items():
        if not isinstance(expected_value, str) or not expected_value:
            reasons.append(f"CAMPAIGN_IDENTITY_MISSING:{field}")
        elif raw.get(field) != expected_value:
            reasons.append(f"RAW_CAMPAIGN_IDENTITY_MISMATCH:{field}")

    nested_dataset = raw.get("dataset_provenance")
    if not isinstance(nested_dataset, Mapping) or (
        nested_dataset.get("dataset_fingerprint")
        != expected_identity["dataset_fingerprint"]
    ):
        reasons.append("RAW_DATASET_PROVENANCE_MISMATCH")

    parameters = raw.get("params")
    if not isinstance(parameters, Mapping):
        reasons.append("RAW_PARAMETERS_MISSING")
    else:
        try:
            parameter_digest = hashlib.sha256(
                json.dumps(
                    dict(parameters),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            ).hexdigest()
        except (TypeError, ValueError, OverflowError):
            parameter_digest = None
        if parameter_digest != expected_identity["parameters_sha256"]:
            reasons.append("RAW_PARAMETERS_SHA256_MISMATCH")

    source = raw.get("trades")
    if expected_family == "lead_lag":
        executable = raw.get("executable_campaign")
        source = executable.get("trades") if isinstance(executable, Mapping) else None
    if not isinstance(source, list):
        return {
            "complete": False,
            "reasons": list(dict.fromkeys([*reasons, "RAW_TRADE_ROWS_MISSING"])),
            "segments": {},
        }

    malformed_rows = sum(not isinstance(row, Mapping) for row in source)
    if malformed_rows:
        reasons.append("RAW_TRADE_ROW_MALFORMED")
    trades = [row for row in source if isinstance(row, Mapping)]
    unknown_segments = 0
    known_segments = {"train", "validation", "oos", "forward"}
    grouped: dict[str, list[Mapping[str, Any]]] = {"oos": [], "forward": []}
    for trade in trades:
        label = _segment_label(trade)
        if label not in known_segments:
            unknown_segments += 1
        elif label in grouped:
            grouped[label].append(trade)
    if unknown_segments:
        reasons.append("RAW_TRADE_SEGMENT_UNKNOWN")

    promotion = payload.get("vnext_promotion")
    windows = promotion.get("temporal_windows") if isinstance(promotion, Mapping) else None
    frozen_at_ms = _exact_timestamp(freeze.get("frozen_at_ms"))
    results: dict[str, dict[str, Any]] = {}
    econ_fields = (
        "gross_pnl_usd",
        "fees_usd",
        "spread_cost_usd",
        "slippage_cost_usd",
        "latency_cost_usd",
        "funding_pnl_usd",
        "net_pnl_usd",
        "net_after_carry_usd",
    )
    proof_net_after_carry_values: list[Any] = []

    for segment_name in ("oos", "forward"):
        aggregate = payload.get(segment_name)
        aggregate = aggregate if isinstance(aggregate, Mapping) else {}
        segment_rows = grouped[segment_name]
        expected_count = _sample_count(aggregate)
        ids: list[str] = []
        totals: dict[str, list[Any]] = {field: [] for field in econ_fields}
        window = windows.get(segment_name) if isinstance(windows, Mapping) else None
        if not isinstance(window, Mapping):
            reasons.append(f"{segment_name.upper()}_FROZEN_WINDOW_MISSING")
            start_ms = end_ms = observed_through_ms = None
            execution_buffer_ms = None
        else:
            start_ms = window.get("start_ms")
            end_ms = window.get("end_ms")
            observed_through_ms = window.get("observed_through_ms")
            execution_buffer_ms = window.get("execution_buffer_ms")
            if (
                type(start_ms) is not int
                or type(end_ms) is not int
                or start_ms >= end_ms
                or type(observed_through_ms) is not int
                or type(execution_buffer_ms) is not int
                or execution_buffer_ms < 0
            ):
                reasons.append(f"{segment_name.upper()}_WINDOW_COVERAGE_INVALID")
                start_ms = end_ms = observed_through_ms = None
                execution_buffer_ms = None

        for trade in segment_rows:
            trade_id = trade.get("trade_id")
            if not isinstance(trade_id, str) or not trade_id.strip():
                reasons.append(f"{segment_name.upper()}_TRADE_ID_MISSING")
            else:
                ids.append(trade_id.strip())
            if canonical_trade_event(trade) is None:
                reasons.append(f"{segment_name.upper()}_TRADE_IDENTITY_INVALID")

            raw_decision = trade.get("source_decision_ts_ms")
            signal = trade.get("signal_ts_ms")
            if raw_decision is not None and signal is not None and (
                type(raw_decision) is not int or type(signal) is not int or raw_decision != signal
            ):
                reasons.append(f"{segment_name.upper()}_DECISION_TIME_CONFLICT")
            decision_ms = _exact_timestamp(
                raw_decision if raw_decision is not None else signal
            )
            entry_ms = _exact_timestamp(trade.get("entry_ts_ms"))
            exit_ms = _exact_timestamp(trade.get("exit_ts_ms"))
            if decision_ms is None or entry_ms is None or exit_ms is None:
                reasons.append(f"{segment_name.upper()}_TRADE_TIME_MISSING")
            elif (
                decision_ms > entry_ms
                or entry_ms >= exit_ms
                or start_ms is None
                or end_ms is None
                or observed_through_ms is None
                or execution_buffer_ms is None
                or not (start_ms <= decision_ms < end_ms)
                or not (start_ms <= entry_ms < end_ms)
                or exit_ms > end_ms + execution_buffer_ms
                or exit_ms > observed_through_ms
                or (frozen_at_ms is not None and decision_ms <= frozen_at_ms)
            ):
                reasons.append(f"{segment_name.upper()}_TRADE_OUTSIDE_FROZEN_WINDOW")
            if segment_name == "forward" and not (
                trade.get("causal_forward_eligible") is True
                and trade.get("signal_time_basis") == "LOCAL_RECEIPT"
                and is_local_forward_source(trade.get("signal_source"))
                and decision_ms is not None
                and trade.get("source_decision_ts_ms") == decision_ms
            ):
                reasons.append("FORWARD_DECISION_NOT_OBSERVED_LIVE")

            for key in ("quantity", "notional_usd", "entry_price", "exit_price"):
                number = decimal_value(trade.get(key))
                if number is None or number <= 0:
                    reasons.append(f"{segment_name.upper()}_TRADE_{key.upper()}_INVALID")
            quantity = decimal_value(trade.get("quantity"))
            notional = decimal_value(trade.get("notional_usd"))
            entry_price = decimal_value(trade.get("entry_price"))
            if quantity is not None and notional is not None and entry_price is not None:
                implied_notional = quantity * entry_price
                if not _reconciles(notional, implied_notional):
                    reasons.append(f"{segment_name.upper()}_TRADE_NOTIONAL_RECONCILIATION_FAILED")

            gross = decimal_value(trade.get("gross_pnl_usd"))
            costs = {
                key: decimal_value(trade.get(key))
                for key in (
                    "fees_usd",
                    "spread_cost_usd",
                    "slippage_cost_usd",
                    "latency_cost_usd",
                )
            }
            net = decimal_value(trade.get("net_pnl_usd"))
            if gross is None or net is None or any(value is None for value in costs.values()):
                reasons.append(f"{segment_name.upper()}_TRADE_ECONOMICS_MISSING")
                continue
            if any(value < 0 for value in costs.values() if value is not None):
                reasons.append(f"{segment_name.upper()}_TRADE_NEGATIVE_COST")
            expected_net = decimal_sum(
                (gross, *(value.copy_negate() for value in costs.values() if value is not None))
            )
            if expected_net is None or not _reconciles(net, expected_net):
                reasons.append(f"{segment_name.upper()}_TRADE_NET_RECONCILIATION_FAILED")

            carry_status = trade.get("carry_status")
            carry = decimal_value(trade.get("carry_pnl_usd"))
            carry_exact = decimal_value(trade.get("carry_pnl_usd_exact_decimal"))
            net_after_carry = decimal_value(trade.get("net_after_carry_usd_exact_decimal"))
            if net_after_carry is None:
                net_after_carry = decimal_value(trade.get("net_after_carry_usd"))
            crossings = trade.get("settlement_crossing_count")
            if (
                carry_status == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
                and carry == 0
                and carry_exact == 0
                and type(crossings) is int
                and crossings == 0
            ):
                pass
            elif carry_status == "MEASURED":
                if (
                    carry is None
                    or carry_exact is None
                    or not _reconciles(carry, carry_exact)
                    or type(crossings) is not int
                    or crossings <= 0
                    or not trade.get("carry_provenance")
                ):
                    reasons.append(f"{segment_name.upper()}_FUNDING_RECONCILIATION_FAILED")
            else:
                reasons.append(f"{segment_name.upper()}_FUNDING_UNMEASURED")

            expected_after_carry = (
                decimal_sum((net, carry_exact))
                if net is not None and carry_exact is not None
                else None
            )
            if (
                net_after_carry is None
                or expected_after_carry is None
                or not _reconciles(net_after_carry, expected_after_carry)
            ):
                reasons.append(f"{segment_name.upper()}_NET_AFTER_FUNDING_RECONCILIATION_FAILED")

            totals["gross_pnl_usd"].append(gross)
            for key in ("fees_usd", "spread_cost_usd", "slippage_cost_usd", "latency_cost_usd"):
                totals[key].append(costs[key])
            totals["funding_pnl_usd"].append(carry_exact)
            totals["net_pnl_usd"].append(net)
            totals["net_after_carry_usd"].append(net_after_carry)
            proof_net_after_carry_values.append(net_after_carry)

        actual_count = len(segment_rows)
        unique_ids = len(set(ids))
        digest = _trade_id_digest(ids) if ids else hashlib.sha256(b"").hexdigest()
        if actual_count != expected_count:
            reasons.append(f"{segment_name.upper()}_RAW_SAMPLE_COUNT_MISMATCH")
        if (
            type(aggregate.get("trade_ids_count")) is not int
            or aggregate.get("trade_ids_count") != actual_count
            or unique_ids != actual_count
            or aggregate.get("duplicate_trade_ids") != 0
            or aggregate.get("trade_ids_sha256") != digest
        ):
            reasons.append(f"{segment_name.upper()}_RAW_TRADE_ID_SET_MISMATCH")
        if aggregate.get("funding_reconciliation_ok") is not True:
            reasons.append(f"{segment_name.upper()}_AGGREGATE_FUNDING_NOT_RECONCILED")

        total_values: dict[str, str | None] = {}
        for key in econ_fields:
            total = decimal_sum(totals[key])
            total_values[key] = format(total, "f") if total is not None else None
            if total is None:
                reasons.append(f"{segment_name.upper()}_RAW_{key.upper()}_UNMEASURED")
                continue
            expected_aggregate = aggregate.get(key)
            if expected_aggregate is None or not _reconciles(total, expected_aggregate):
                reasons.append(f"{segment_name.upper()}_RAW_{key.upper()}_MISMATCH")
            exact_key = f"{key}_exact_decimal"
            exact_aggregate = aggregate.get(exact_key)
            if exact_aggregate is not None and not _reconciles(total, exact_aggregate):
                reasons.append(f"{segment_name.upper()}_RAW_{exact_key.upper()}_MISMATCH")

        funding_total = decimal_value(total_values["funding_pnl_usd"])
        if funding_total is None or funding_total != 0:
            # The current objective gate still reconciles net as gross minus explicit costs.
            # Do not let a separately reported carry silently change the certified objective.
            reasons.append(f"{segment_name.upper()}_FUNDING_NOT_IN_OBJECTIVE_NET")
        results[segment_name] = {
            "expected_rows": expected_count,
            "raw_rows": actual_count,
            "trade_ids_count": unique_ids,
            "trade_ids_sha256": digest,
            "economics": total_values,
            "complete": not any(
                reason.startswith(segment_name.upper() + "_") for reason in reasons
            ),
        }

    proof_net_after_carry = decimal_sum(proof_net_after_carry_values)
    return {
        "complete": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
        "malformed_rows": malformed_rows,
        "unknown_segments": unknown_segments,
        "proof_net_after_carry_usd": (
            format(proof_net_after_carry, "f") if proof_net_after_carry is not None else None
        ),
        "segments": results,
    }

def _proof_provenance(payload: Mapping[str, Any]) -> dict[str, Any]:
    datasets = payload.get("dataset_provenance")
    datasets = datasets if isinstance(datasets, Mapping) else {}
    freeze = payload.get("parameter_freeze")
    freeze = freeze if isinstance(freeze, Mapping) else {}
    dataset_fingerprint = str(datasets.get("dataset_fingerprint") or "")
    parameters_sha256 = str(freeze.get("parameters_sha256") or "")
    campaign_id = str(freeze.get("campaign_id") or "")
    frozen_at_ms = _number(freeze.get("frozen_at_ms"))
    complete = bool(
        len(dataset_fingerprint) == 64
        and len(parameters_sha256) == 64
        and campaign_id
        and frozen_at_ms is not None
        and frozen_at_ms > 0
        and freeze.get("selected_before_final_evaluation") is True
    )
    return {
        "dataset_fingerprint": dataset_fingerprint or None,
        "parameters_sha256": parameters_sha256 or None,
        "campaign_id": campaign_id or None,
        "frozen_at_ms": int(frozen_at_ms) if frozen_at_ms is not None else None,
        "freeze_path": str(freeze.get("path") or "") or None,
        "complete": complete,
    }


def _raw_trade_rows(family: str, raw: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """Return the raw rows underlying the OOS/forward campaign proof.

    The three families intentionally keep their native ledgers.  We only
    normalise them at the final gate, after each family has already produced
    its own immutable evidence.
    """

    if not isinstance(raw, Mapping):
        return []
    normalized = canonical_family(family)
    source: object
    if normalized == "lead_lag":
        executable = raw.get("executable_campaign")
        source = executable.get("trades") if isinstance(executable, Mapping) else None
    else:
        source = raw.get("trades")
    if not isinstance(source, list) or any(not isinstance(row, Mapping) for row in source):
        return []
    return list(source)


def _append_reason(row: dict[str, Any], reason: str) -> None:
    reasons = [str(value) for value in row.get("reasons", []) if str(value)]
    if reason not in reasons:
        reasons.append(reason)
    row["reasons"] = reasons
    row["certified"] = False
    row["status"] = "NO_GO"


def certify_campaign(
    expected_family: str,
    payload: Mapping[str, Any] | None,
    *,
    raw_proof: Mapping[str, Any] | None = None,
    evaluation_time_ms: int | None = None,
) -> dict[str, Any]:
    expected = canonical_family(expected_family)
    if not strategy_can_materialize(expected):
        return {
            "family": expected,
            "status": "NO_GO",
            "certified": False,
            "eligible_net_pnl_usd": None,
            "proof_net_pnl_usd": None,
            "liquidatable_net": False,
            "oos_positive": False,
            "forward_positive": False,
            "forward_post_freeze": False,
            "placebo_beaten": False,
            "costs_complete": False,
            "proof_provenance": None,
            "reasons": ["DISABLED_BY_SCOPE"],
        }
    if payload is None:
        return {
            "family": expected,
            "status": "NO_GO",
            "certified": False,
            "eligible_net_pnl_usd": None,
            "proof_net_pnl_usd": None,
            "liquidatable_net": False,
            "oos_positive": False,
            "forward_positive": False,
            "forward_post_freeze": False,
            "placebo_beaten": False,
            "costs_complete": False,
            "proof_provenance": None,
            "reasons": ["CAMPAIGN_MISSING_OR_UNREADABLE"],
        }

    current_evaluation_ms = (
        time.time_ns() // 1_000_000
        if evaluation_time_ms is None
        else evaluation_time_ms
    )
    if type(current_evaluation_ms) is not int or current_evaluation_ms <= 0:
        current_evaluation_ms = 0

    reasons: list[str] = []
    actual_family = canonical_family(payload.get("family"))
    if actual_family != expected:
        reasons.append(f"FAMILY_MISMATCH:{actual_family or 'MISSING'}")

    economic_binding = audit_economic_contract_receipt(
        payload.get("economic_contract"),
        expected_family=expected,
        require_certifiable_mode=True,
    )
    reasons.extend(
        f"ECONOMIC_BINDING_INVALID:{reason}"
        for reason in economic_binding.get("issues") or []
    )
    if payload.get("assumption_snapshot_hash") != economic_binding.get(
        "assumption_snapshot_hash"
    ):
        reasons.append("CAMPAIGN_ASSUMPTION_SNAPSHOT_MISMATCH")

    recomputed = evaluate_objective(payload)
    stored_status = str(payload.get("objective_status") or "")
    recomputed_status = str(recomputed.get("objective_status") or "")
    if stored_status != recomputed_status:
        reasons.append("OBJECTIVE_STATUS_DRIFT")

    stored_eligible = _number(payload.get("eligible_net_pnl_usd"))
    recomputed_eligible = _number(recomputed.get("eligible_net_pnl_usd"))
    if (stored_eligible is None) != (recomputed_eligible is None) or (
        stored_eligible is not None
        and recomputed_eligible is not None
        and not math.isclose(stored_eligible, recomputed_eligible, abs_tol=1e-8)
    ):
        reasons.append("ELIGIBLE_NET_DRIFT")

    # Politique canonique : le repère +5 USD est une mesure, jamais une porte. La certification
    # exige TOUTES les portes de qualité et un net réconcilié strictement positif ; l'atteinte du
    # repère est rapportée à part (``reference_target_reached``) et ne bloque rien.
    quality_passed = recomputed.get("quality_gates_passed") is True
    positive_proof = recomputed.get("positive_net_proof") is True
    if not quality_passed:
        reasons.extend(
            str(reason)
            for reason in recomputed.get("objective_reasons", [])
            if str(reason).strip() and str(reason) not in _REFERENCE_ONLY_REASONS
        )

    proof_net = _number(recomputed.get("proof_net_pnl_usd"))
    if not positive_proof or proof_net is None or proof_net <= 0.0:
        reasons.append("PROOF_NET_NOT_POSITIVE")
    certifiable_net = proof_net if quality_passed and positive_proof else None
    reference_reached = recomputed.get("reference_target_reached") is True

    oos = payload.get("oos") if isinstance(payload.get("oos"), Mapping) else {}
    forward = payload.get("forward") if isinstance(payload.get("forward"), Mapping) else {}
    placebos = payload.get("placebos") if isinstance(payload.get("placebos"), Mapping) else {}
    cost_keys = ("fees_usd", "spread_cost_usd", "slippage_cost_usd", "latency_cost_usd")
    costs_complete = all(
        _number(payload.get(key)) is not None and float(payload.get(key)) >= 0
        for key in cost_keys
    )
    if not costs_complete:
        reasons.append("COSTS_INCOMPLETE")

    provenance = _proof_provenance(payload)
    if provenance["complete"] is not True:
        reasons.append("PROOF_PROVENANCE_INCOMPLETE")

    raw_proof_audit = _raw_campaign_proof_audit(expected, payload, raw_proof)
    if raw_proof_audit.get("complete") is not True:
        reasons.extend(str(reason) for reason in raw_proof_audit.get("reasons") or [])
    raw_proof_net_after_carry = decimal_value(
        raw_proof_audit.get("proof_net_after_carry_usd")
    )
    if proof_net is None or raw_proof_net_after_carry is None or not _reconciles(
        proof_net, raw_proof_net_after_carry
    ):
        reasons.append("RAW_PROOF_NET_AFTER_FUNDING_MISMATCH")

    oos_net = _number(oos.get("net_pnl_usd"))
    forward_net = _number(forward.get("net_pnl_usd"))
    oos_positive = oos_net is not None and oos_net > 0.0
    forward_positive = forward_net is not None and forward_net > 0.0
    anti_lookahead_proven = (
        oos.get("no_lookahead") is True
        and oos.get("anti_lookahead_receipt_valid") is True
        and forward.get("no_lookahead") is True
        and forward.get("anti_lookahead_receipt_valid") is True
    )
    if not anti_lookahead_proven:
        reasons.append("ANTI_LOOKAHEAD_RECEIPT_INCOMPLETE")
    forward_post_freeze = forward.get("post_freeze") is True
    placebo_beaten = placebos.get("beaten") is True
    liquidatable = payload.get("liquidatable_net") is True

    vnext_promotion = payload.get("vnext_promotion")
    # Absence of the vNext promotion receipt is not proof of success.
    vnext_certified = False
    if isinstance(vnext_promotion, Mapping) and current_evaluation_ms > 0:
        try:
            vnext_certified = bool(
                validate_certification_entry(
                    vnext_promotion, evaluation_time_ms=current_evaluation_ms
                )
            )
        except (TypeError, ValueError):
            vnext_certified = False
    if vnext_certified and isinstance(vnext_promotion, Mapping):
        manifest = vnext_promotion.get("freeze_manifest")
        freeze = payload.get("parameter_freeze")
        freeze = freeze if isinstance(freeze, Mapping) else {}
        datasets = payload.get("dataset_provenance")
        datasets = datasets if isinstance(datasets, Mapping) else {}
        if not isinstance(manifest, Mapping):
            vnext_certified = False
        else:
            expected_binding = {
                "family": expected,
                "campaign_id": freeze.get("campaign_id"),
                "candidate_sha256": freeze.get("parameters_sha256"),
                "dataset_sha256": datasets.get("dataset_fingerprint"),
                "config_sha256": payload.get("assumption_snapshot_hash"),
                "frozen_at_ms": freeze.get("frozen_at_ms"),
            }
            for field, expected_value in expected_binding.items():
                if manifest.get(field) != expected_value:
                    reasons.append(f"VNEXT_CAMPAIGN_BINDING_MISMATCH:{field}")
                    vnext_certified = False
    if not vnext_certified:
        reasons.append("VNEXT_PROMOTION_NOT_CERTIFIED")

    unique_reasons = list(dict.fromkeys(reasons))
    certified = (
        actual_family == expected
        and quality_passed
        and positive_proof
        and certifiable_net is not None
        and certifiable_net > 0.0
        and liquidatable
        and costs_complete
        and provenance["complete"] is True
        and raw_proof_audit.get("complete") is True
        and current_evaluation_ms > 0
        and oos_positive
        and forward_positive
        and anti_lookahead_proven
        and forward_post_freeze
        and placebo_beaten
        and economic_binding.get("ready") is True
        and not unique_reasons
    )
    return {
        "family": expected,
        "status": "CERTIFIED" if certified else "NO_GO",
        "certified": certified,
        "eligible_net_pnl_usd": certifiable_net,
        "proof_net_pnl_usd": proof_net,
        "reference_target_net_usd": TARGET_NET_USD,
        "reference_target_reached": reference_reached,
        "reference_target_is_gate": False,
        "liquidatable_net": liquidatable,
        "oos_positive": oos_positive,
        "forward_positive": forward_positive,
        "anti_lookahead_proven": anti_lookahead_proven,
        "forward_post_freeze": forward_post_freeze,
        "placebo_beaten": placebo_beaten,
        "costs_complete": costs_complete,
        "proof_provenance": provenance,
        "raw_proof_audit": raw_proof_audit,
        "evaluated_at_ms": current_evaluation_ms or None,
        "economic_binding": economic_binding,
        "reasons": unique_reasons,
    }


def certify_workspace(
    workspace: str | Path,
    *,
    evaluation_time_ms: int | None = None,
) -> dict[str, Any]:
    root = Path(workspace).resolve()
    evaluated_at_ms = (
        time.time_ns() // 1_000_000
        if evaluation_time_ms is None
        else evaluation_time_ms
    )
    if type(evaluated_at_ms) is not int or evaluated_at_ms <= 0:
        evaluated_at_ms = 0
    rows: dict[str, dict[str, Any]] = {}
    campaigns: dict[str, dict[str, Any] | None] = {}
    identity_audits: dict[str, dict[str, Any]] = {}

    for family in CANONICAL_FAMILIES:
        campaign = _load_object(root / CAMPAIGN_DIR / f"{family}.json")
        campaigns[family] = campaign
        raw = _load_object(root / RAW_DIR / f"{family}.json")
        rows[family] = certify_campaign(
            family,
            campaign,
            raw_proof=raw,
            evaluation_time_ms=evaluated_at_ms,
        )
        audit = proof_events(_raw_trade_rows(family, raw))
        expected_proof_rows = (
            _sample_count(campaign.get("oos")) + _sample_count(campaign.get("forward"))
            if isinstance(campaign, Mapping)
            else 0
        )
        audit["expected_proof_rows"] = expected_proof_rows
        audit["count_matches_campaign"] = audit.get("proof_rows") == expected_proof_rows
        audit["complete"] = bool(
            audit.get("complete") is True
            and expected_proof_rows > 0
            and audit["count_matches_campaign"] is True
        )
        identity_audits[family] = audit
        if rows[family].get("certified") is True and audit["complete"] is not True:
            _append_reason(rows[family], "GLOBAL_TRADE_IDENTITY_PROOF_INCOMPLETE")

    global_audit = audit_family_event_sets(identity_audits)

    intra = global_audit.get("intra_family_duplicate_global_events")
    if isinstance(intra, Mapping):
        for family, count in intra.items():
            if int(count or 0) > 0 and family in rows:
                _append_reason(rows[family], "GLOBAL_TRADE_IDENTITY_DUPLICATE")
    intra_lineage = global_audit.get("intra_family_duplicate_source_lineages")
    if isinstance(intra_lineage, Mapping):
        for family, count in intra_lineage.items():
            if int(count or 0) > 0 and family in rows:
                _append_reason(rows[family], "GLOBAL_SOURCE_LINEAGE_DUPLICATE")

    pairwise = global_audit.get("pairwise")
    if isinstance(pairwise, Mapping):
        for pair, detail in pairwise.items():
            if not isinstance(detail, Mapping):
                continue
            exact_reuse = int(detail.get("collision_count") or 0) > 0
            lineage_reuse = int(detail.get("source_lineage_collision_count") or 0) > 0
            if not exact_reuse and not lineage_reuse:
                continue
            left, separator, right = str(pair).partition("__")
            if not separator:
                continue
            for family in (left, right):
                if family not in rows:
                    continue
                if exact_reuse:
                    _append_reason(rows[family], "CROSS_FAMILY_TRADE_REUSE")
                if lineage_reuse:
                    _append_reason(rows[family], "CROSS_FAMILY_SOURCE_LINEAGE_REUSE")

    all_certified = bool(
        global_audit.get("no_reuse") is True
        and all(row.get("certified") is True for row in rows.values())
    )
    public_identity_audits = {
        family: {
            "proof_rows": audit.get("proof_rows"),
            "expected_proof_rows": audit.get("expected_proof_rows"),
            "canonical_events": audit.get("canonical_events"),
            "missing_identity_rows": audit.get("missing_identity_rows"),
            "duplicate_global_events": audit.get("duplicate_global_events"),
            "duplicate_source_lineages": audit.get("duplicate_source_lineages"),
            "count_matches_campaign": audit.get("count_matches_campaign"),
            "complete": audit.get("complete"),
        }
        for family, audit in identity_audits.items()
    }
    return {
        "schema": SCHEMA,
        "status": "ALL_FAMILIES_CERTIFIED" if all_certified else "NO_GO",
        "all_families_certified": all_certified,
        "target_net_usd_per_family": TARGET_NET_USD,
        "cross_family_pnl_compensation_allowed": False,
        "cross_family_trade_reuse_allowed": False,
        "evaluated_at_ms": evaluated_at_ms or None,
        "global_trade_identity_audits": public_identity_audits,
        "cross_family_trade_reuse_audit": global_audit,
        "families": rows,
        "paper_only": True,
        "real_execution": False,
    }


__all__ = [
    "CAMPAIGN_DIR",
    "RAW_DIR",
    "SCHEMA",
    "certify_campaign",
    "certify_workspace",
]
