"""Fail-closed primitives for promoting vNext TRAIN-only candidates.

This module only binds immutable research evidence and tracks one-shot OOS
consumption. It has no network, exchange, signing, order, or execution surface.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from typing import Any

SCHEMA_VERSION = "hypersmart.vnext_freeze_manifest.v1"


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    material = json.dumps(
        dict(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _is_sha256(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _exact_timestamp(value: object, *, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{field} must be a positive exact integer timestamp")
    return value


def _coverage_material(window: Mapping[str, Any]) -> dict[str, Any]:
    fields = (
        "start_ms",
        "end_ms",
        "observed_start_ms",
        "observed_through_ms",
        "execution_buffer_ms",
        "dataset_sha256",
        "coverage_complete",
    )
    return {field: window.get(field) for field in fields}


def build_window_coverage_receipt(
    window: Mapping[str, Any],
    *,
    observed_start_ms: int,
    observed_through_ms: int,
    execution_buffer_ms: int,
    dataset_sha256: str,
) -> dict[str, Any]:
    """Bind an observed data-coverage interval to one frozen temporal window."""
    if not isinstance(window, Mapping):
        raise ValueError("window must be a mapping")
    start_ms = _exact_timestamp(window.get("start_ms"), field="start_ms")
    end_ms = _exact_timestamp(window.get("end_ms"), field="end_ms")
    observed_start = _exact_timestamp(observed_start_ms, field="observed_start_ms")
    observed_through = _exact_timestamp(observed_through_ms, field="observed_through_ms")
    if type(execution_buffer_ms) is not int or execution_buffer_ms < 0:
        raise ValueError("execution_buffer_ms must be a non-negative exact integer")
    if not _is_sha256(dataset_sha256):
        raise ValueError("dataset_sha256 must be a full SHA-256")
    receipt = {
        "start_ms": start_ms,
        "end_ms": end_ms,
        "observed_start_ms": observed_start,
        "observed_through_ms": observed_through,
        "execution_buffer_ms": execution_buffer_ms,
        "dataset_sha256": dataset_sha256.lower(),
        "coverage_complete": (
            observed_start <= start_ms
            and observed_through >= end_ms + execution_buffer_ms
        ),
    }
    receipt["coverage_sha256"] = _canonical_sha256(receipt)
    return receipt


def _freeze_material(
    *,
    family: str,
    candidate_sha256: str,
    dataset_sha256: str,
    config_sha256: str,
    frozen_at_ms: int,
    campaign_id: str | None = None,
) -> dict[str, Any]:
    material = {
        "schema_version": SCHEMA_VERSION,
        "family": family,
        "candidate_sha256": candidate_sha256,
        "dataset_sha256": dataset_sha256,
        "config_sha256": config_sha256,
        "frozen_at_ms": frozen_at_ms,
        "paper_read_only": True,
        "real_execution": False,
    }
    if campaign_id is not None:
        material["campaign_id"] = campaign_id
    return material


def build_freeze_manifest(
    *,
    family: str,
    freeze_candidate: Mapping[str, Any],
    dataset_fingerprint: str,
    config: Mapping[str, Any],
    frozen_at_ms: int,
    campaign_id: str | None = None,
    candidate_sha256: str | None = None,
    config_sha256: str | None = None,
) -> dict[str, Any]:
    """Bind candidate, dataset, config, family, and physical freeze time."""

    normalized_family = str(family).strip().lower()
    if not normalized_family:
        raise ValueError("family is required")
    if not _is_sha256(dataset_fingerprint):
        raise ValueError("dataset_fingerprint must be a full SHA-256")
    timestamp = _exact_timestamp(frozen_at_ms, field="frozen_at_ms")

    if campaign_id is not None and (
        not isinstance(campaign_id, str) or not campaign_id.strip()
    ):
        raise ValueError("campaign_id must be a non-empty string")
    candidate_digest = candidate_sha256 or _canonical_sha256(freeze_candidate)
    config_digest = config_sha256 or _canonical_sha256(config)
    if not _is_sha256(candidate_digest) or not _is_sha256(config_digest):
        raise ValueError("candidate/config identities must be full SHA-256 digests")
    material = _freeze_material(
        family=normalized_family,
        candidate_sha256=str(candidate_digest).lower(),
        dataset_sha256=dataset_fingerprint.lower(),
        config_sha256=str(config_digest).lower(),
        frozen_at_ms=timestamp,
        campaign_id=campaign_id.strip() if campaign_id is not None else None,
    )
    return {**material, "freeze_hash": _canonical_sha256(material)}


def verify_freeze_manifest(manifest: Mapping[str, Any]) -> bool:
    """Recompute the binding; any mutation fails closed."""

    if manifest.get("schema_version") != SCHEMA_VERSION:
        return False
    if manifest.get("paper_read_only") is not True or manifest.get("real_execution") is not False:
        return False
    family = manifest.get("family")
    if not isinstance(family, str) or not family.strip():
        return False
    for key in ("candidate_sha256", "dataset_sha256", "config_sha256", "freeze_hash"):
        if not _is_sha256(manifest.get(key)):
            return False
    try:
        timestamp = _exact_timestamp(manifest.get("frozen_at_ms"), field="frozen_at_ms")
    except ValueError:
        return False

    material = _freeze_material(
        family=family,
        candidate_sha256=str(manifest["candidate_sha256"]),
        dataset_sha256=str(manifest["dataset_sha256"]),
        config_sha256=str(manifest["config_sha256"]),
        frozen_at_ms=timestamp,
        campaign_id=(
            str(manifest["campaign_id"])
            if "campaign_id" in manifest
            else None
        ),
    )
    expected = _canonical_sha256(material)
    return hmac.compare_digest(expected, str(manifest["freeze_hash"]))


def consume_post_freeze_once(
    state: Mapping[str, Any],
    *,
    freeze_hash: str,
) -> dict[str, Any]:
    """Mark POST_FREEZE OOS consumed exactly once for one immutable freeze."""

    if not _is_sha256(freeze_hash):
        raise ValueError("freeze_hash must be a full SHA-256")
    existing = state.get("consumed_freeze_hash")
    if state.get("post_freeze_oos_consumed") is True:
        if existing == freeze_hash:
            raise RuntimeError("post-freeze OOS already consumed for freeze")
        raise RuntimeError("post-freeze OOS already consumed for a different freeze")
    if existing not in (None, freeze_hash):
        raise RuntimeError("post-freeze OOS state belongs to a different freeze")

    return {
        **dict(state),
        "post_freeze_oos_consumed": True,
        "consumed_freeze_hash": freeze_hash,
    }


def validate_temporal_disjointness(
    windows: Mapping[str, Mapping[str, Any]],
    *,
    frozen_at_ms: int,
) -> bool:
    """Verify all certification evidence windows are valid, disjoint, and post-freeze."""

    freeze = int(frozen_at_ms)
    ordered_names = ("validation", "oos", "forward", "placebo")
    normalized: list[tuple[str, int, int]] = []
    for name in ordered_names:
        window = windows.get(name)
        if not isinstance(window, Mapping):
            raise ValueError(f"missing temporal window: {name}")
        start_ms = window.get("start_ms")
        end_ms = window.get("end_ms")
        if type(start_ms) is not int or type(end_ms) is not int:
            raise ValueError(f"invalid temporal window: {name}")
        if start_ms >= end_ms:
            raise ValueError(f"invalid temporal window: {name}")
        if start_ms <= freeze:
            raise ValueError(f"{name} evidence must be strictly post-freeze")
        normalized.append((name, start_ms, end_ms))

    for previous, current in zip(normalized, normalized[1:]):
        if current[1] < previous[2]:
            raise ValueError(f"temporal overlap: {previous[0]}->{current[0]}")
    return True


def validate_candidate_cost_parity(
    champion: Mapping[str, Any],
    challenger: Mapping[str, Any],
) -> dict[str, Any]:
    """Require identical capital, quote and explicit cost configuration."""
    fields = ("capital_usd", "quote_currency", "cost_bps", "slippage_bps")
    missing = [
        field for field in fields
        if field not in champion or field not in challenger
    ]
    mismatched = [
        field for field in fields
        if field in champion and field in challenger and champion[field] != challenger[field]
    ]
    return {
        "status": "PROVEN" if not missing and not mismatched else "UNMEASURABLE",
        "cost_parity": not missing and not mismatched,
        "missing_fields": missing,
        "mismatched_fields": mismatched,
        "paper_read_only": True,
        "real_execution": False,
    }


def validate_certification_entry(
    candidate: Mapping[str, Any],
    *,
    evaluation_time_ms: int | None = None,
) -> bool:
    """Allow certification entry only after all frozen windows have observed coverage."""

    status = candidate.get("certification_status")
    if status != "CERTIFICATION_READY":
        raise ValueError(f"certification status is not eligible: {status!r}")
    freeze_hash = candidate.get("freeze_hash")
    if not _is_sha256(freeze_hash):
        raise ValueError("certification requires a full freeze_hash")
    freeze_manifest = candidate.get("freeze_manifest")
    if not isinstance(freeze_manifest, Mapping):
        raise ValueError("certification requires freeze_manifest")
    if not verify_freeze_manifest(freeze_manifest):
        raise ValueError("certification requires a valid freeze_manifest")
    manifest_freeze_hash = freeze_manifest.get("freeze_hash")
    if not _is_sha256(manifest_freeze_hash) or not hmac.compare_digest(
        str(manifest_freeze_hash), str(freeze_hash)
    ):
        raise ValueError("certification freeze_hash must match freeze_manifest")

    observed_dataset = candidate.get("observed_dataset_sha256")
    observed_config = candidate.get("observed_config_sha256")
    if not _is_sha256(observed_dataset):
        raise ValueError("certification requires a full observed_dataset_sha256")
    if not _is_sha256(observed_config):
        raise ValueError("certification requires a full observed_config_sha256")
    if not hmac.compare_digest(str(observed_dataset), str(freeze_manifest["dataset_sha256"])):
        raise ValueError("certification dataset fingerprint changed after freeze")
    if not hmac.compare_digest(str(observed_config), str(freeze_manifest["config_sha256"])):
        raise ValueError("certification config fingerprint changed after freeze")

    consumed_freeze_hash = candidate.get("consumed_freeze_hash")
    if not _is_sha256(consumed_freeze_hash):
        raise ValueError("certification requires a full consumed_freeze_hash")
    if not hmac.compare_digest(str(consumed_freeze_hash), str(freeze_hash)):
        raise ValueError("certification consumed_freeze_hash must match freeze_hash")
    if candidate.get("post_freeze_oos_consumed") is not True:
        raise ValueError("certification requires consumed post-freeze OOS")
    if candidate.get("paper_read_only") is not True:
        raise ValueError("certification requires paper_read_only=True")
    if candidate.get("real_execution") is not False:
        raise ValueError("certification requires real_execution=False")
    windows = candidate.get("temporal_windows")
    if not isinstance(windows, Mapping):
        raise ValueError("certification requires temporal_windows")
    try:
        frozen_at_ms = _exact_timestamp(candidate.get("frozen_at_ms"), field="frozen_at_ms")
        manifest_frozen_at_ms = _exact_timestamp(
            freeze_manifest.get("frozen_at_ms"), field="manifest.frozen_at_ms"
        )
    except ValueError as exc:
        raise ValueError("certification requires exact positive freeze timestamps") from exc
    if frozen_at_ms != manifest_frozen_at_ms:
        raise ValueError("certification frozen_at_ms must match freeze_manifest")
    validate_temporal_disjointness(windows, frozen_at_ms=frozen_at_ms)

    current_evaluation_ms = (
        time.time_ns() // 1_000_000
        if evaluation_time_ms is None
        else _exact_timestamp(evaluation_time_ms, field="evaluation_time_ms")
    )
    evaluated_at_ms = _exact_timestamp(
        candidate.get("evaluated_at_ms"), field="evaluated_at_ms"
    )
    if evaluated_at_ms > current_evaluation_ms:
        raise ValueError("certification evaluated_at_ms is in the future")
    for name in ("validation", "oos", "forward", "placebo"):
        window = windows.get(name)
        if not isinstance(window, Mapping):
            raise ValueError(f"missing temporal window: {name}")
        start_ms = window.get("start_ms")
        end_ms = window.get("end_ms")
        observed_start = window.get("observed_start_ms")
        observed_through = window.get("observed_through_ms")
        buffer_ms = window.get("execution_buffer_ms")
        if (
            type(start_ms) is not int
            or type(end_ms) is not int
            or type(observed_start) is not int
            or type(observed_through) is not int
            or type(buffer_ms) is not int
            or buffer_ms < 0
        ):
            raise ValueError(f"{name} observation coverage timestamps are incomplete")
        if window.get("coverage_complete") is not True:
            raise ValueError(f"{name} observation coverage is incomplete")
        if observed_start > start_ms:
            raise ValueError(f"{name} observation starts after the frozen window")
        if observed_through < end_ms + buffer_ms:
            raise ValueError(f"{name} observation execution buffer is incomplete")
        if observed_through > evaluated_at_ms:
            raise ValueError(f"{name} observation extends beyond evaluation time")
        if window.get("dataset_sha256") != observed_dataset:
            raise ValueError(f"{name} observation dataset fingerprint mismatch")
        coverage_digest = window.get("coverage_sha256")
        if not _is_sha256(coverage_digest) or not hmac.compare_digest(
            str(coverage_digest), _canonical_sha256(_coverage_material(window))
        ):
            raise ValueError(f"{name} observation coverage receipt is invalid")

    for field in (
        "costs_complete",
        "liquidability_complete",
        "provenance_complete",
        "positions_flat",
        "economic_reconciliation_ok",
        "validation_without_recalibration",
        "temporal_disjointness_ok",
        "forward_post_freeze_complete",
        "placebo_complete",
    ):
        if candidate.get(field) is not True:
            raise ValueError(f"certification requires {field}=True")
    return True


__all__ = [
    "SCHEMA_VERSION",
    "build_freeze_manifest",
    "build_window_coverage_receipt",
    "consume_post_freeze_once",
    "validate_candidate_cost_parity",
    "validate_certification_entry",
    "validate_temporal_disjointness",
    "verify_freeze_manifest",
]
