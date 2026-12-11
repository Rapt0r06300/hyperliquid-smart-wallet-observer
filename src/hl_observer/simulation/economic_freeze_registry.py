"""Immutable economic freeze discovery and reuse.

A forward proof is meaningless if every evaluation creates a fresh freeze after
all available data have already been observed.  This module therefore treats the
FIRST compatible family freeze as the durable boundary: later campaign runs
reuse it, and only observations strictly newer than ``frozen_at_ms`` may count
as physical forward evidence.

Pure local filesystem logic.  No network and no execution surface.
"""
from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from numbers import Real
from pathlib import Path
from typing import Any

from .economic_campaign_provenance import (
    REPORT_DIR,
    canonical_json_sha256,
    canonical_parameters_sha256,
    freeze_payload_sha256,
    verified_freeze_payload,
)
from .economic_objective import canonical_family

SCHEMA = "hypersmart.economic_parameter_freeze.v1"
REVISION_SCHEMA = "hypersmart.economic_parameter_freeze_revision.v2"
_SHA256_HEX = frozenset("0123456789abcdef")


def parameter_hash(parameters: Mapping[str, Any]) -> str:
    return canonical_parameters_sha256(parameters)


def _sha256_digest(value: object, field_name: str) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError(f"{field_name} must be a 64-character SHA-256 digest")
    digest = value.lower()
    if any(char not in _SHA256_HEX for char in digest):
        raise ValueError(f"{field_name} must be a hexadecimal SHA-256 digest")
    return digest


def _plain_integer(value: object, *, minimum: int | None = None) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and (minimum is None or value >= minimum)
    )


def _normalize_costs(costs: object) -> dict[str, Any]:
    if not isinstance(costs, Mapping) or not costs:
        raise ValueError("costs must be a non-empty mapping")
    normalized: dict[str, Any] = {}
    for raw_name, raw_value in costs.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("cost names must be non-empty strings")
        name = raw_name.strip()
        if isinstance(raw_value, Mapping):
            if not {"value", "unit", "kind"}.issubset(raw_value):
                raise ValueError("structured costs require value, unit, and kind")
            if set(raw_value) - {"value", "unit", "kind", "evidence_id"}:
                raise ValueError("structured cost contains unknown fields")
            value = raw_value.get("value")
            unit = raw_value.get("unit")
            kind = raw_value.get("kind")
            if (
                not isinstance(unit, str)
                or unit not in {"bps", "USD"}
                or not isinstance(kind, str)
                or kind not in {"cost", "fee", "rebate"}
            ):
                raise ValueError("structured cost unit or kind is invalid")
            if isinstance(value, bool) or not isinstance(value, Real):
                raise ValueError("cost value must be a finite real number")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("cost value must be a finite real number")
            if kind == "rebate":
                evidence_id = raw_value.get("evidence_id")
                if not isinstance(evidence_id, str) or not evidence_id.strip() or number > 0:
                    raise ValueError("rebates require an evidence_id and a non-positive value")
                normalized[name] = {
                    "value": number,
                    "unit": unit,
                    "kind": kind,
                    "evidence_id": evidence_id.strip(),
                }
            else:
                if number < 0:
                    raise ValueError("fees and costs cannot be negative")
                normalized[name] = {"value": number, "unit": unit, "kind": kind}
            continue

        if not name.endswith(("_bps", "_usd")):
            raise ValueError("scalar cost names must declare _bps or _usd units")
        if isinstance(raw_value, bool) or not isinstance(raw_value, Real):
            raise ValueError("costs must be finite real numbers")
        number = float(raw_value)
        if not math.isfinite(number) or number < 0:
            raise ValueError("costs must be finite and non-negative")
        normalized[name] = number
    return normalized


def _revision_material(payload: Mapping[str, Any]) -> dict[str, Any]:
    material = dict(payload)
    material.pop("freeze_hash", None)
    return material


def verified_freeze_revision(
    payload: object,
    *,
    previous_freeze: Mapping[str, Any] | None = None,
    previous_chain: Sequence[Mapping[str, Any]] = (),
    previous_previous_freeze: Mapping[str, Any] | None = None,
    family: str | None = None,
) -> bool:
    """Verify a revision separately from its base freeze and require its parent."""
    if not isinstance(payload, Mapping) or not isinstance(previous_freeze, Mapping):
        return False
    try:
        ancestors = tuple(previous_chain)
        if previous_previous_freeze is not None:
            ancestors = (previous_previous_freeze, *ancestors)
        actual_family = canonical_family(payload.get("family"))
        expected_family = canonical_family(family) if family is not None else actual_family
        previous_family = canonical_family(previous_freeze.get("family"))
        previous_schema = previous_freeze.get("schema_version")
        if previous_schema == SCHEMA:
            if ancestors:
                return False
            if not verified_freeze_payload(previous_freeze, actual_family):
                return False
            predecessor_hash = freeze_payload_sha256(previous_freeze)
            previous_revision = 1
        elif previous_schema == REVISION_SCHEMA:
            if not ancestors:
                return False
            if not verified_freeze_revision(
                previous_freeze,
                previous_freeze=ancestors[0],
                previous_chain=ancestors[1:],
                family=actual_family,
            ):
                return False
            predecessor_hash = _sha256_digest(
                previous_freeze.get("freeze_hash"), "previous_freeze_hash"
            )
            previous_revision = previous_freeze.get("revision")
        else:
            return False

        parameters = payload.get("parameters")
        costs = _normalize_costs(payload.get("costs"))
        stored_costs = payload.get("costs")
        previous_parameters = previous_freeze.get("parameters")
        if (
            not isinstance(parameters, Mapping)
            or not isinstance(previous_parameters, Mapping)
            or canonical_parameters_sha256(parameters) != canonical_parameters_sha256(previous_parameters)
            or canonical_json_sha256(dict(costs)) != canonical_json_sha256(dict(stored_costs))
        ):
            return False
        frozen_at_ms = payload.get("frozen_at_ms")
        previous_frozen_at_ms = previous_freeze.get("frozen_at_ms")
        return bool(
            payload.get("schema_version") == REVISION_SCHEMA
            and actual_family == expected_family == previous_family
            and _plain_integer(payload.get("revision"), minimum=2)
            and payload.get("revision") == previous_revision + 1
            and _plain_integer(frozen_at_ms, minimum=1)
            and _plain_integer(previous_frozen_at_ms, minimum=1)
            and frozen_at_ms > previous_frozen_at_ms
            and payload.get("supersedes_freeze_hash") == predecessor_hash
            and _is_sha256_digest(payload.get("data_sha256"))
            and _is_sha256_digest(payload.get("config_sha256"))
            and _plain_integer(payload.get("seed"), minimum=0)
            and payload.get("parameters_sha256") == parameter_hash(parameters)
            and payload.get("selected_before_final_evaluation") is True
            and payload.get("paper_only") is True
            and payload.get("real_execution") is False
            and _is_sha256_digest(payload.get("freeze_hash"))
            and payload.get("freeze_hash") == canonical_json_sha256(_revision_material(payload))
        )
    except (TypeError, ValueError, OverflowError):
        return False


def build_immutable_freeze_revision(
    previous_freeze: Mapping[str, Any],
    *,
    data_sha256: str,
    config_sha256: str,
    seed: int,
    costs: Mapping[str, Any],
    frozen_at_ms: int,
    previous_chain: Sequence[Mapping[str, Any]] = (),
    previous_previous_freeze: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an append-only revision without mutating the prior freeze.

    A revision is a new immutable evidence boundary, never an in-place edit of
    the incumbent freeze.  The material hash binds the predecessor, data,
    configuration, seed, costs and timestamp so any change is auditable.
    """
    if not isinstance(previous_freeze, Mapping) or not previous_freeze:
        raise ValueError("previous_freeze must be a non-empty mapping")
    ancestors = tuple(previous_chain)
    if previous_previous_freeze is not None:
        ancestors = (previous_previous_freeze, *ancestors)
    previous_schema = previous_freeze.get("schema_version")
    if previous_schema == SCHEMA:
        if ancestors:
            raise ValueError("base freeze cannot have a predecessor chain")
        if not verified_freeze_payload(previous_freeze):
            raise ValueError("previous_freeze must be a valid base freeze")
        predecessor = freeze_payload_sha256(previous_freeze)
        previous_revision = 1
    elif previous_schema == REVISION_SCHEMA and ancestors and verified_freeze_revision(
        previous_freeze, previous_freeze=ancestors[0], previous_chain=ancestors[1:]
    ):
        predecessor = _sha256_digest(
            previous_freeze.get("freeze_hash"), "previous_freeze_hash"
        )
        previous_revision = previous_freeze.get("revision")
    else:
        raise ValueError("previous_freeze must be a valid freeze or revision")
    data_sha256 = _sha256_digest(data_sha256, "data_sha256")
    config_sha256 = _sha256_digest(config_sha256, "config_sha256")
    if not _plain_integer(seed, minimum=0):
        raise ValueError("seed must be a non-negative integer")
    previous_timestamp = previous_freeze.get("frozen_at_ms")
    if not _plain_integer(previous_timestamp, minimum=1):
        raise ValueError("previous freeze timestamp must be a positive integer")
    if not _plain_integer(frozen_at_ms, minimum=1) or frozen_at_ms <= previous_timestamp:
        raise ValueError("frozen_at_ms must be a positive integer")
    normalized_costs = _normalize_costs(costs)
    if not _plain_integer(previous_revision, minimum=1):
        raise ValueError("previous revision must be a positive integer")
    parameters = previous_freeze.get("parameters")
    if not isinstance(parameters, Mapping):
        raise ValueError("previous freeze parameters must be a mapping")
    parameters_sha256 = previous_freeze.get("parameters_sha256")
    if parameters_sha256 != parameter_hash(parameters):
        raise ValueError("previous freeze parameter digest is invalid")
    family = canonical_family(previous_freeze.get("family"))
    revision: dict[str, Any] = {
        "schema_version": REVISION_SCHEMA,
        "family": family,
        "revision": previous_revision + 1,
        "supersedes_freeze_hash": predecessor,
        "data_sha256": data_sha256,
        "config_sha256": config_sha256,
        "seed": seed,
        "costs": normalized_costs,
        "frozen_at_ms": frozen_at_ms,
        "selected_before_final_evaluation": True,
        "parameters": dict(parameters),
        "parameters_sha256": parameters_sha256,
        "paper_only": True,
        "real_execution": False,
    }
    revision["freeze_hash"] = canonical_json_sha256(_revision_material(revision))
    return revision


def _valid(payload: object, family: str) -> bool:
    return verified_freeze_payload(payload, family)


def list_freezes(root: str | Path, family: str) -> list[dict[str, Any]]:
    """Return valid freezes ordered by the physical freeze timestamp."""
    project_root = Path(root).resolve()
    normalized = canonical_family(family)
    directory = project_root / REPORT_DIR / "freezes" / normalized
    if not directory.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in directory.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError):
            continue
        if not _valid(payload, normalized):
            continue
        # Recompute the hash. A manually edited/corrupt freeze must never be reused.
        if parameter_hash(payload["parameters"]) != payload["parameters_sha256"]:
            continue
        row = dict(payload)
        try:
            row["path"] = path.relative_to(project_root).as_posix()
        except ValueError:
            row["path"] = str(path)
        rows.append(row)
    return sorted(rows, key=lambda row: (int(row["frozen_at_ms"]), str(row.get("campaign_id") or "")))


def first_freeze(root: str | Path, family: str) -> dict[str, Any] | None:
    rows = list_freezes(root, family)
    return rows[0] if rows else None


def first_compatible_freeze(
    root: str | Path,
    family: str,
    parameters: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Return the earliest immutable freeze with exactly the requested parameters."""
    expected = parameter_hash(parameters)
    for row in list_freezes(root, family):
        if row.get("parameters_sha256") == expected and dict(row.get("parameters") or {}) == dict(parameters):
            return row
    return None


def reuse_or_create_freeze(
    root: str | Path,
    family: str,
    parameters: Mapping[str, Any],
    datasets: Mapping[str, Any],
) -> dict[str, Any]:
    """Reuse the first compatible physical boundary, otherwise create it once.

    Dataset provenance is intentionally *not* part of compatibility.  A freeze
    records the data that existed when parameters were selected; later runs are
    expected to see a larger/different dataset while keeping that original
    timestamp and parameter choice immutable.  This is what makes genuinely
    post-freeze forward evidence possible instead of moving the boundary on
    every evaluation.
    """
    existing = first_compatible_freeze(root, family, parameters)
    if existing is not None:
        return existing

    # Local import avoids an import cycle at module import time:
    # economic_campaigns owns the physical writer and imports no registry code.
    from .economic_campaigns import freeze_parameters

    return freeze_parameters(root, family, parameters, datasets)


def split_pre_post_freeze(
    rows: list[Mapping[str, Any]],
    freeze: Mapping[str, Any],
    *,
    timestamp_key: str = "ts_ms",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Strict physical partition. Events exactly at the boundary are pre-freeze."""
    partition = partition_pre_post_freeze(rows, freeze, timestamp_key=timestamp_key)
    if partition["unknown"]:
        raise ValueError(
            f"freeze partition is unmeasurable: {len(partition['unknown'])} invalid row(s)"
        )
    return partition["pre_freeze"], partition["post_freeze"]


def partition_pre_post_freeze(
    rows: Iterable[Mapping[str, Any]],
    freeze: Mapping[str, Any],
    *,
    timestamp_key: str = "ts_ms",
) -> dict[str, Any]:
    """Partition exact millisecond timestamps and retain every unmeasurable row."""
    boundary = freeze.get("frozen_at_ms")
    raw_rows = list(rows)
    if not _plain_integer(boundary, minimum=1):
        return {
            "status": "UNMEASURABLE_INVALID_FREEZE_BOUNDARY",
            "input_count": len(raw_rows),
            "partitioned_count": 0,
            "pre_freeze": [],
            "post_freeze": [],
            "unknown": [
                {"row_index": index, "reason": "INVALID_FREEZE_BOUNDARY", "row": row}
                for index, row in enumerate(raw_rows)
            ],
        }
    pre: list[dict[str, Any]] = []
    post: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_rows):
        if not isinstance(raw, Mapping):
            unknown.append({"row_index": index, "reason": "INVALID_ROW", "row": raw})
            continue
        row = dict(raw)
        ts = row.get(timestamp_key)
        if not _plain_integer(ts, minimum=0):
            unknown.append({"row_index": index, "reason": "INVALID_TIMESTAMP", "row": row})
            continue
        if ts > boundary:
            post.append(row)
        else:
            pre.append(row)
    return {
        "status": "PARTITIONED" if not unknown else "UNMEASURABLE_INVALID_ROWS",
        "input_count": len(raw_rows),
        "partitioned_count": len(pre) + len(post),
        "pre_freeze": pre,
        "post_freeze": post,
        "unknown": unknown,
    }


__all__ = [
    "SCHEMA",
    "REVISION_SCHEMA",
    "build_immutable_freeze_revision",
    "first_compatible_freeze",
    "first_freeze",
    "list_freezes",
    "parameter_hash",
    "reuse_or_create_freeze",
    "split_pre_post_freeze",
    "partition_pre_post_freeze",
    "verified_freeze_revision",
]


def _freeze_base(status: str, **values: Any) -> dict[str, Any]:
    return {"status": status, "paper_read_only": True, "real_execution": False, "promotion": "DISABLED_UNTIL_REVIEW", **values}


def _freeze_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _freeze_finite(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _is_sha256_digest(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in _SHA256_HEX for character in value.lower())
    )


def economic_freeze_safety_receipt(
    result: Any,
    *,
    previous_freeze: Mapping[str, Any] | None = None,
    previous_chain: Sequence[Mapping[str, Any]] = (),
    previous_previous_freeze: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(result, Mapping) and result.get("schema_version") == SCHEMA:
        valid = verified_freeze_payload(result)
        kind = "BASE_FREEZE"
    elif isinstance(result, Mapping) and result.get("schema_version") == REVISION_SCHEMA:
        valid = verified_freeze_revision(
            result,
            previous_freeze=previous_freeze,
            previous_chain=previous_chain,
            previous_previous_freeze=previous_previous_freeze,
        )
        kind = "FREEZE_REVISION"
    else:
        valid = False
        kind = "UNKNOWN_FREEZE_FORMAT"
    return _freeze_base(
        "PROVEN" if valid else "REJECTED",
        verdict="ECONOMIC_FREEZE_SAFE" if valid else "ECONOMIC_FREEZE_UNSAFE",
        freeze_kind=kind,
        fail_closed=not valid,
    )


def freeze_required_field_receipt(row: Mapping[str, Any], *, field: str) -> dict[str, Any]:
    valid = isinstance(row, Mapping) and isinstance(field, str) and bool(field) and row.get(field) not in (None, "")
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_FIELD_PRESENT" if valid else "FREEZE_FIELD_MISSING", field=field, fail_closed=not valid)


def freeze_null_field_receipt(row: Mapping[str, Any], *, field: str) -> dict[str, Any]:
    valid = isinstance(row, Mapping) and isinstance(field, str) and bool(field) and row.get(field) is not None
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_FIELD_NON_NULL" if valid else "FREEZE_FIELD_NULL", field=field, fail_closed=not valid)


def freeze_field_type_receipt(row: Mapping[str, Any], *, field: str, expected_type: type) -> dict[str, Any]:
    valid = isinstance(row, Mapping) and isinstance(expected_type, type) and isinstance(row.get(field), expected_type)
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_FIELD_TYPE_VALID" if valid else "FREEZE_FIELD_TYPE_INVALID", field=field, fail_closed=not valid)


def freeze_finite_receipt(value: Any) -> dict[str, Any]:
    valid = _freeze_finite(value)
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_VALUE_FINITE" if valid else "FREEZE_VALUE_NON_FINITE", value=float(value) if valid else None, fail_closed=not valid)


def freeze_cutoff_receipt(*, event_ts_ms: Any, cutoff_ts_ms: Any) -> dict[str, Any]:
    valid = _freeze_integer(event_ts_ms) and _freeze_integer(cutoff_ts_ms) and event_ts_ms <= cutoff_ts_ms
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_EVENT_WITHIN_CUTOFF" if valid else "FREEZE_EVENT_AFTER_CUTOFF", fail_closed=not valid)


def freeze_age_receipt(*, event_ts_ms: Any, oldest_allowed_ts_ms: Any) -> dict[str, Any]:
    valid = _freeze_integer(event_ts_ms) and _freeze_integer(oldest_allowed_ts_ms) and event_ts_ms >= oldest_allowed_ts_ms
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_EVENT_AGE_VALID" if valid else "FREEZE_EVENT_TOO_OLD", fail_closed=not valid)


def freeze_duplicate_receipt(*, event_ids: Iterable[Any]) -> dict[str, Any]:
    values = list(event_ids)
    valid = bool(values) and all(str(value).strip() for value in values) and len(values) == len(set(values))
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_EVENTS_UNIQUE" if valid else "FREEZE_EVENT_DUPLICATE_OR_EMPTY", fail_closed=not valid)


def freeze_retry_receipt(*, attempts: Any, max_attempts: Any, checkpoint_saved: bool) -> dict[str, Any]:
    valid = _freeze_integer(attempts) and _freeze_integer(max_attempts) and 1 <= attempts <= max_attempts and checkpoint_saved is True
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_RETRY_BOUNDED" if valid else "FREEZE_RETRY_UNSAFE", fail_closed=not valid)


def freeze_replay_receipt(*, outputs: Sequence[Any]) -> dict[str, Any]:
    valid = bool(outputs) and len({repr(value) for value in outputs}) == 1
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_REPLAY_DETERMINISTIC" if valid else "FREEZE_REPLAY_DIVERGED", fail_closed=not valid)


def freeze_fill_duplicate_receipt(*, fill_ids: Sequence[Any]) -> dict[str, Any]:
    valid = bool(fill_ids) and all(str(value).strip() for value in fill_ids) and len(fill_ids) == len(set(fill_ids))
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_FILLS_UNIQUE" if valid else "FREEZE_FILL_DUPLICATED", fail_closed=not valid)


def freeze_partition_receipt(*, train_ids: Sequence[Any], oos_ids: Sequence[Any], forward_ids: Sequence[Any]) -> dict[str, Any]:
    train, oos, forward = set(train_ids), set(oos_ids), set(forward_ids)
    valid = bool(train) and bool(oos) and bool(forward) and not (train & oos or train & forward or oos & forward)
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_PARTITIONS_DISJOINT" if valid else "FREEZE_PARTITIONS_OVERLAP", fail_closed=not valid)


def freeze_holdout_receipt(*, tuned_on_holdout: bool, holdout_locked: bool) -> dict[str, Any]:
    valid = tuned_on_holdout is False and holdout_locked is True
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_HOLDOUT_LOCKED" if valid else "FREEZE_HOLDOUT_CONTAMINATED", fail_closed=not valid)


def freeze_embargo_receipt(*, gap_ms: Any, required_gap_ms: Any) -> dict[str, Any]:
    valid = _freeze_integer(gap_ms) and _freeze_integer(required_gap_ms) and gap_ms >= 0 and gap_ms >= required_gap_ms
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_EMBARGO_SUFFICIENT" if valid else "FREEZE_EMBARGO_INSUFFICIENT", fail_closed=not valid)


def freeze_trials_receipt(*, trials: Any, recorded_trials: Any) -> dict[str, Any]:
    valid = _freeze_integer(trials) and _freeze_integer(recorded_trials) and trials > 0 and recorded_trials == trials
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_TRIALS_RECORDED" if valid else "FREEZE_TRIALS_MISSING", fail_closed=not valid)


def freeze_effect_size_receipt(*, trade_count: Any, gain: Any, minimum_trades: Any = 2) -> dict[str, Any]:
    valid = _freeze_integer(trade_count) and _freeze_integer(minimum_trades) and _freeze_finite(gain) and trade_count >= minimum_trades
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_EFFECT_NOT_SINGLE_TRADE" if valid else "FREEZE_EFFECT_UNDERPOWERED", fail_closed=not valid)


def freeze_wallet_independence_receipt(*, wallet_ids: Sequence[Any], max_correlation: Any) -> dict[str, Any]:
    valid = bool(wallet_ids) and len(wallet_ids) == len(set(wallet_ids)) and _freeze_finite(max_correlation) and 0 <= float(max_correlation) < 1
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_WALLETS_INDEPENDENT" if valid else "FREEZE_WALLETS_CORRELATED", fail_closed=not valid)


def freeze_hash_receipt(*, code_sha_before: Any, code_sha_after: Any, data_sha_before: Any, data_sha_after: Any) -> dict[str, Any]:
    valid = all(isinstance(value, str) and bool(value.strip()) for value in (code_sha_before, code_sha_after, data_sha_before, data_sha_after)) and code_sha_before == code_sha_after and data_sha_before == data_sha_after
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_HASHES_UNCHANGED" if valid else "FREEZE_HASHES_CHANGED", fail_closed=not valid)


def freeze_forward_cutoff_receipt(*, forward_ts_ms: Any, cutoff_ts_ms: Any) -> dict[str, Any]:
    valid = _freeze_integer(forward_ts_ms) and _freeze_integer(cutoff_ts_ms) and forward_ts_ms > cutoff_ts_ms
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_FORWARD_AFTER_CUTOFF" if valid else "FREEZE_FORWARD_BEFORE_CUTOFF", fail_closed=not valid)


def freeze_pessimistic_edge_receipt(*, gross_edge: Any, slippage: Any, fees: Any) -> dict[str, Any]:
    gross = float(gross_edge) if _freeze_finite(gross_edge) else None
    slip = float(slippage) if _freeze_finite(slippage) else None
    fee = float(fees) if _freeze_finite(fees) else None
    valid = gross is not None and slip is not None and fee is not None and gross - slip - fee > 0
    return _freeze_base("PROVEN" if valid else "REJECTED", verdict="FREEZE_EDGE_SURVIVES_COSTS" if valid else "FREEZE_EDGE_ERASED_BY_COSTS", fail_closed=not valid)


__all__ += [
    "economic_freeze_safety_receipt", "freeze_required_field_receipt", "freeze_null_field_receipt",
    "freeze_field_type_receipt", "freeze_finite_receipt", "freeze_cutoff_receipt", "freeze_age_receipt",
    "freeze_duplicate_receipt", "freeze_retry_receipt", "freeze_replay_receipt", "freeze_fill_duplicate_receipt",
    "freeze_partition_receipt", "freeze_holdout_receipt", "freeze_embargo_receipt", "freeze_trials_receipt",
    "freeze_effect_size_receipt", "freeze_wallet_independence_receipt", "freeze_hash_receipt",
    "freeze_forward_cutoff_receipt", "freeze_pessimistic_edge_receipt",
]
