"""Pure identity, coverage, and durable-write helpers for Copy-Vault checkpoints."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hl_observer.collection.vault_fills_backfill import canonical_fill_id
from hl_observer.ops.echec_silencieux import noter as _noter_echec


def _snapshot_marker(fill: Mapping[str, Any]) -> Any:
    markers = [
        fill[name]
        for name in ("isSnapshot", "is_snapshot")
        if name in fill
    ]
    if not markers or any(type(marker) is not bool for marker in markers):
        return None
    if len(set(markers)) != 1:
        return None
    return markers[0]

def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(8):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        try:
            temporary.unlink()
        except OSError as exc:
            _noter_echec("collection/copy_vault_checkpoint_tail.py:temporary_unlink", exc)

def _event_identity(fill: Mapping[str, Any]) -> str:
    return canonical_fill_id(fill)

def valid_checkpoint_stage(stage: Any) -> bool:
    """Accept only the checkpoint stages emitted by the Copy-Vault collector."""
    if stage in {"REFERENCE", "ENTRY"}:
        return True
    if not isinstance(stage, str) or not stage.startswith("EXIT_"):
        return False
    suffix = stage[5:]
    return suffix.isascii() and suffix.isdecimal() and int(suffix) > 0


def record_checkpoint_stage(
    state: dict[str, Any], *, stage: str, outcome: str, count: int = 1,
) -> None:
    """Durably account for planned, captured, expired, or overflowed target IDs by stage."""
    if not valid_checkpoint_stage(stage):
        raise ValueError(f"checkpoint stage invalid: {stage!r}")
    if outcome not in {"planned", "captured", "expired", "overflow"}:
        raise ValueError(f"checkpoint outcome invalid: {outcome!r}")
    if type(count) is not int or count < 0:
        raise ValueError("checkpoint count must be a nonnegative integer")
    stages = state.setdefault("checkpoint_stage_counts", {})
    if not isinstance(stages, dict):
        raise ValueError("checkpoint stage accounting is invalid")
    counts = stages.setdefault(stage, {
        "planned": 0, "captured": 0, "expired": 0, "overflow": 0,
    })
    if not isinstance(counts, dict):
        raise ValueError("checkpoint stage accounting is invalid")
    counts[outcome] = int(counts.get(outcome, 0)) + count


def coverage_receipt(
    counters: Mapping[str, Any],
    *,
    expected_lines: int | None,
    input_read_status: str = "READABLE_EOF",
    pending_checkpoints: Sequence[Mapping[str, Any]] | None = None,
    checkpoint_stage_counts: Mapping[str, Any] | None = None,
    stage_accounting_complete: bool = True,
) -> dict[str, Any]:
    """Summarize input readability and reconcile every planned target by stage.

    ``expected_lines=None`` is used by a tailing reader: the same pass cannot use its
    own consumed-line counter as an independent expected value. In that case the
    read-status and byte-cursor checks are the evidence for a complete read.
    """
    if expected_lines is not None and (
        isinstance(expected_lines, bool)
        or not isinstance(expected_lines, int)
        or expected_lines < 0
    ):
        return {"status": "UNMEASURABLE", "reason": "EXPECTED_LINES_INVALID", "paper_read_only": True}
    required = (
        "complete_lines", "checkpoints_captured", "reconnect_backfill_blocked",
        "invalid_rejected", "input_rotations", "checkpoints_expired",
        "pending_overflow_rejected", "stale_rejected", "out_of_order_rejected",
        "input_read_errors",
    )
    optional = {"stale_rejected", "out_of_order_rejected", "input_read_errors"}
    values = {
        name: counters.get(name, 0) if name in optional else counters.get(name)
        for name in required
    }
    actual = values["complete_lines"]
    captured = values["checkpoints_captured"]
    if any(type(value) is not int or value < 0 for value in (actual, captured)):
        return {"status": "UNMEASURABLE", "reason": "COUNTER_INVALID", "paper_read_only": True}
    writer_outages = counters.get("writer_outages", 0)
    writer_outages_valid = type(writer_outages) is int and writer_outages >= 0
    complete_counters = (
        all(type(value) is int and value >= 0 for value in values.values())
        and writer_outages_valid
    )
    valid_incidents = {
        name: value if type(value) is int and value >= 0 else 0
        for name, value in values.items()
        if name not in ("complete_lines", "checkpoints_captured")
    }
    # Une rotation incrémente aussi reconnect_backfill_blocked : compter
    # l'incident une seule fois, sans masquer les expirations et débordements.
    gaps = (
        max(valid_incidents["reconnect_backfill_blocked"], valid_incidents["input_rotations"])
        + valid_incidents["invalid_rejected"]
        + valid_incidents["checkpoints_expired"]
        + valid_incidents["pending_overflow_rejected"]
        + valid_incidents["stale_rejected"]
        + valid_incidents["out_of_order_rejected"]
        + valid_incidents["input_read_errors"]
        # Compteur absent des états antérieurs : absence = 0; présent mais invalide = reçu non prouvé.
        + (writer_outages if writer_outages_valid else 0)
    )
    pending = list(pending_checkpoints) if pending_checkpoints is not None else None
    stage_reason: str | None = None
    if not stage_accounting_complete:
        stage_reason = "STAGE_ACCOUNTING_MIGRATION_REQUIRED"
    elif checkpoint_stage_counts is not None:
        if pending is None:
            stage_reason = "PENDING_TARGETS_UNAVAILABLE"
        else:
            pending_ids: set[str] = set()
            pending_by_stage: dict[str, int] = {}
            for target in pending:
                if not isinstance(target, Mapping):
                    stage_reason = "PENDING_TARGET_INVALID"
                    break
                target_id, stage = target.get("checkpoint_id"), target.get("stage")
                if not isinstance(target_id, str) or not target_id or not valid_checkpoint_stage(stage):
                    stage_reason = "PENDING_TARGET_INVALID"
                    break
                if target_id in pending_ids:
                    stage_reason = "PENDING_TARGET_DUPLICATE"
                    break
                pending_ids.add(target_id)
                pending_by_stage[stage] = pending_by_stage.get(stage, 0) + 1
            captured_total = expired_total = overflow_total = 0
            if stage_reason is None:
                if not isinstance(checkpoint_stage_counts, Mapping):
                    stage_reason = "STAGE_ACCOUNTING_INVALID"
                else:
                    all_stages = set(checkpoint_stage_counts) | set(pending_by_stage)
                    for stage in all_stages:
                        counts = checkpoint_stage_counts.get(stage)
                        if not valid_checkpoint_stage(stage) or not isinstance(counts, Mapping):
                            stage_reason = "STAGE_ACCOUNTING_INVALID"
                            break
                        stage_values = [
                            counts.get(name)
                            for name in ("planned", "captured", "expired", "overflow")
                        ]
                        if any(type(value) is not int or value < 0 for value in stage_values):
                            stage_reason = "STAGE_ACCOUNTING_INVALID"
                            break
                        planned, captured_stage, expired_stage, overflow_stage = stage_values
                        if planned != (
                            captured_stage + expired_stage + overflow_stage
                            + pending_by_stage.get(stage, 0)
                        ):
                            stage_reason = "STAGE_TARGETS_UNRECONCILED"
                            break
                        captured_total += captured_stage
                        expired_total += expired_stage
                        overflow_total += overflow_stage
            if stage_reason is None and (
                captured_total != captured
                or expired_total != values["checkpoints_expired"]
                or overflow_total != values["pending_overflow_rejected"]
            ):
                stage_reason = "STAGE_TOTALS_MISMATCH"
    if not complete_counters:
        reason = "COUNTERS_INCOMPLETE_OR_INVALID"
    elif expected_lines is not None and actual != expected_lines:
        reason = "COMPLETE_LINES_MISMATCH"
    elif input_read_status != "READABLE_EOF":
        reason = f"INPUT_NOT_FULLY_READ:{input_read_status}"
    elif stage_reason is not None:
        reason = stage_reason
    elif pending:
        reason = "CHECKPOINTS_PENDING"
    elif gaps:
        reason = "GAPS_PRESENT"
    else:
        reason = None
    return {
        "status": "PROVEN" if reason is None else "UNMEASURABLE",
        "reason": reason,
        "expected_lines": expected_lines,
        "complete_lines": actual,
        "checkpoints_captured": captured,
        "pending_checkpoints": len(pending) if pending is not None else None,
        "input_read_status": input_read_status,
        "stage_accounting_complete": stage_accounting_complete,
        "gap_count": gaps,
        "paper_read_only": True,
        "real_execution": False,
    }

def _trim(values: list[str], limit: int) -> list[str]:
    return values[-max(1, int(limit)) :]

def _valid_state_nonnegative_int(value: Any) -> bool:
    return type(value) is int and value >= 0
