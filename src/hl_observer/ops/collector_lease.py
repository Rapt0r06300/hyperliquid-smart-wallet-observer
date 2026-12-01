"""Bounded leases for standalone read-only collection campaigns.

The normal launcher owns collectors through its session marker.  Economic
evidence campaigns can run without the UI, but they must never create immortal
background processes.  A lease gives those campaigns an explicit owner and an
expiry while preserving the launcher's existing anti-orphan contract.
"""

from __future__ import annotations

import json
import math
import os
import secrets
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "hypersmart.collector_lease.v1"
PURPOSE = "economic_evidence_collection"
DEFAULT_RELPATH = Path("runtime") / "data" / "economic_collection_lease.json"


def _finite_number(value: object, *, field: str) -> float:
    """Return a real finite number without accepting coercible strings/bools."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    return number


def _exact_int(value: object, *, field: str, minimum: int | None = None) -> int:
    """Return an integer JSON value without truncating strings or fractions."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{field} must be >= {minimum}")
    return value


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    # Windows can deny an otherwise valid atomic replacement while a bounded
    # collector has the lease open for its short validation read. Retry only
    # errors carrying a Windows transient lock/access code. Checking winerror
    # rather than os.name keeps this deterministic and testable on every CI OS.
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in {5, 32, 33}:
                raise
            if attempt == 19:
                raise
            time.sleep(0.05)


def _read_lease_text(path: Path) -> str:
    """Read the lease, retrying only a transient Windows lock.

    The atomic writer above already retries the replacement when a collector has
    the lease open. The reader met the symmetric case on 2026-12-01 18:03:53 : under
    load, one validation read collided with the replacement and a collector alive for
    three days was stopped on ``COLLECTOR_LEASE_UNREADABLE``. Retry the same Windows
    codes, for half a second at most. A missing lease or any other error is NOT
    retried : the caller still fails closed, at once.
    """

    for attempt in range(10):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in {5, 32, 33}:
                raise
            if attempt == 9:
                raise
            time.sleep(0.05)
    raise AssertionError("unreachable")


def create_lease(
    root: str | Path,
    *,
    duration_s: float,
    now: float | None = None,
    token: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Create or replace one bounded campaign lease atomically."""

    duration_value = _finite_number(duration_s, field="duration_s")
    if not 30.0 <= duration_value <= 7 * 24 * 60 * 60:
        raise ValueError("collector lease duration must be between 30s and 7 days")
    root_path = Path(root).resolve()
    issued_s = _finite_number(time.time() if now is None else now, field="now")
    issued_at_ms = round(issued_s * 1000)
    expires_at_ms = round((issued_s + duration_value) * 1000)
    if expires_at_ms <= issued_at_ms:
        raise ValueError("collector lease expiration must be after issuance")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "purpose": PURPOSE,
        "lease_id": "lease-" + secrets.token_hex(8),
        "token": token or secrets.token_hex(24),
        "root": str(root_path),
        "issued_at_ms": issued_at_ms,
        "expires_at_ms": expires_at_ms,
        "paper_read_only": True,
        "real_execution": False,
    }
    path = root_path / DEFAULT_RELPATH
    _atomic_write(path, payload)
    return path, payload


def validate_lease(
    lease_file: str | Path,
    token: str,
    root: str | Path,
    *,
    now: float | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Validate schema, owner, root and expiry; fail closed on every anomaly."""

    if not str(lease_file or "").strip() or not str(token or "").strip():
        return False, "COLLECTOR_LEASE_MISSING", None
    try:
        path = Path(lease_file).resolve()
        payload = json.loads(_read_lease_text(path))
    except (OSError, ValueError, TypeError):
        return False, "COLLECTOR_LEASE_UNREADABLE", None
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
        return False, "COLLECTOR_LEASE_SCHEMA_INVALID", None
    if payload.get("purpose") != PURPOSE:
        return False, "COLLECTOR_LEASE_PURPOSE_INVALID", payload
    if payload.get("paper_read_only") is not True or payload.get("real_execution") is not False:
        return False, "COLLECTOR_LEASE_SAFETY_INVALID", payload
    if not secrets.compare_digest(str(payload.get("token") or ""), str(token)):
        return False, "COLLECTOR_LEASE_REPLACED", payload
    if Path(str(payload.get("root") or "")).resolve() != Path(root).resolve():
        return False, "COLLECTOR_LEASE_ROOT_MISMATCH", payload
    try:
        expires_at_ms = _exact_int(
            payload["expires_at_ms"], field="expires_at_ms", minimum=1
        )
    except (KeyError, TypeError, ValueError):
        return False, "COLLECTOR_LEASE_EXPIRY_INVALID", payload
    try:
        current_s = _finite_number(
            time.time() if now is None else now, field="now"
        )
    except ValueError:
        return False, "COLLECTOR_LEASE_CLOCK_INVALID", payload
    current_ms = round(current_s * 1000)
    if expires_at_ms <= current_ms:
        return False, "COLLECTOR_LEASE_EXPIRED", payload
    return True, "", payload


def public_lease(payload: dict[str, Any]) -> dict[str, Any]:
    """Return report-safe lease metadata without the bearer token."""

    return {key: value for key, value in payload.items() if key != "token"}


__all__ = [
    "DEFAULT_RELPATH",
    "PURPOSE",
    "SCHEMA_VERSION",
    "create_lease",
    "public_lease",
    "validate_lease",
]
