"""Pure identity, coverage, and durable-write helpers for Copy-Vault checkpoints."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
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

def coverage_receipt(counters: Mapping[str, Any], *, expected_lines: int) -> dict[str, Any]:
    """Summarize exact checkpoint coverage without assuming missing lines."""
    if isinstance(expected_lines, bool) or not isinstance(expected_lines, int) or expected_lines < 0:
        return {"status": "UNMEASURABLE", "reason": "EXPECTED_LINES_INVALID", "paper_read_only": True}
    required = (
        "complete_lines", "checkpoints_captured", "reconnect_backfill_blocked",
        "invalid_rejected", "input_rotations", "checkpoints_expired",
        "pending_overflow_rejected",
    )
    values = {name: counters.get(name) for name in required}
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
        # Compteur absent des états antérieurs : absence = 0; présent mais invalide = reçu non prouvé.
        + (writer_outages if writer_outages_valid else 0)
    )
    if not complete_counters:
        reason = "COUNTERS_INCOMPLETE_OR_INVALID"
    elif actual != expected_lines:
        reason = "COMPLETE_LINES_MISMATCH"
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
        "gap_count": gaps,
        "paper_read_only": True,
        "real_execution": False,
    }

def _trim(values: list[str], limit: int) -> list[str]:
    return values[-max(1, int(limit)) :]

def _valid_state_nonnegative_int(value: Any) -> bool:
    return type(value) is int and value >= 0
