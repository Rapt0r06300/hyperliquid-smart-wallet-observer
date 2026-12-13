"""ALPHA P27 — METAORDER HAZARD : P(prochaine slice | état) et FLUX RÉSIDUEL attendu.

But : mesurer le flux RÉSIDUEL observé d'un métaordre, pas copier une slice déjà publique. Une probabilité de
continuation reste UNMEASURABLE tant qu'elle n'est pas calibrée sur des séquences horodatées et validée OOS.
Pur, 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

UNMEASURABLE = "UNMEASURABLE"


def _finite(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def compare_metaorders_to_isolated_fills(
    metaorders: Sequence[Mapping[str, Any]],
    fills: Sequence[Mapping[str, Any]],
    *,
    metaorder_id_field: str = "metaorder_id",
    value_field: str = "net_pnl_bps",
    weight_field: str = "notional_usd",
    tolerance: float = 1e-9,
) -> dict[str, Any]:
    """Compare an aggregate metaorder value with its isolated-fill reconstruction.

    Every fill must have a finite value and strictly positive notional.  The
    isolated baseline is a notional-weighted mean per metaorder; rows without an
    ID, a value or a valid weight are rejected rather than replaced with zero.
    Duplicate aggregate IDs are ambiguous and fail closed.  This is a PAPER
    conservation diagnostic, not an economic promotion gate.
    """

    tol = _finite(tolerance)
    if tol is None or tol < 0.0:
        raise ValueError("tolerance must be finite and non-negative")

    aggregate: dict[str, float] = {}
    seen_metaorder_ids: set[str] = set()
    ambiguous_metaorder_ids: set[str] = set()
    duplicate_metaorders = 0
    invalid_metaorders = 0
    for raw in metaorders or ():
        if not isinstance(raw, Mapping):
            invalid_metaorders += 1
            continue
        identifier = str(raw.get(metaorder_id_field) or "").strip()
        value = _finite(raw.get(value_field))
        if not identifier or value is None:
            invalid_metaorders += 1
            continue
        if identifier in seen_metaorder_ids:
            duplicate_metaorders += 1
            aggregate.pop(identifier, None)
            ambiguous_metaorder_ids.add(identifier)
            continue
        seen_metaorder_ids.add(identifier)
        aggregate[identifier] = value

    grouped: defaultdict[str, list[tuple[float, float]]] = defaultdict(list)
    invalid_fills = 0
    for raw in fills or ():
        if not isinstance(raw, Mapping):
            invalid_fills += 1
            continue
        identifier = str(raw.get(metaorder_id_field) or "").strip()
        value = _finite(raw.get(value_field))
        weight = _finite(raw.get(weight_field))
        if not identifier or value is None or weight is None or weight <= 0.0:
            invalid_fills += 1
            continue
        grouped[identifier].append((value, weight))

    comparisons: list[dict[str, Any]] = []
    unmatched_fills = 0
    for identifier, rows in sorted(grouped.items()):
        if identifier not in aggregate or identifier in ambiguous_metaorder_ids:
            unmatched_fills += len(rows)
            continue
        total_weight = sum(weight for _value, weight in rows)
        isolated = sum(value * weight for value, weight in rows) / total_weight
        aggregate_value = aggregate[identifier]
        difference = aggregate_value - isolated
        comparisons.append(
            {
                "metaorder_id": identifier,
                "metaorder_value": round(aggregate_value, 8),
                "isolated_weighted_value": round(isolated, 8),
                "difference": round(difference, 8),
                "fill_count": len(rows),
                "notional_total": round(total_weight, 8),
                "status": "MATCH" if abs(difference) <= tol else "MISMATCH",
            }
        )

    mismatches = sum(row["status"] == "MISMATCH" for row in comparisons)
    unmatched_metaorders = max(0, len(aggregate) - len(comparisons))
    all_matched = (
        bool(comparisons)
        and mismatches == 0
        and unmatched_metaorders == 0
        and unmatched_fills == 0
        and invalid_metaorders == 0
        and duplicate_metaorders == 0
        and invalid_fills == 0
    )
    return {
        "status": "COMPARABLE" if all_matched else UNMEASURABLE,
        "value_field": value_field,
        "weight_field": weight_field,
        "tolerance": tol,
        "metaorders_input": len(metaorders),
        "valid_metaorders": len(aggregate),
        "invalid_metaorders_rejected": invalid_metaorders,
        "duplicate_metaorders_rejected": duplicate_metaorders,
        "ambiguous_metaorder_ids_rejected": len(ambiguous_metaorder_ids),
        "fills_input": len(fills),
        "valid_fills": sum(len(rows) for rows in grouped.values()),
        "invalid_fills_rejected": invalid_fills,
        "unmatched_fills": unmatched_fills,
        "unmatched_metaorders": unmatched_metaorders,
        "matched_metaorders": len(comparisons),
        "mismatched_metaorders": mismatches,
        "all_matched": all_matched,
        "comparisons": comparisons,
        "paper_read_only": True,
        "real_execution": False,
    }


def flux_residuel(total_size: Any, executed_fraction: Any) -> Any:
    """Notional résiduel attendu = total × (1 − fraction exécutée). UNMEASURABLE si inconnu."""
    if not isinstance(total_size, (int, float)) or not isinstance(executed_fraction, (int, float)):
        return UNMEASURABLE
    return round(float(total_size) * max(0.0, 1.0 - float(executed_fraction)), 6)


def _remaining_flow_receipt(
    *,
    reason: str,
    heuristic_score: float | str = UNMEASURABLE,
    heuristic_score_status: str = UNMEASURABLE,
    missing_context: Sequence[str] = (),
    favorable: bool | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 2,
        "status": UNMEASURABLE,
        "reason": reason,
        "p_continuation": UNMEASURABLE,
        "heuristic_score": heuristic_score,
        "heuristic_score_status": heuristic_score_status,
        "calibration_status": "NOT_CALIBRATED",
        "missing_context": list(missing_context),
        "depth_replenishment_used": False,
        "probability_valid_for_economic_decisions": False,
        "economic_decision_eligible": False,
        "favorable_EARLY_LARGE_RESIDUAL_LOW_CROWDING": favorable,
        "favorable_status": "HEURISTIC_ONLY" if favorable is not None else UNMEASURABLE,
        "promotion": "DISABLED",
    }


def remaining_flow_probability(
    *,
    stade: str,
    executed_fraction: Any,
    cadence_reguliere: Any = None,
    crowding: Any = None,
    depth_replenishment: Any = None,
) -> dict[str, Any]:
    """Return no probability until continuation has a calibrated, OOS-tested model.

    A bounded heuristic score is included only when its required context is
    observed. It is not a probability and is disabled for economic decisions.
    ``depth_replenishment`` is retained as an input for compatibility but is
    not modeled by this heuristic.
    """
    fraction = _finite(executed_fraction)
    if fraction is None or not 0.0 <= fraction <= 1.0:
        return _remaining_flow_receipt(reason="INVALID_EXECUTED_FRACTION")

    stage = str(stade).upper() if isinstance(stade, str) else ""
    stage_base = {
        "FIRST_SLICE": 0.85,
        "EARLY": 0.8,
        "MIDDLE": 0.5,
        "CONTINUATION": 0.55,
        "LATE": 0.2,
    }.get(stage)
    crowd = _finite(crowding) if crowding is not None else None
    if crowding is not None and (crowd is None or not 0.0 <= crowd <= 1.0):
        return _remaining_flow_receipt(reason="INVALID_CROWDING")
    if cadence_reguliere is not None and not isinstance(cadence_reguliere, bool):
        return _remaining_flow_receipt(reason="INVALID_CADENCE_FLAG")

    missing_context = []
    if stage_base is None:
        missing_context.append("stade")
    if cadence_reguliere is None:
        missing_context.append("cadence_reguliere")
    if crowd is None:
        missing_context.append("crowding")

    score: float | None = None
    favorable: bool | None = None
    if not missing_context:
        score = stage_base * (1.0 - fraction)
        if not cadence_reguliere:
            score *= 0.7
        score *= 1.0 - 0.5 * crowd
        score = max(0.0, min(1.0, score))
        favorable = stage in ("FIRST_SLICE", "EARLY") and fraction < 0.4 and crowd < 0.3

    return _remaining_flow_receipt(
        reason="NO_CALIBRATED_PROBABILITY_MODEL",
        heuristic_score=round(score, 4) if score is not None else UNMEASURABLE,
        heuristic_score_status="UNCALIBRATED" if score is not None else "REQUIRED_CONTEXT_MISSING",
        missing_context=missing_context,
        favorable=favorable,
    )


def markout_by_signal_age_receipt(
    train_rows: Sequence[Mapping[str, Any]], oos_rows: Sequence[Mapping[str, Any]], *, min_rows: int = 3
) -> dict[str, Any]:
    """Describe markout by signal age without claiming an unverified TRAIN/OOS split.

    This input contract has no episode identities or cutoff timestamps, so the
    caller-provided row groups cannot establish disjointness or causal OOS
    availability. Adequate bucket counts are descriptive only.
    """
    if isinstance(min_rows, bool) or not isinstance(min_rows, int) or min_rows < 1:
        return {"status": UNMEASURABLE, "reason": "invalid_min_rows"}
    bands = ((0, 100), (100, 500), (500, 1000), (1000, None))
    def summarize(rows: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], str | None]:
        out: dict[str, Any] = {}
        for lower, upper in bands:
            values: list[float] = []
            for row in rows or ():
                if not isinstance(row, Mapping):
                    return {}, "invalid_row"
                age = _finite(row.get("signal_age_ms"))
                markout = _finite(row.get("net_markout_bps"))
                if age is None or markout is None or age < 0 or (upper is not None and age >= upper) or age < lower:
                    continue
                values.append(markout)
            key = f"{lower}_{upper if upper is not None else 'plus'}"
            out[key] = {"count": len(values), "mean_net_markout_bps": round(sum(values) / len(values), 8) if values else None}
        return out, None
    train, train_error = summarize(train_rows)
    oos, oos_error = summarize(oos_rows)
    if train_error or oos_error:
        return {"status": UNMEASURABLE, "reason": train_error or oos_error}
    enough = all(bucket["count"] >= min_rows for split in (train, oos) for bucket in split.values())
    return {
        "status": UNMEASURABLE if enough else "MORE_DATA",
        "reason": "TRAIN_OOS_SEPARATION_NOT_VERIFIED" if enough else "INSUFFICIENT_BUCKET_SAMPLE",
        "train": train,
        "oos": oos,
        "min_rows": min_rows,
        "split_integrity": "NOT_VERIFIED",
        "lookahead_free": None,
        "predictive_value_proven": False,
        "economic_edge_proven": False,
        "promotion": "DISABLED",
    }


def metaorder_aggregation_receipt(
    metaorders: Sequence[Mapping[str, Any]],
    fills: Sequence[Mapping[str, Any]],
    *,
    value_field: str = "net_pnl_bps",
    weight_field: str = "notional_usd",
) -> dict[str, Any]:
    """Compare aggregated metaorders with isolated fills without inventing matches."""
    result = compare_metaorders_to_isolated_fills(
        metaorders,
        fills,
        value_field=value_field,
        weight_field=weight_field,
    )
    comparable = result.get("status") == "COMPARABLE" and result.get("all_matched") is True
    return {
        **result,
        "status": "COMPARABLE" if comparable else UNMEASURABLE,
        "verdict": "COMPARABLE" if comparable else "UNMEASURABLE",
        "aggregation_is_causal": None,
        "causal_order_verified": False,
        "economic_edge_proven": False,
        "promotion": "DISABLED",
        "paper_read_only": True,
        "real_execution": False,
    }


__all__ = [
    "flux_residuel",
    "remaining_flow_probability",
    "compare_metaorders_to_isolated_fills",
    "markout_by_signal_age_receipt",
    "metaorder_aggregation_receipt",
    "UNMEASURABLE",
]
