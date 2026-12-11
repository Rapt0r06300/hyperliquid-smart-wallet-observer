"""Strict funding-settlement evidence for PAPER/read-only accounting.

Elapsed time and continuous accrual are diagnostics, never settled cash. A
settlement is certifiable only when a versioned receipt binds the position,
each expected hourly boundary (including explicit zero rows), normalized
events, and the upstream source-receipt identity. SHA-256 here proves payload
integrity/binding, not exchange authenticity; callers remain responsible for
feeding receipts from the verified data path.

This module is pure accounting: no network, no signature, no order.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

PERIODE_REGLEMENT_MS = 3_600_000
SCHEMA_VERSION = 1
_DECIMAL_TOLERANCE = Decimal("0.00000001")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CERTIFIED_RECEIPT_SOURCES = frozenset(
    {"HYPERLIQUID_USER_FUNDING", "EXACT_SETTLEMENT_RECONSTRUCTION"}
)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _number(value: Any) -> float | None:
    number = _decimal(value)
    if number is None:
        return None
    converted = float(number)
    return converted if math.isfinite(converted) else None


def sha256_canonique(value: Any) -> str:
    """Hash JSON deterministically; reject values that JSON cannot represent safely."""
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def sha256_recu_financement(receipt: Mapping[str, Any]) -> str:
    """Return the canonical receipt hash, excluding its own hash field."""
    return sha256_canonique({key: value for key, value in receipt.items() if key != "receipt_sha256"})


def reglements_franchis(
    debut_ms: int, fin_ms: int, periode_ms: int = PERIODE_REGLEMENT_MS
) -> int:
    """Count boundaries in (debut, fin]; reject invalid chronology and units."""
    debut, fin, periode = _integer(debut_ms), _integer(fin_ms), _integer(periode_ms)
    if debut is None or fin is None or periode is None:
        raise ValueError("timestamps and period must be integer milliseconds")
    if periode <= 0:
        raise ValueError("settlement period must be positive")
    if debut < 0 or fin < debut:
        raise ValueError("invalid funding chronology")
    return fin // periode - debut // periode


def _identity_text(value: Any, *, upper: bool = False) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    cleaned = value.strip()
    return cleaned.upper() if upper else cleaned.casefold()


def _position_identity(position: Mapping[str, Any]) -> tuple[str, str, str, str] | None:
    venue = _identity_text(position.get("funding_venue") or position.get("venue"), upper=True)
    account = _identity_text(position.get("funding_account_id") or position.get("account_id"))
    instance = _identity_text(
        position.get("paper_position_instance_id") or position.get("position_instance_id")
    )
    coin = _identity_text(position.get("coin"), upper=True)
    if None in (venue, account, instance, coin):
        return None
    return venue, account, instance, coin  # type: ignore[return-value]


def _diagnostic_event_count(position: Mapping[str, Any]) -> int:
    for key in ("funding_settlements", "user_funding_events", "userFunding"):
        rows = position.get(key)
        if isinstance(rows, list):
            return len(rows)
        if isinstance(rows, Mapping) and isinstance(rows.get("events"), list):
            return len(rows["events"])
    return 0


def _unmeasurable(
    *, reason: str, accrual: Decimal | None, expected_hours: int | None = None,
    evidence_count: int = 0, fraction: float | None = None,
) -> dict[str, Any]:
    accrual_float = _number(accrual) if accrual is not None else None
    return {
        "net_funding_settled": None,
        "funding_accrual_estimate": round(accrual_float, 8) if accrual_float is not None else None,
        "heures_reglees": None,
        "heures_attendues": float(expected_hours) if expected_hours is not None else None,
        "fraction_heure_en_cours": round(fraction, 6) if fraction is not None else None,
        "funding_certified": False,
        "settlement_evidence_count": evidence_count,
        "funding_certification_reason": reason,
    }


def _expected_boundaries(
    entry_ms: int, end_ms: int, period_ms: int, receipt: Mapping[str, Any]
) -> tuple[list[int] | None, str | None]:
    try:
        reglements_franchis(entry_ms, end_ms, period_ms)
    except ValueError:
        return None, "INVALID_SETTLEMENT_CHRONOLOGY"

    boundaries = list(range((entry_ms // period_ms + 1) * period_ms, end_ms + 1, period_ms))
    if entry_ms % period_ms == 0:
        order = receipt.get("entry_boundary_order")
        if order not in ("OPEN_BEFORE_SETTLEMENT", "OPEN_AFTER_SETTLEMENT"):
            return None, "ENTRY_BOUNDARY_ORDER_REQUIRED"
        if order == "OPEN_BEFORE_SETTLEMENT":
            boundaries.insert(0, entry_ms)

    if end_ms > entry_ms and end_ms % period_ms == 0:
        order = receipt.get("end_boundary_order")
        if order not in ("FUNDING_BEFORE_CLOSE", "FUNDING_AFTER_CLOSE"):
            return None, "END_BOUNDARY_ORDER_REQUIRED"
        if order == "FUNDING_AFTER_CLOSE":
            boundaries = [boundary for boundary in boundaries if boundary != end_ms]
    return boundaries, None


def _valid_sha(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _normalize_events(
    events: Any, expected_identity: tuple[str, str, str, str], expected_boundaries: set[int]
) -> tuple[dict[str, dict[str, Any]] | None, str | None]:
    if not isinstance(events, list):
        return None, "EVENTS_MISSING_OR_INVALID"

    normalized: dict[str, dict[str, Any]] = {}
    for row in events:
        if not isinstance(row, Mapping):
            return None, "EVENT_ROW_INVALID"
        event_id = row.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            return None, "EVENT_ID_MISSING"
        event_id = event_id.strip()
        timestamp = _integer(row.get("settlement_ts_ms", row.get("timestamp_ms")))
        amount = _decimal(row.get("amount_usdt"))
        identity = (
            _identity_text(row.get("venue"), upper=True),
            _identity_text(row.get("account_id")),
            _identity_text(row.get("position_id")),
            _identity_text(row.get("coin"), upper=True),
        )
        if timestamp is None or amount is None or None in identity:
            return None, "EVENT_TIMESTAMP_AMOUNT_OR_IDENTITY_INVALID"
        if identity != expected_identity:
            return None, "EVENT_POSITION_IDENTITY_MISMATCH"
        if timestamp not in expected_boundaries:
            return None, "EVENT_TIMESTAMP_NOT_EXPECTED_BOUNDARY"
        supersedes = row.get("supersedes_event_id")
        if supersedes is not None and (not isinstance(supersedes, str) or not supersedes.strip()):
            return None, "EVENT_CORRECTION_LINK_INVALID"
        normalized_row = {
            "event_id": event_id,
            "timestamp_ms": timestamp,
            "amount": amount,
            "identity": identity,
            "supersedes_event_id": supersedes.strip() if isinstance(supersedes, str) else None,
        }
        previous = normalized.get(event_id)
        if previous is not None:
            if previous != normalized_row:
                return None, "EVENT_ID_CONFLICT"
            continue
        normalized[event_id] = normalized_row

    corrected: dict[str, str] = {}
    for event_id, row in normalized.items():
        old_id = row["supersedes_event_id"]
        if old_id is None:
            continue
        old = normalized.get(old_id)
        if old is None or old_id == event_id or old["supersedes_event_id"] is not None:
            return None, "EVENT_CORRECTION_TARGET_INVALID"
        if old["timestamp_ms"] != row["timestamp_ms"] or old["identity"] != row["identity"]:
            return None, "EVENT_CORRECTION_CONTEXT_MISMATCH"
        if old_id in corrected:
            return None, "EVENT_MULTIPLE_CORRECTIONS"
        corrected[old_id] = event_id
    for _event_id, row in normalized.items():
        if row["supersedes_event_id"] is not None and row["supersedes_event_id"] not in normalized:
            return None, "EVENT_CORRECTION_TARGET_MISSING"

    effective = {event_id: row for event_id, row in normalized.items() if event_id not in corrected}
    return effective, None


def _validate_receipt(
    position: Mapping[str, Any], *, entry_ms: int, now_ms: int, period_ms: int
) -> tuple[Decimal | None, int, str | None, int | None, float | None]:
    receipt = position.get("funding_settlements")
    if not isinstance(receipt, Mapping):
        return None, _diagnostic_event_count(position), "VERSIONED_SETTLEMENT_RECEIPT_REQUIRED", None, None
    raw_events = receipt.get("events")
    diagnostic_count = len(raw_events) if isinstance(raw_events, list) else 0
    if _integer(receipt.get("schema_version")) != SCHEMA_VERSION:
        return None, diagnostic_count, "RECEIPT_SCHEMA_UNSUPPORTED", None, None
    if not _valid_sha(receipt.get("receipt_sha256")):
        return None, diagnostic_count, "RECEIPT_HASH_MISSING", None, None
    try:
        if sha256_recu_financement(receipt) != receipt.get("receipt_sha256"):
            return None, diagnostic_count, "RECEIPT_HASH_MISMATCH", None, None
        source_proof = receipt.get("source_receipt")
        if not isinstance(source_proof, Mapping):
            return None, diagnostic_count, "SOURCE_RECEIPT_MISSING", None, None
        if not _valid_sha(receipt.get("source_receipt_sha256")):
            return None, diagnostic_count, "SOURCE_RECEIPT_HASH_MISSING", None, None
        if sha256_canonique(source_proof) != receipt.get("source_receipt_sha256"):
            return None, diagnostic_count, "SOURCE_RECEIPT_HASH_MISMATCH", None, None
        if sha256_canonique(raw_events) != source_proof.get("events_sha256"):
            return None, diagnostic_count, "SOURCE_EVENTS_HASH_MISMATCH", None, None
    except (TypeError, ValueError):
        return None, diagnostic_count, "RECEIPT_CANONICALIZATION_FAILED", None, None

    source = receipt.get("source")
    if not isinstance(source, str) or source not in _CERTIFIED_RECEIPT_SOURCES or source_proof.get("source") != source:
        return None, diagnostic_count, "RECEIPT_SOURCE_UNSUPPORTED", None, None
    complete = source_proof.get("complete") is True
    pagination_complete = source_proof.get("pagination_complete") is True
    page_count = _integer(source_proof.get("page_count"))
    received_at = _integer(source_proof.get("received_at_ms"))
    query_start = _integer(source_proof.get("query_start_ts_ms"))
    query_end = _integer(source_proof.get("query_end_ts_ms"))
    if not complete or not pagination_complete or page_count is None or page_count <= 0:
        return None, diagnostic_count, "SOURCE_COVERAGE_INCOMPLETE", None, None
    if received_at is None or received_at > now_ms or query_start != entry_ms or query_end != now_ms:
        return None, diagnostic_count, "SOURCE_QUERY_WINDOW_MISMATCH", None, None

    identity = _position_identity(position)
    receipt_identity = (
        _identity_text(receipt.get("venue"), upper=True),
        _identity_text(receipt.get("account_id")),
        _identity_text(receipt.get("position_id")),
        _identity_text(receipt.get("coin"), upper=True),
    )
    if identity is None or None in receipt_identity or receipt_identity != identity:
        return None, diagnostic_count, "RECEIPT_POSITION_IDENTITY_MISMATCH", None, None
    if _integer(receipt.get("start_ts_ms")) != entry_ms or _integer(receipt.get("end_ts_ms")) != now_ms:
        return None, diagnostic_count, "RECEIPT_TIME_WINDOW_MISMATCH", None, None
    if _integer(receipt.get("period_ms")) != period_ms:
        return None, diagnostic_count, "RECEIPT_PERIOD_MISMATCH", None, None

    boundaries, boundary_error = _expected_boundaries(entry_ms, now_ms, period_ms, receipt)
    if boundaries is None:
        return None, diagnostic_count, boundary_error or "BOUNDARY_ORDER_INVALID", None, None
    expected_hours = len(boundaries)
    last_boundary = (now_ms // period_ms) * period_ms
    fraction = max(0.0, (now_ms - max(entry_ms, last_boundary)) / period_ms)
    expected_boundary_set = set(boundaries)
    effective_events, event_error = _normalize_events(raw_events, identity, expected_boundary_set)
    if effective_events is None:
        return None, diagnostic_count, event_error or "EVENTS_INVALID", expected_hours, fraction

    coverage = receipt.get("coverage")
    if not isinstance(coverage, list):
        return None, len(effective_events), "SETTLEMENT_COVERAGE_MISSING", expected_hours, fraction
    coverage_by_ts: dict[int, tuple[Decimal, list[str]]] = {}
    for row in coverage:
        if not isinstance(row, Mapping) or row.get("status") != "COMPLETE":
            return None, len(effective_events), "SETTLEMENT_BOUNDARY_NOT_COMPLETE", expected_hours, fraction
        timestamp = _integer(row.get("settlement_ts_ms"))
        amount = _decimal(row.get("amount_usdt"))
        event_ids = row.get("event_ids")
        if timestamp is None or amount is None or not isinstance(event_ids, list):
            return None, len(effective_events), "SETTLEMENT_COVERAGE_ROW_INVALID", expected_hours, fraction
        if timestamp not in expected_boundary_set or timestamp in coverage_by_ts:
            return None, len(effective_events), "SETTLEMENT_COVERAGE_BOUNDARY_INVALID", expected_hours, fraction
        if any(not isinstance(event_id, str) or not event_id for event_id in event_ids):
            return None, len(effective_events), "SETTLEMENT_COVERAGE_EVENT_IDS_INVALID", expected_hours, fraction
        if len(set(event_ids)) != len(event_ids):
            return None, len(effective_events), "SETTLEMENT_COVERAGE_EVENT_IDS_DUPLICATED", expected_hours, fraction
        coverage_by_ts[timestamp] = amount, event_ids
    if set(coverage_by_ts) != expected_boundary_set:
        return None, len(effective_events), "SETTLEMENT_BOUNDARY_COVERAGE_GAP", expected_hours, fraction

    events_by_boundary: dict[int, list[str]] = {timestamp: [] for timestamp in boundaries}
    sums_by_boundary: dict[int, Decimal] = {timestamp: Decimal(0) for timestamp in boundaries}
    for event_id, row in effective_events.items():
        timestamp = row["timestamp_ms"]
        events_by_boundary[timestamp].append(event_id)
        sums_by_boundary[timestamp] += row["amount"]

    total = Decimal(0)
    for timestamp in boundaries:
        covered_amount, covered_ids = coverage_by_ts[timestamp]
        expected_ids = sorted(events_by_boundary[timestamp])
        if sorted(covered_ids) != expected_ids:
            return None, len(effective_events), "SETTLEMENT_COVERAGE_EVENT_MISMATCH", expected_hours, fraction
        if abs(covered_amount - sums_by_boundary[timestamp]) > _DECIMAL_TOLERANCE:
            return None, len(effective_events), "SETTLEMENT_COVERAGE_AMOUNT_MISMATCH", expected_hours, fraction
        total += sums_by_boundary[timestamp]

    receipt_total = _decimal(receipt.get("net_funding_settled_usdt"))
    if receipt_total is None or abs(receipt_total - total) > _DECIMAL_TOLERANCE:
        return None, len(effective_events), "RECEIPT_TOTAL_MISMATCH", expected_hours, fraction
    for scalar_key in ("net_funding_settled", "funding_settled_usdt"):
        if scalar_key in position:
            scalar = _decimal(position[scalar_key])
            if scalar is None or abs(scalar - total) > _DECIMAL_TOLERANCE:
                return None, len(effective_events), "POSITION_TOTAL_MISMATCH", expected_hours, fraction
    if (
        "funding_settlement_source" in position
        and str(position["funding_settlement_source"]).strip().upper() != source
    ):
        return None, len(effective_events), "POSITION_SOURCE_MISMATCH", expected_hours, fraction
    if "funding_settlement_evidence_count" in position:
        supplied_count = _integer(position["funding_settlement_evidence_count"])
        if supplied_count != len(effective_events):
            return None, len(effective_events), "POSITION_EVIDENCE_COUNT_MISMATCH", expected_hours, fraction
    if position.get("funding_settlement_evidence_complete") is False:
        return None, len(effective_events), "POSITION_MARKED_INCOMPLETE", expected_hours, fraction
    allocation_invalid = position.get("funding_allocation_invalid")
    if allocation_invalid is not None and not isinstance(allocation_invalid, bool):
        return None, len(effective_events), "FUNDING_ALLOCATION_FLAG_INVALID", expected_hours, fraction
    if allocation_invalid is True:
        return None, len(effective_events), "FUNDING_ALLOCATION_INVALID", expected_hours, fraction
    if _number(total) is None:
        return None, len(effective_events), "SETTLEMENT_TOTAL_OUT_OF_RANGE", expected_hours, fraction
    return total, len(effective_events), None, expected_hours, fraction


def decouper(
    position: dict[str, Any], *, now_ms: int, periode_ms: int = PERIODE_REGLEMENT_MS
) -> dict[str, Any]:
    """Separate certified receipts from accrual diagnostics; unknown is never zero."""
    accrual = _decimal(position.get("funding_accrued_usdt"))
    entry = _integer(position.get("entry_ts_ms"))
    now = _integer(now_ms)
    period = _integer(periode_ms)
    if entry is None or entry <= 0:
        return _unmeasurable(reason="ENTRY_TIMESTAMP_INVALID", accrual=accrual)
    if now is None or now <= 0:
        return _unmeasurable(reason="CURRENT_TIMESTAMP_INVALID", accrual=accrual)
    if period is None or period <= 0:
        return _unmeasurable(reason="SETTLEMENT_PERIOD_INVALID", accrual=accrual)
    if now < entry:
        return _unmeasurable(reason="END_BEFORE_ENTRY", accrual=accrual)

    try:
        expected = reglements_franchis(entry, now, period)
    except ValueError:
        return _unmeasurable(reason="INVALID_SETTLEMENT_CHRONOLOGY", accrual=accrual)
    last_boundary = (now // period) * period
    fraction = max(0.0, (now - max(entry, last_boundary)) / period)
    entry_boundary_ambiguous = entry % period == 0 and now > entry
    if expected == 0 and not entry_boundary_ambiguous:
        accrual_float = _number(accrual) if accrual is not None else None
        return {
            "net_funding_settled": 0.0,
            "funding_accrual_estimate": round(accrual_float, 8) if accrual_float is not None else None,
            "heures_reglees": 0.0,
            "heures_attendues": 0.0,
            "fraction_heure_en_cours": round(fraction, 6),
            "funding_certified": True,
            "settlement_evidence_count": 0,
            "funding_certification_reason": "NO_SETTLEMENT_BOUNDARY_CROSSED",
        }

    total, evidence_count, error, expected_hours, receipt_fraction = _validate_receipt(
        position, entry_ms=entry, now_ms=now, period_ms=period
    )
    if error is not None or total is None:
        return _unmeasurable(
            reason=error or "SETTLEMENT_RECEIPT_INVALID",
            accrual=accrual,
            expected_hours=expected_hours if expected_hours is not None else expected,
            evidence_count=evidence_count,
            fraction=receipt_fraction if receipt_fraction is not None else fraction,
        )
    settled = _number(total)
    accrual_float = _number(accrual) if accrual is not None else None
    estimate = accrual_float - settled if accrual_float is not None else None
    return {
        "net_funding_settled": round(settled, 8) if settled is not None else None,
        "funding_accrual_estimate": round(estimate, 8) if estimate is not None else None,
        "heures_reglees": float(expected_hours or 0),
        "heures_attendues": float(expected_hours or 0),
        "fraction_heure_en_cours": round(receipt_fraction or 0.0, 6),
        "funding_certified": settled is not None,
        "settlement_evidence_count": evidence_count,
        "funding_certification_reason": "VERSIONED_SETTLEMENT_RECEIPT_VERIFIED",
    }


def agreger(
    positions: Any, *, now_ms: int, periode_ms: int = PERIODE_REGLEMENT_MS
) -> dict[str, Any]:
    """Aggregate only fully certified amounts; any unknown makes the total unknown."""
    values = positions.values() if isinstance(positions, dict) else (positions or ())
    settled_known = Decimal(0)
    accrual_known = Decimal(0)
    n_pos = evidence = 0
    all_certified = True
    all_accrual_known = True
    for position in values:
        n_pos += 1
        if not isinstance(position, dict):
            all_certified = False
            all_accrual_known = False
            continue
        result = decouper(position, now_ms=now_ms, periode_ms=periode_ms)
        evidence += int(result["settlement_evidence_count"])
        if result["funding_certified"] is True:
            amount = _decimal(result["net_funding_settled"])
            if amount is None:
                all_certified = False
            else:
                settled_known += amount
        else:
            all_certified = False
        estimate = _decimal(result["funding_accrual_estimate"])
        if estimate is None:
            all_accrual_known = False
        else:
            accrual_known += estimate

    settled_total = _number(settled_known) if all_certified else None
    accrual_total = _number(accrual_known) if all_accrual_known else None
    combined = settled_total + accrual_total if settled_total is not None and accrual_total is not None else None
    return {
        "net_funding_settled": round(settled_total, 8) if settled_total is not None else None,
        "funding_accrual_estimate": round(accrual_total, 8) if accrual_total is not None else None,
        "funding_total_couru": round(combined, 8) if combined is not None else None,
        "positions": n_pos,
        "settlement_evidence_count": evidence,
        "funding_certified": all_certified,
        "funding_certification_status": "CERTIFIED" if all_certified else "UNMEASURABLE",
    }


def pnl_stable(realise_usd: float, net_funding_settled: float | None) -> float | None:
    """Combine realized PnL only when both inputs are finite and settled funding is known."""
    realized, funding = _number(realise_usd), _number(net_funding_settled)
    if realized is None or funding is None:
        return None
    total = realized + funding
    return round(total, 8) if math.isfinite(total) else None


__all__ = [
    "PERIODE_REGLEMENT_MS",
    "SCHEMA_VERSION",
    "sha256_canonique",
    "sha256_recu_financement",
    "reglements_franchis",
    "decouper",
    "agreger",
    "pnl_stable",
]
