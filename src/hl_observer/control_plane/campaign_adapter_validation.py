"""Strict schema validation for durable collection campaign receipts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _exact_nonnegative_int(value: Any) -> int | None:
    if type(value) is not int or value < 0:
        return None
    return value

def _exact_nonnegative_int_map(value: Any) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, int] = {}
    for key, raw_count in value.items():
        count = _exact_nonnegative_int(raw_count)
        if not isinstance(key, str) or not key or count is None:
            return None
        result[key] = count
    return dict(sorted(result.items()))

def _validated_subscription_attempts(
    value: Any,
    *,
    expected_type: str | None = None,
) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or len(value) > 256:
        return None
    allowed_types = {"userFills", "l2Book"}
    allowed_statuses = {
        "PENDING",
        "ACTIVE",
        "REJECTED",
        "TIMED_OUT",
        "INVALIDATED",
        "SEND_FAILED",
    }
    time_fields = (
        "acknowledged_at_ms",
        "timed_out_at_ms",
        "invalidated_at_ms",
    )
    result: list[dict[str, Any]] = []
    for row in value:
        if not isinstance(row, dict):
            return None
        kind = row.get("type")
        identity = row.get("identity")
        connection_id = row.get("connection_id")
        status = row.get("status")
        sent_at_ms = _exact_nonnegative_int(row.get("sent_at_ms"))
        if (
            not isinstance(kind, str)
            or kind not in allowed_types
            or (expected_type is not None and kind != expected_type)
            or not isinstance(identity, str)
            or not identity
            or not isinstance(connection_id, str)
            or not connection_id
            or not isinstance(status, str)
            or status not in allowed_statuses
            or sent_at_ms is None
            or type(row.get("late_ack")) is not bool
        ):
            return None
        item: dict[str, Any] = {
            "type": kind,
            "identity": identity,
            "connection_id": connection_id,
            "status": status,
            "sent_at_ms": sent_at_ms,
            "late_ack": row["late_ack"],
        }
        for field in time_fields:
            raw_time = row.get(field)
            if raw_time is not None and _exact_nonnegative_int(raw_time) is None:
                return None
            item[field] = raw_time
        error = row.get("error")
        if error is not None and not isinstance(error, str):
            return None
        item["error"] = error[:256] if isinstance(error, str) else None
        previous_status = row.get("status_before_invalidation")
        if previous_status is not None:
            if not isinstance(previous_status, str) or previous_status not in {
                "PENDING",
                "ACTIVE",
                "TIMED_OUT",
            }:
                return None
            item["status_before_invalidation"] = previous_status
        invalidation_reason = row.get("invalidation_reason")
        if invalidation_reason is not None:
            if not isinstance(invalidation_reason, str):
                return None
            item["invalidation_reason"] = invalidation_reason[:128]
        result.append(item)
    return result

def _validated_subscription_attempt_map(
    value: Any,
    *,
    expected_type: str,
) -> dict[str, list[dict[str, Any]]] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, list[dict[str, Any]]] = {}
    for identity, attempts in value.items():
        if not isinstance(identity, str) or not identity:
            return None
        validated = _validated_subscription_attempts(
            attempts,
            expected_type=expected_type,
        )
        if validated is None or any(
            attempt["identity"] != identity for attempt in validated
        ):
            return None
        result[identity] = validated
    return dict(sorted(result.items()))

def _validated_l2_diagnostic_gap(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    reason = value.get("reason")
    reasons = value.get("reasons")
    continuity = value.get("continuity_proven")
    if (
        not isinstance(reason, str)
        or not reason
        or not isinstance(reasons, list)
        or any(not isinstance(item, str) or not item for item in reasons)
        or type(continuity) is not bool
    ):
        return None
    result: dict[str, Any] = {
        "reason": reason[:128],
        "reasons": [item[:128] for item in reasons[:64]],
        "continuity_proven": continuity,
    }
    gap_epoch = value.get("l2_gap_epoch")
    if gap_epoch is not None and _exact_nonnegative_int(gap_epoch) is None:
        return None
    result["l2_gap_epoch"] = gap_epoch
    for key in (
        "start_after_receive_ts_ms",
        "detected_at_ms",
        "last_detected_at_ms",
        "recovery_at_ms",
    ):
        raw = value.get(key)
        if raw is not None and _exact_nonnegative_int(raw) is None:
            return None
        result[key] = raw
    for key in ("connection_id", "recovery_connection_id"):
        raw = value.get(key)
        if raw is not None and not isinstance(raw, str):
            return None
        result[key] = raw[:128] if isinstance(raw, str) else None
    return result

def _validated_l2_diagnostics_receipt(value: Any) -> dict[str, Any] | None:
    """Copy bounded L2 health evidence into the durable campaign receipt."""
    if not isinstance(value, dict):
        return None

    def optional_count(source: Mapping[str, Any], key: str) -> int | None:
        raw = source.get(key)
        if raw is None:
            return None
        count = _exact_nonnegative_int(raw)
        if count is None:
            raise ValueError(f"invalid L2 counter: {key}")
        return count

    def optional_count_map(
        source: Mapping[str, Any], key: str
    ) -> dict[str, int] | None:
        raw = source.get(key)
        if raw is None:
            return None
        result = _exact_nonnegative_int_map(raw)
        if result is None:
            raise ValueError(f"invalid L2 counter map: {key}")
        return result

    try:
        result: dict[str, Any] = {
            key: optional_count(value, key)
            for key in (
                "received_frames",
                "candidate_l2_frames",
                "accepted_frames",
                "rejected_frames",
                "ignored_frames",
                "duplicate_snapshots",
                "reconnects",
                "heartbeats_sent",
                "heartbeats_received",
                "subscription_ack_mismatches",
                "invalid_subscription_acks",
                "connection_events_dropped",
                "unknown_market_rejections_dropped",
            )
        }
        for key in (
            "rejected_by_reason",
            "ignored_by_reason",
        ):
            result[key] = optional_count_map(value, key)

        requested = value.get("requested_markets")
        if requested is not None and (
            not isinstance(requested, list)
            or any(not isinstance(coin, str) or not coin for coin in requested)
        ):
            return None
        result["requested_markets"] = (
            sorted(set(requested)) if isinstance(requested, list) else None
        )

        markets = value.get("markets")
        if not isinstance(markets, dict):
            return None
        market_rows: dict[str, Any] = {}
        allowed_subscription_statuses = {
            "UNKNOWN", "PENDING", "ACTIVE", "REJECTED", "TIMED_OUT",
            "INVALIDATED", "SEND_FAILED",
        }
        allowed_coverage_statuses = {
            "GAP_OPEN", "SNAPSHOTS_CONTINUITY_UNPROVEN", "NO_SNAPSHOT",
            "NO_MARKET_STATE",
        }
        allowed_proof_window_statuses = {
            "UNAVAILABLE", "UNPROVEN", "UNMEASURABLE",
        }
        for coin, row in markets.items():
            if not isinstance(coin, str) or not coin or not isinstance(row, dict):
                return None
            market: dict[str, Any] = {
                key: optional_count(row, key)
                for key in (
                    "received",
                    "candidate_l2_frames",
                    "accepted",
                    "rejected",
                    "duplicates",
                    "l2_gap_epoch",
                    "subscription_attempts_dropped",
                    "gaps_dropped",
                )
            }
            for key in ("rejected_by_reason", "ignored_by_reason"):
                market[key] = optional_count_map(row, key)
            for key in (
                "last_receive_ts_ms",
                "last_receive_age_ms",
                "last_exchange_ts_ms",
            ):
                market[key] = optional_count(row, key)
            for key in (
                "subscription_status",
                "coverage_status",
                "proof_window_status",
            ):
                raw = row.get(key)
                allowed = (
                    allowed_subscription_statuses
                    if key == "subscription_status"
                    else (
                        allowed_coverage_statuses
                        if key == "coverage_status"
                        else allowed_proof_window_statuses
                    )
                )
                if raw is not None and (not isinstance(raw, str) or raw not in allowed):
                    return None
                market[key] = raw
            connection_id = row.get("last_connection_id")
            if connection_id is not None and not isinstance(connection_id, str):
                return None
            market["last_connection_id"] = connection_id
            continuity = row.get("sequence_continuity_proven")
            if continuity is not None and type(continuity) is not bool:
                return None
            market["sequence_continuity_proven"] = continuity

            attempts_raw = row.get("subscription_attempts")
            attempts = (
                _validated_subscription_attempts(
                    attempts_raw,
                    expected_type="l2Book",
                )
                if attempts_raw is not None
                else None
            )
            if attempts_raw is not None and (
                attempts is None or any(item["identity"] != coin for item in attempts)
            ):
                return None
            market["subscription_attempts"] = attempts

            gaps_raw = row.get("gaps")
            if gaps_raw is None:
                market["gaps"] = None
            else:
                if not isinstance(gaps_raw, list) or len(gaps_raw) > 256:
                    return None
                gaps = [_validated_l2_diagnostic_gap(gap) for gap in gaps_raw]
                if any(gap is None for gap in gaps):
                    return None
                market["gaps"] = gaps
            open_gap_raw = row.get("open_gap")
            open_gap = (
                _validated_l2_diagnostic_gap(open_gap_raw)
                if open_gap_raw is not None
                else None
            )
            if open_gap_raw is not None and open_gap is None:
                return None
            market["open_gap"] = open_gap
            market_rows[coin] = market
        result["markets"] = dict(sorted(market_rows.items()))

        for key in ("connection_events", "unknown_market_rejections"):
            raw_events = value.get(key)
            if raw_events is None:
                result[key] = None
                continue
            if not isinstance(raw_events, list) or len(raw_events) > 256:
                return None
            events: list[dict[str, Any]] = []
            for raw_event in raw_events:
                if not isinstance(raw_event, dict):
                    return None
                event_time = _exact_nonnegative_int(raw_event.get("time_ms"))
                connection_id = raw_event.get("connection_id")
                if (
                    event_time is None
                    or not isinstance(connection_id, str)
                    or not connection_id
                ):
                    return None
                if key == "connection_events":
                    event = raw_event.get("event")
                    raw_coins = raw_event.get("markets")
                    if (
                        not isinstance(event, str)
                        or event not in {"connected", "disconnect"}
                        or not isinstance(raw_coins, list)
                        or any(not isinstance(coin, str) or not coin for coin in raw_coins)
                    ):
                        return None
                    item = {
                        "event": event,
                        "time_ms": event_time,
                        "connection_id": connection_id[:128],
                        "markets": sorted(set(raw_coins)),
                    }
                    error_class = raw_event.get("error_class")
                    if error_class is not None and not isinstance(error_class, str):
                        return None
                    item["error_class"] = (
                        error_class[:128] if isinstance(error_class, str) else None
                    )
                else:
                    reason = raw_event.get("reason")
                    if not isinstance(reason, str) or not reason:
                        return None
                    item = {
                        "time_ms": event_time,
                        "connection_id": connection_id[:128],
                        "reason": reason[:128],
                    }
                events.append(item)
            result[key] = events

        coverage_claim = value.get("coverage_claim")
        if coverage_claim is not None and coverage_claim != "NOT_PROVEN":
            return None
        result["coverage_claim"] = coverage_claim
        proof_window_status = value.get("required_market_proof_window_status")
        if proof_window_status is not None and (
            not isinstance(proof_window_status, str)
            or proof_window_status not in {
                "UNAVAILABLE", "UNPROVEN", "UNMEASURABLE",
            }
        ):
            return None
        result["required_market_proof_window_status"] = proof_window_status
        freshness_policy = value.get("freshness_policy")
        if freshness_policy is not None and not isinstance(freshness_policy, str):
            return None
        result["freshness_policy"] = freshness_policy
        return result
    except ValueError:
        return None
