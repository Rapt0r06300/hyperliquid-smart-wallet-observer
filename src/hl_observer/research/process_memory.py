"""Append-only offline process memory for Codex Discovery V3.2.

The records stored here are research guidance only. They never certify economic
performance and this module performs no network or exchange I/O.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from hl_observer.alerts.durability import SingleWriterFileLock, WriterBusy
from hl_observer.research.hypothesis_ledger import FAMILIES, validate_record

SCHEMA_VERSION = 1
OUTCOMES = frozenset({"SUCCESS", "FAILURE", "NEUTRAL", "BLOCKED"})
PROVENANCE = frozenset({"runtime", "historical"})
_HIGH_CONFIDENCE = 0.90
_HIGH_EVIDENCE = 5
_POSITIVE_BOOST_CAP = 0.25
_CONSTRAINT_PREFIX = "constraint:"
_SEMANTIC_GRID_PREFIX = "semantic-grid:"
_CONSTRAINT_FIELDS = frozenset(
    {
        "event",
        "context",
        "data_surface",
        "temporal_operator",
        "regime",
        "target",
        "execution",
    }
)
_SEMANTIC_GRID_FIELDS = ("event", "data_surface", "target", "execution")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SOURCE_BINDING_FIELDS = (
    "source_record_id",
    "source_experiment_ids",
    "source_independent_utc_days",
    "source_record_sha256",
)
_TERMINAL_LEDGER_STAGES = frozenset({"BLOCKED", "REJECTED", "EXPLOIT", "FREEZE"})


class ProcessMemoryValidationError(ValueError):
    """Raised when a V3.2 process-memory record is malformed."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _text(value: Any, name: str, *, optional: bool = False, max_len: int = 2000) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ProcessMemoryValidationError(f"{name} must be a non-empty string")
    normalized = " ".join(value.split())
    if len(normalized) > max_len:
        raise ProcessMemoryValidationError(f"{name} exceeds {max_len} characters")
    return normalized


def _strings(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray, Mapping)):
        raw = list(value)
    else:
        raise ProcessMemoryValidationError(f"{name} must be a string or list of strings")
    output: list[str] = []
    seen: set[str] = set()
    for item in raw:
        normalized = _text(item, name, max_len=500)
        assert normalized is not None
        key = normalized.casefold()
        if key not in seen:
            seen.add(key)
            output.append(normalized)
    output.sort(key=str.casefold)
    return output


def _timestamp(value: Any) -> str:
    text = _text(value or _utc_now(), "created_at_utc", max_len=64)
    assert text is not None
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ProcessMemoryValidationError("created_at_utc must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ProcessMemoryValidationError("created_at_utc must include a timezone")
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def validate_process_record(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize one process-memory record."""
    if not isinstance(payload, Mapping):
        raise ProcessMemoryValidationError("record must be a JSON object")
    if payload.get("schema_version", SCHEMA_VERSION) != SCHEMA_VERSION:
        raise ProcessMemoryValidationError(f"schema_version must be {SCHEMA_VERSION}")

    family = payload.get("family")
    if family not in FAMILIES:
        raise ProcessMemoryValidationError(f"family must be one of {sorted(FAMILIES)}")
    outcome = payload.get("outcome")
    if outcome not in OUTCOMES:
        raise ProcessMemoryValidationError(f"outcome must be one of {sorted(OUTCOMES)}")
    provenance = payload.get("provenance")
    if provenance not in PROVENANCE:
        raise ProcessMemoryValidationError(
            f"provenance must be one of {sorted(PROVENANCE)}"
        )

    evidence_count = payload.get("evidence_count", 0)
    if (
        not isinstance(evidence_count, int)
        or isinstance(evidence_count, bool)
        or evidence_count < 0
    ):
        raise ProcessMemoryValidationError("evidence_count must be a non-negative integer")
    confidence = payload.get("confidence", 0.0)
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not math.isfinite(float(confidence))
        or not 0.0 <= float(confidence) <= 1.0
    ):
        raise ProcessMemoryValidationError("confidence must be finite and between 0 and 1")
    certifying = payload.get("certifying", False)
    if not isinstance(certifying, bool):
        raise ProcessMemoryValidationError("certifying must be boolean")
    if certifying:
        raise ProcessMemoryValidationError("process memory is guidance only and cannot certify")

    record_id = _text(payload.get("record_id") or f"PM-{uuid.uuid4().hex}", "record_id", max_len=160)
    mechanism = _text(payload.get("mechanism_signature"), "mechanism_signature", max_len=1000)
    change_motif = _text(payload.get("change_motif"), "change_motif", max_len=1000)
    failure_reason = _text(payload.get("failure_reason"), "failure_reason", optional=True)
    success_evidence = _text(payload.get("success_evidence"), "success_evidence", optional=True)
    assert record_id is not None and mechanism is not None and change_motif is not None
    if outcome in {"FAILURE", "BLOCKED"} and failure_reason is None:
        raise ProcessMemoryValidationError(
            "failure_reason is required for FAILURE or BLOCKED outcomes"
        )
    if outcome == "SUCCESS" and success_evidence is None:
        raise ProcessMemoryValidationError("success_evidence is required for SUCCESS outcomes")

    normalized = {
        "schema_version": SCHEMA_VERSION,
        "record_id": record_id,
        "created_at_utc": _timestamp(payload.get("created_at_utc")),
        "family": family,
        "mechanism_signature": mechanism,
        "context": _strings(payload.get("context", []), "context"),
        "change_motif": change_motif,
        "outcome": outcome,
        "evidence_count": evidence_count,
        "confidence": round(float(confidence), 6),
        "failure_reason": failure_reason,
        "success_evidence": success_evidence,
        "provenance": provenance,
        "certifying": False,
        "retest_condition": _text(
            payload.get("retest_condition"), "retest_condition", optional=True
        ),
    }
    binding_present = [payload.get(name) is not None for name in _SOURCE_BINDING_FIELDS]
    if any(binding_present) and not all(binding_present):
        raise ProcessMemoryValidationError("source record binding fields must be provided together")
    if all(binding_present):
        source_record_id = _text(payload["source_record_id"], "source_record_id", max_len=160)
        source_experiment_ids = _strings(payload["source_experiment_ids"], "source_experiment_ids")
        source_days = _utc_days(payload["source_independent_utc_days"], "source_independent_utc_days")
        digest = payload["source_record_sha256"]
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise ProcessMemoryValidationError("source_record_sha256 must be a lowercase SHA-256 digest")
        if provenance != "runtime" or family != "copy_vault":
            raise ProcessMemoryValidationError("ledger-bound learning must be runtime Copy-Vault memory")
        if evidence_count != len(source_days):
            raise ProcessMemoryValidationError("evidence_count must equal distinct bound UTC days")
        if outcome == "BLOCKED":
            if source_experiment_ids or source_days or evidence_count != 0:
                raise ProcessMemoryValidationError("BLOCKED learning must have zero experiment and day evidence")
            if "source_attempt_ids" in payload:
                normalized["source_attempt_ids"] = _strings(payload["source_attempt_ids"], "source_attempt_ids")
        elif outcome in {"SUCCESS", "FAILURE"} and (
            not source_experiment_ids or not source_days
        ):
            raise ProcessMemoryValidationError(
                "SUCCESS/FAILURE learning requires experiment and UTC day evidence"
            )
        normalized.update(
            {
                "source_record_id": source_record_id,
                "source_experiment_ids": source_experiment_ids,
                "source_independent_utc_days": source_days,
                "source_record_sha256": digest,
            }
        )
    return normalized


def _utc_days(value: Any, name: str) -> list[str]:
    if not isinstance(value, list):
        raise ProcessMemoryValidationError(f"{name} must be a list of ISO UTC dates")
    output: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ProcessMemoryValidationError(f"{name} must contain ISO UTC dates")
        try:
            parsed = date.fromisoformat(item)
        except ValueError as exc:
            raise ProcessMemoryValidationError(f"{name} must contain ISO UTC dates") from exc
        if parsed.isoformat() != item:
            raise ProcessMemoryValidationError(f"{name} must contain canonical YYYY-MM-DD dates")
        output.append(item)
    if len(set(output)) != len(output):
        raise ProcessMemoryValidationError(f"{name} must not contain duplicate UTC dates")
    return sorted(output)


def _check_record_identity(
    record: Mapping[str, Any], record_ids: set[str], source_ids: set[str]
) -> None:
    """Reject duplicate lessons before they can influence research ranking."""
    record_id = record["record_id"]
    if record_id in record_ids:
        raise ProcessMemoryValidationError(f"duplicate record_id {record_id}")
    source_id = record.get("source_record_id")
    if source_id is not None and source_id in source_ids:
        raise ProcessMemoryValidationError(f"duplicate source_record_id {source_id}")
    record_ids.add(record_id)
    if source_id is not None:
        source_ids.add(source_id)


def load_process_records(path: str | Path, family: str | None = None) -> list[dict[str, Any]]:
    """Load validated JSONL process memory, optionally filtering by canonical family."""
    if family is not None and family not in FAMILIES:
        raise ProcessMemoryValidationError(f"family must be one of {sorted(FAMILIES)}")
    target = Path(path)
    if not target.exists():
        return []
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    sources: set[str] = set()
    for line_number, line in enumerate(target.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ProcessMemoryValidationError(
                f"invalid JSON at process-memory line {line_number}"
            ) from exc
        record = validate_process_record(payload)
        try:
            _check_record_identity(record, seen, sources)
        except ProcessMemoryValidationError as exc:
            raise ProcessMemoryValidationError(f"{exc} at line {line_number}") from exc
        if family is None or record["family"] == family:
            records.append(record)
    return records


def combine_process_records(
    *sources: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Combine validated sources while rejecting duplicate lesson and source IDs."""
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    source_ids: set[str] = set()
    for source in sources:
        for raw in source:
            record = validate_process_record(raw)
            _check_record_identity(record, seen, source_ids)
            output.append(record)
    return output


def append_process_record(path: str | Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and durably append one record under the shared writer lock."""
    record = validate_process_record(payload)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(
        record,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    lock_path = target.with_name(f".{target.name}.lock")
    try:
        with SingleWriterFileLock(lock_path):
            existing_records = load_process_records(target)
            existing_ids = {item["record_id"] for item in existing_records}
            if record["record_id"] in existing_ids:
                raise ProcessMemoryValidationError(
                    f"record_id already exists: {record['record_id']}"
                )
            source_id = record.get("source_record_id")
            if source_id is not None and any(
                item.get("source_record_id") == source_id for item in existing_records
            ):
                raise ProcessMemoryValidationError(
                    f"source record already has a runtime memory binding: {source_id}"
                )
            separator = b""
            if target.exists() and target.stat().st_size > 0:
                with target.open("rb") as existing_handle:
                    existing_handle.seek(-1, os.SEEK_END)
                    if existing_handle.read(1) not in {b"\n", b"\r"}:
                        separator = b"\n"
            descriptor = os.open(target, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o666)
            try:
                pending = memoryview(separator + encoded + b"\n")
                while pending:
                    written = os.write(descriptor, pending)
                    if written <= 0:
                        raise OSError("short write while appending process memory")
                    pending = pending[written:]
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    except WriterBusy as exc:
        raise ProcessMemoryValidationError("process-memory writer lock is already held") from exc
    return record


def source_record_sha256(source_record: Mapping[str, Any]) -> str:
    """Hash the canonical, validated ledger representation used for a lesson."""
    normalized = validate_record(source_record)
    canonical = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _learning_eligibility(source_record: Mapping[str, Any], outcome: str) -> tuple[bool, str]:
    stage = source_record["stage"]
    verdict = (source_record.get("verdict") or "").strip().upper()
    experiment_ids = source_record["experiment_ids"]
    progress = source_record["economic_progress"]
    days = progress.get("independent_utc_days", [])
    if not isinstance(days, list):
        return False, "INVALID_INDEPENDENT_UTC_DAYS"
    try:
        normalized_days = _utc_days(days, "economic_progress.independent_utc_days")
    except ProcessMemoryValidationError:
        return False, "INVALID_INDEPENDENT_UTC_DAYS"

    if source_record["family"] != "copy_vault":
        return False, "DISABLED_FAMILY"
    if outcome == "BLOCKED":
        if stage != "BLOCKED":
            return False, "BLOCKED_REQUIRES_BLOCKED_STAGE"
        if verdict not in {
            "MORE_DATA",
            "UNMEASURABLE",
            "NO_GO_MORE_DATA",
            "NO_GO_UNMEASURABLE",
        }:
            return False, "BLOCKED_REQUIRES_MORE_DATA_OR_UNMEASURABLE_VERDICT"
        if normalized_days:
            return False, "BLOCKED_SOURCE_HAS_INDEPENDENT_UTC_DAYS"
        return True, "ELIGIBLE_BLOCKED"
    if outcome == "FAILURE":
        if stage != "REJECTED":
            return False, "FAILURE_REQUIRES_REJECTED_STAGE"
        if not verdict:
            return False, "FAILURE_REQUIRES_REJECTION_VERDICT"
        unresolved_verdict = any(
            marker in verdict
            for marker in (
                "INSUFFICIENT",
                "MORE_DATA",
                "UNMEASURABLE",
                "LOW_SAMPLE",
                "PENDING",
                "NO_GO",
                "PROMISING",
                "PROVEN",
                "TRAIN_ELIGIBLE",
            )
        )
        if unresolved_verdict:
            return False, "FAILURE_VERDICT_IS_PROVISIONAL_OR_INSUFFICIENT"
        if not experiment_ids:
            return False, "FAILURE_REQUIRES_EXPERIMENT_IDS"
        if not normalized_days:
            return False, "FAILURE_REQUIRES_INDEPENDENT_UTC_DAYS"
        return True, "ELIGIBLE_FAILURE"
    if outcome == "SUCCESS":
        if stage not in {"EXPLOIT", "FREEZE"}:
            return False, "SUCCESS_REQUIRES_EXPLOIT_OR_FREEZE_STAGE"
        if verdict not in {"PROMISING", "PROVEN"}:
            return False, "SUCCESS_REQUIRES_PROMISING_OR_PROVEN_VERDICT"
        if not experiment_ids:
            return False, "SUCCESS_REQUIRES_EXPERIMENT_IDS"
        if not normalized_days:
            return False, "SUCCESS_REQUIRES_INDEPENDENT_UTC_DAYS"
        return True, "ELIGIBLE_SUCCESS"
    return False, "UNSUPPORTED_LEARNING_OUTCOME"


def bind_process_memory_to_source(
    source_record: Mapping[str, Any], payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Build a runtime lesson bound exactly to eligible ledger evidence."""
    source = validate_record(source_record)
    if not isinstance(payload, Mapping):
        raise ProcessMemoryValidationError("learning payload must be a JSON object")
    process_payload = payload.get("process_memory")
    if not isinstance(process_payload, Mapping):
        raise ProcessMemoryValidationError("process_memory must be a JSON object")
    outcome = process_payload.get("outcome")
    if outcome not in {"SUCCESS", "FAILURE", "BLOCKED"}:
        raise ProcessMemoryValidationError("learning outcome must be SUCCESS, FAILURE, or BLOCKED")
    eligible, reason = _learning_eligibility(source, outcome)
    if not eligible:
        raise ProcessMemoryValidationError(f"source record is not eligible: {reason}")
    source_id = _text(payload.get("source_record_id"), "source_record_id", max_len=160)
    if source_id != source["record_id"]:
        raise ProcessMemoryValidationError("source_record_id does not match the selected ledger record")

    source_experiment_ids = _strings(payload.get("source_experiment_ids"), "source_experiment_ids")
    attempt_ids: list[str] | None = None
    if outcome == "BLOCKED":
        # Attempts are provenance, never independent economic evidence.
        if source_experiment_ids:
            raise ProcessMemoryValidationError("BLOCKED learning must have zero experiment evidence")
        attempt_ids = _strings(payload.get("source_attempt_ids"), "source_attempt_ids")
        if attempt_ids != source["experiment_ids"]:
            raise ProcessMemoryValidationError("source_attempt_ids must exactly match the ledger record")
    elif source_experiment_ids != source["experiment_ids"]:
        raise ProcessMemoryValidationError("source_experiment_ids must exactly match the ledger record")
    ledger_days = _utc_days(
        source["economic_progress"].get("independent_utc_days", []),
        "economic_progress.independent_utc_days",
    )
    supplied_days = _utc_days(
        payload.get("source_independent_utc_days"), "source_independent_utc_days"
    )
    if supplied_days != ledger_days:
        raise ProcessMemoryValidationError("source_independent_utc_days must exactly match the ledger record")

    evidence_count = len(ledger_days)
    supplied_count = process_payload.get("evidence_count", evidence_count)
    if supplied_count != evidence_count or isinstance(supplied_count, bool):
        raise ProcessMemoryValidationError("evidence_count must equal distinct bound UTC days")
    candidate = dict(process_payload)
    candidate.update(
        {
            "family": "copy_vault",
            "provenance": "runtime",
            "certifying": False,
            "evidence_count": evidence_count,
            "source_record_id": source["record_id"],
            "source_experiment_ids": source_experiment_ids,
            "source_independent_utc_days": supplied_days,
            "source_record_sha256": source_record_sha256(source),
        }
    )
    if attempt_ids is not None:
        candidate["source_attempt_ids"] = attempt_ids
    return validate_process_record(candidate)


def process_memory_followup(
    ledger_records: Iterable[Mapping[str, Any]],
    runtime_memory_records: Iterable[Mapping[str, Any]],
    *,
    family: str = "copy_vault",
    example_limit: int = 5,
) -> dict[str, Any]:
    """Report eligible ledger lessons not yet bound to runtime memory; never writes."""
    if family not in FAMILIES:
        raise ProcessMemoryValidationError(f"family must be one of {sorted(FAMILIES)}")
    if (
        not isinstance(example_limit, int)
        or isinstance(example_limit, bool)
        or not 0 <= example_limit <= 20
    ):
        raise ProcessMemoryValidationError("example_limit must be an integer between 0 and 20")
    sources: dict[str, dict[str, Any]] = {}
    all_family_source_ids: set[str] = set()
    for raw in ledger_records:
        source = validate_record(raw)
        if source["family"] == family:
            all_family_source_ids.add(source["record_id"])
            if source["stage"] in _TERMINAL_LEDGER_STAGES:
                sources[source["record_id"]] = source
    memory = [validate_process_record(item) for item in runtime_memory_records]
    links: dict[str, list[dict[str, Any]]] = {}
    orphaned = 0
    nonterminal_bindings: list[str] = []
    for item in memory:
        source_id = item.get("source_record_id")
        if source_id is None:
            continue
        links.setdefault(source_id, []).append(item)
        if source_id not in all_family_source_ids:
            orphaned += 1
        elif source_id not in sources:
            nonterminal_bindings.append(source_id)

    counts = {
        "eligible_unbound": 0,
        "eligible_bound": 0,
        "stale_bindings": len(nonterminal_bindings) + orphaned,
        "ineligible_terminal": 0,
    }
    examples: list[dict[str, str]] = []
    for source_id in sorted(set(nonterminal_bindings)):
        examples.append(
            {
                "source_record_id": source_id,
                "stage": "NONTERMINAL",
                "verdict": "UNKNOWN",
                "status": "STALE",
                "reason": "SOURCE_NO_LONGER_TERMINAL",
            }
        )
    for source_id, source in sources.items():
        attached = links.get(source_id, [])
        possible_outcomes = ("SUCCESS", "FAILURE", "BLOCKED")
        eligible_outcome = next(
            (outcome for outcome in possible_outcomes if _learning_eligibility(source, outcome)[0]),
            None,
        )
        if eligible_outcome is None:
            counts["ineligible_terminal"] += 1
            fallback_outcome = {
                "BLOCKED": "BLOCKED",
                "REJECTED": "FAILURE",
            }.get(source["stage"], "SUCCESS")
            reason = _learning_eligibility(source, fallback_outcome)[1]
            state = "INELIGIBLE"
        elif not attached:
            counts["eligible_unbound"] += 1
            reason = "AWAITING_EXPLICIT_LEARNING"
            state = "UNBOUND"
        elif len(attached) != 1:
            counts["stale_bindings"] += 1
            reason = "DUPLICATE_SOURCE_BINDINGS"
            state = "STALE"
        else:
            item = attached[0]
            expected_days = _utc_days(
                source["economic_progress"].get("independent_utc_days", []),
                "economic_progress.independent_utc_days",
            )
            exact = (
                item["outcome"] == eligible_outcome
                and item.get("source_record_sha256") == source_record_sha256(source)
                and (
                    item.get("source_experiment_ids") == []
                    and item.get("source_attempt_ids", []) == source["experiment_ids"]
                    if eligible_outcome == "BLOCKED"
                    else item.get("source_experiment_ids") == source["experiment_ids"]
                )
                and item.get("source_independent_utc_days") == expected_days
            )
            if exact:
                counts["eligible_bound"] += 1
                state = "BOUND"
                reason = "CURRENT_SOURCE_BINDING"
            else:
                counts["stale_bindings"] += 1
                state = "STALE"
                reason = "SOURCE_OR_EVIDENCE_BINDING_MISMATCH"
        examples.append(
            {
                "source_record_id": source_id,
                "stage": source["stage"],
                "verdict": source.get("verdict") or "UNKNOWN",
                "status": state,
                "reason": reason,
            }
        )
    priority = {"STALE": 0, "UNBOUND": 1, "INELIGIBLE": 2}
    examples.sort(key=lambda item: (priority.get(item["status"], 3), item["source_record_id"]))
    next_action = (
        "REVIEW_STALE_BINDINGS"
        if counts["stale_bindings"]
        else "REVIEW_ELIGIBLE_LESSONS"
        if counts["eligible_unbound"]
        else "NO_LEARNABLE_EVIDENCE"
    )
    return {
        "schema_version": 1,
        "family": family,
        "terminal_records": len(sources),
        **counts,
        "orphaned_bindings": orphaned,
        "examples": examples[:example_limit],
        "next_action": next_action,
        "auto_write": False,
    }


def _normalized_candidate(candidate: Mapping[str, Any]) -> tuple[str, str, set[str], set[str]]:
    family = candidate.get("family")
    if family not in FAMILIES:
        raise ProcessMemoryValidationError(f"family must be one of {sorted(FAMILIES)}")
    mechanism = _text(candidate.get("mechanism_signature"), "mechanism_signature")
    assert mechanism is not None
    context = {item.casefold() for item in _strings(candidate.get("context", []), "context")}
    retest = {
        item.casefold() for item in _strings(candidate.get("retest_evidence", []), "retest_evidence")
    }
    return family, mechanism.casefold(), context, retest


def _context_matches(candidate: set[str], historical: set[str]) -> bool:
    if not candidate or not historical:
        return False
    intersection = len(candidate & historical)
    union = len(candidate | historical)
    return union > 0 and (intersection / union) >= 0.5


def _retest_satisfied(condition: str | None, evidence: set[str]) -> bool:
    if not condition or not evidence:
        return False
    needle = " ".join(condition.split()).casefold()
    return needle in evidence


def _constraint_signature_matches(signature: str, candidate: Mapping[str, Any]) -> bool:
    """Match explicit structured constraints without fuzzy text inference."""
    folded = signature.casefold()
    if not folded.startswith(_CONSTRAINT_PREFIX):
        return False
    body = signature[len(_CONSTRAINT_PREFIX) :]
    constraints: dict[str, str] = {}
    for part in body.split(";"):
        if "=" not in part:
            return False
        key, raw_value = part.split("=", 1)
        key = key.strip().casefold()
        value = raw_value.strip().casefold()
        if key not in _CONSTRAINT_FIELDS or not value:
            return False
        constraints[key] = value
    if not constraints:
        return False

    for key, expected in constraints.items():
        if key == "context":
            actual = {
                item.casefold()
                for item in _strings(candidate.get("context", []), "context")
            }
            if expected not in actual:
                return False
            continue
        actual = candidate.get(key)
        if not isinstance(actual, str) or actual.strip().casefold() != expected:
            return False
    return True


def _semantic_signature(
    family: str, event: str, data_surface: str, target: str, execution: str
) -> str:
    joined = "\x1f".join(
        item.casefold().strip()
        for item in (family, event, data_surface, target, execution)
    )
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _semantic_grid_signature_matches(signature: str, candidate: Mapping[str, Any]) -> bool:
    """Bridge stable human-readable seed regions to V3.2 hashed mechanism signatures."""
    folded = signature.casefold()
    if not folded.startswith(_SEMANTIC_GRID_PREFIX):
        return False
    family = candidate.get("family")
    mechanism = candidate.get("mechanism_signature")
    if family not in FAMILIES or not isinstance(mechanism, str):
        return False

    raw_fields: dict[str, tuple[str, ...]] = {}
    body = signature[len(_SEMANTIC_GRID_PREFIX) :]
    for part in body.split(";"):
        if "=" not in part:
            return False
        key, raw_value = part.split("=", 1)
        key = key.strip().casefold()
        values = tuple(
            value.strip()
            for value in raw_value.split("|")
            if value.strip()
        )
        if key not in _SEMANTIC_GRID_FIELDS or not values:
            return False
        raw_fields[key] = values
    if set(raw_fields) != set(_SEMANTIC_GRID_FIELDS):
        return False

    expected = mechanism.casefold()
    axes = [raw_fields[key] for key in _SEMANTIC_GRID_FIELDS]
    for event, data_surface, target, execution in itertools.product(*axes):
        if _semantic_signature(
            family, event, data_surface, target, execution
        ) == expected:
            return True
    return False


def _shared_experiment_groups(records: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group lessons connected by a known shared experiment.

    Legacy lessons without experiment IDs remain separate scheduling hints.
    Disjoint IDs do not establish statistical independence.
    """
    parents = list(range(len(records)))

    def root(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    owners: dict[str, int] = {}
    for index, record in enumerate(records):
        for experiment in record.get("source_experiment_ids", []):
            key = experiment.casefold()
            if key in owners:
                parents[root(index)] = root(owners[key])
            else:
                owners[key] = index
    groups: dict[int, list[dict[str, Any]]] = {}
    for index, record in enumerate(records):
        groups.setdefault(root(index), []).append(record)
    return list(groups.values())


def candidate_memory_effect(
    candidate: Mapping[str, Any], records: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Return asymmetric negative-veto and bounded positive-prior effects."""
    family, mechanism, context, retest_evidence = _normalized_candidate(candidate)
    matching: list[dict[str, Any]] = []
    record_ids: set[str] = set()
    source_ids: set[str] = set()
    for raw in records:
        record = validate_process_record(raw)
        _check_record_identity(record, record_ids, source_ids)
        record_context = {item.casefold() for item in record["context"]}
        if record["family"] != family:
            continue
        signature = record["mechanism_signature"]
        compatible = (
            signature.casefold() == mechanism
            or _constraint_signature_matches(signature, candidate)
            or _semantic_grid_signature_matches(signature, candidate)
        )
        if not compatible:
            continue
        if not _context_matches(context, record_context):
            continue
        matching.append(record)

    failures = [
        item
        for item in matching
        if item["outcome"] == "FAILURE"
        and item["confidence"] >= _HIGH_CONFIDENCE
        and item["evidence_count"] >= _HIGH_EVIDENCE
    ]
    retest_override = any(
        _retest_satisfied(item["retest_condition"], retest_evidence) for item in failures
    )
    positive = [
        item
        for item in matching
        if item["outcome"] == "SUCCESS"
        and item["confidence"] >= 0.60
        and item["evidence_count"] > 0
    ]
    # A positive summary must not join two otherwise distinct failure groups.
    failed_groups = _shared_experiment_groups(failures)
    positive_groups = _shared_experiment_groups(positive)
    failed_experiments = {
        experiment.casefold()
        for item in failures
        for experiment in item.get("source_experiment_ids", [])
    }
    conflicting_groups = []
    usable_positive_groups = []
    for group in positive_groups:
        conflicts = any(
            experiment.casefold() in failed_experiments
            for item in group
            for experiment in item.get("source_experiment_ids", [])
        )
        (conflicting_groups if conflicts else usable_positive_groups).append(group)
    failure_groups = len(failed_groups)
    unresolved_failure_groups = sum(
        any(
            not _retest_satisfied(item["retest_condition"], retest_evidence)
            for item in group
        )
        for group in failed_groups
    )
    veto = unresolved_failure_groups >= 2
    # A shared experiment contributes at most once. Conflicting lessons never boost.
    boost = sum(
        max(
            min(0.10, 0.10 * item["confidence"] * min(1.0, item["evidence_count"] / 10.0))
            for item in group
        )
        for group in usable_positive_groups
    )
    boost = round(min(_POSITIVE_BOOST_CAP, boost), 6)
    return {
        "veto": veto,
        "boost": boost,
        "matching_records": len(matching),
        "high_confidence_failures": len(failures),
        "positive_records": len(positive),
        "failure_evidence_groups": failure_groups,
        "unresolved_failure_evidence_groups": unresolved_failure_groups,
        "success_evidence_groups": len(usable_positive_groups),
        "conflicting_evidence_groups": len(conflicting_groups),
        "retest_override": retest_override,
        "failure_reasons": sorted(
            {item["failure_reason"] for item in failures if item["failure_reason"]}
        ),
    }


def process_memory_summary(
    records: Iterable[Mapping[str, Any]], family: str | None = None
) -> dict[str, Any]:
    """Return a compact summary suitable for the V3.2 resume pack."""
    if family is not None and family not in FAMILIES:
        raise ProcessMemoryValidationError(f"family must be one of {sorted(FAMILIES)}")
    normalized = [validate_process_record(item) for item in records]
    if family is not None:
        normalized = [item for item in normalized if item["family"] == family]
    normalized.sort(key=lambda item: (item["created_at_utc"], item["record_id"]))

    high_failure_records = [
        item
        for item in normalized
        if item["outcome"] == "FAILURE"
        and item["confidence"] >= _HIGH_CONFIDENCE
        and item["evidence_count"] >= _HIGH_EVIDENCE
    ]
    veto_motifs: set[str] = set()
    for index, left in enumerate(high_failure_records):
        left_context = {item.casefold() for item in left["context"]}
        left_signature = left["mechanism_signature"].casefold()
        for right in high_failure_records[index + 1 :]:
            if right["mechanism_signature"].casefold() != left_signature:
                continue
            right_context = {item.casefold() for item in right["context"]}
            if _context_matches(left_context, right_context):
                veto_motifs.add(left_signature)

    outcome_counts = Counter(item["outcome"] for item in normalized)
    useful = [
        {
            "record_id": item["record_id"],
            "mechanism_signature": item["mechanism_signature"],
            "outcome": item["outcome"],
            "confidence": item["confidence"],
        }
        for item in normalized
        if item["outcome"] == "SUCCESS"
        or (item["outcome"] == "FAILURE" and item["confidence"] >= _HIGH_CONFIDENCE)
    ][-5:]
    return {
        "schema_version": SCHEMA_VERSION,
        "family": family,
        "records": len(normalized),
        "outcomes": {key: outcome_counts.get(key, 0) for key in sorted(OUTCOMES)},
        "high_confidence_veto_motifs": sorted(veto_motifs),
        "recent_useful": useful,
    }


def pivot_on_headroom_stagnation(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Force a mechanism pivot after two parameter-only non-progress cycles."""
    rows = [dict(record) for record in records]
    seen: set[str] = set()
    parsed: list[dict[str, Any]] = []
    for row in rows:
        record_id = row.get("record_id")
        change_class = row.get("change_class")
        delta = row.get("headroom_delta_usd_per_day")
        if not isinstance(record_id, str) or not record_id.strip() or record_id in seen:
            return {"status": "UNMEASURABLE", "reason": "INVALID_OR_DUPLICATE_RECORD_ID", "paper_only": True, "real_execution": False}
        if change_class == "PARAMETER_ONLY":
            try:
                value = float(delta)
            except (TypeError, ValueError, OverflowError):
                return {"status": "UNMEASURABLE", "reason": "MISSING_HEADROOM_DELTA", "paper_only": True, "real_execution": False}
            if not math.isfinite(value):
                return {"status": "UNMEASURABLE", "reason": "NONFINITE_HEADROOM_DELTA", "paper_only": True, "real_execution": False}
        else:
            value = None
        seen.add(record_id)
        parsed.append({"record_id": record_id, "change_class": change_class, "delta": value})
    tail = parsed[-2:]
    stagnated = len(tail) == 2 and all(
        item["change_class"] == "PARAMETER_ONLY" and item["delta"] <= 0 for item in tail
    )
    return {
        "status": "PIVOT_REQUIRED" if stagnated else "CONTINUE",
        "parameter_only_cycles": sum(item["change_class"] == "PARAMETER_ONLY" for item in tail),
        "headroom_stagnated": stagnated,
        "next_action": "TRY_DIFFERENT_MECHANISM" if stagnated else "CONTINUE_CURRENT_PLAN",
        "paper_only": True,
        "real_execution": False,
    }


__all__ = [
    "OUTCOMES",
    "PROVENANCE",
    "ProcessMemoryValidationError",
    "SCHEMA_VERSION",
    "append_process_record",
    "bind_process_memory_to_source",
    "candidate_memory_effect",
    "combine_process_records",
    "load_process_records",
    "process_memory_followup",
    "process_memory_summary",
    "pivot_on_headroom_stagnation",
    "source_record_sha256",
    "validate_process_record",
]
