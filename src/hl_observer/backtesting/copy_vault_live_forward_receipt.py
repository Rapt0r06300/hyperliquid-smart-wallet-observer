"""Authoritative DIRECT_LIVE_PAPER forward receipt producer and verifier.

Binds live post-freeze observations processed by the canonical PAPER engine
(`FusionPaperEngineSummary`) to a frozen Copy-Vault candidate inside a
hash-chained, append-only ledger (`runtime/paper_forward/DIRECT_LIVE_PAPER_LEDGER.jsonl`).

Caller-supplied or self-attested receipt mappings are never accepted on their own:
verification fails closed unless the exact receipt is present in a valid,
symlink-free, hash-chained ledger under `root`.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hl_observer.alerts.durability import SingleWriterFileLock
from hl_observer.backtesting.copy_vault_forward_binding import (  # noqa: F401 - 10/12/2026 : sortis (taille)
    ACTIVE_CANDIDATE_BINDING_RELPATH,
    ACTIVE_CANDIDATE_BINDING_SCHEMA,
    _runtime_candidate_matches,
    load_active_forward_candidate_binding,
    write_active_forward_candidate_binding,
)
from hl_observer.backtesting.copy_vault_forward_primitives import (  # noqa: F401 - 10/12/2026 : sortis (taille)
    _HEX_CHARS,
    _LIVE_FORWARD_CHAIN_GENESIS,
    _LIVE_FORWARD_LEGACY_RECEIPT_SCHEMA,
    _REQUIRED_DIGEST_FIELDS,
    LIVE_FORWARD_LEDGER_ENTRY_SCHEMA,
    LIVE_FORWARD_LEDGER_RECOVERY_SCHEMA,
    LIVE_FORWARD_LEDGER_RELPATH,
    LIVE_FORWARD_LOCK_NAME,
    LIVE_FORWARD_OBSERVATION_MODE,
    LIVE_FORWARD_RECEIPT_SCHEMA,
    LIVE_FORWARD_SOURCE,
    _canonical_sha256,
    _has_symlink_component,
    _is_sha256_hex,
    _is_strict_int,
    _ledger_paths,
    _now_ms,
)

if TYPE_CHECKING:
    from hl_observer.paper_trading.fusion_paper_engine_adapter import FusionPaperEngineSummary


def _paper_summary_evidence_digest(paper_summary: FusionPaperEngineSummary) -> tuple[str, int, int]:
    if getattr(paper_summary, "paper_only", None) is not True:
        raise ValueError("LIVE_FORWARD_PAPER_ONLY_REQUIRED")
    if getattr(paper_summary, "real_execution", None) is not False:
        raise ValueError("LIVE_FORWARD_REAL_EXECUTION_FORBIDDEN")
    decisions = getattr(paper_summary, "decisions", None)
    if not isinstance(decisions, (tuple, list)) or not decisions:
        raise ValueError("LIVE_FORWARD_PAPER_DECISIONS_REQUIRED")
    summary_dict = paper_summary.as_dict()
    decision_rows = summary_dict.get("decisions")
    if not isinstance(decision_rows, list) or not decision_rows:
        raise ValueError("LIVE_FORWARD_PAPER_DECISIONS_REQUIRED")
    if len(decision_rows) != len(decisions):
        raise ValueError("LIVE_FORWARD_PAPER_DECISION_COUNT_MISMATCH")
    canonical_decisions = []
    for row in decision_rows:
        if not isinstance(row, Mapping):
            raise ValueError("LIVE_FORWARD_PAPER_DECISION_INVALID")
        ev_hash = row.get("evidence_hash")
        if not isinstance(ev_hash, str) or not ev_hash.strip():
            raise ValueError("LIVE_FORWARD_PAPER_EVIDENCE_HASH_REQUIRED")
        accepted = row.get("accepted")
        if type(accepted) is not bool:
            raise ValueError("LIVE_FORWARD_PAPER_DECISION_ACCEPTANCE_INVALID")
        canonical_decisions.append({
            "accepted": accepted,
            "candidate_attribution": (row.get("decision_context") or {}).get("copy_vault_frozen_candidate"),
            "decision_timestamp_ms": row.get("decision_timestamp_ms"),
            "evidence_hash": ev_hash,
            "equity_usdt": row.get("equity_usdt"),
            "drawdown_usdt": row.get("drawdown_usdt"),
            "reason_codes": list(row.get("reason_codes") or ()),
        })
    accepted_count = summary_dict.get("accepted_count")
    if not _is_strict_int(accepted_count) or accepted_count != sum(row["accepted"] for row in canonical_decisions):
        raise ValueError("LIVE_FORWARD_PAPER_ACCEPTED_COUNT_MISMATCH")
    evidence_payload = {
        "paper_only": True,
        "real_execution": False,
        "accepted_count": accepted_count,
        "equity_usdt": summary_dict.get("equity_usdt"),
        "drawdown_usdt": summary_dict.get("drawdown_usdt"),
        "decisions": canonical_decisions,
    }
    return (
        _canonical_sha256(evidence_payload),
        len(canonical_decisions),
        accepted_count,
    )


def _paper_decision_events(paper_summary: FusionPaperEngineSummary) -> list[dict[str, Any]]:
    """Use engine decision timestamps and identities, never a caller's invented history."""
    decisions = getattr(paper_summary, "decisions", None)
    rows = paper_summary.as_dict().get("decisions")
    if not isinstance(decisions, (tuple, list)) or not isinstance(rows, list) or not decisions:
        raise ValueError("LIVE_FORWARD_PAPER_DECISIONS_REQUIRED")
    if len(decisions) != len(rows):
        raise ValueError("LIVE_FORWARD_PAPER_DECISION_COUNT_MISMATCH")
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    for decision, row in zip(decisions, rows, strict=True):
        event_id = getattr(decision, "evidence_hash", None)
        timestamp = getattr(decision, "decision_timestamp_ms", None)
        if (
            not isinstance(row, Mapping)
            or not isinstance(event_id, str) or not event_id.strip() or len(event_id) > 512
            or not _is_strict_int(timestamp) or timestamp <= 0
            or row.get("evidence_hash") != event_id
            or row.get("decision_timestamp_ms") != timestamp
        ):
            raise ValueError("LIVE_FORWARD_PAPER_DECISION_EVENT_INVALID")
        if event_id in seen:
            raise ValueError("LIVE_FORWARD_OBSERVATION_EVENT_IDS_DUPLICATED")
        seen.add(event_id)
        events.append({"event_id": event_id, "observed_at_ms": timestamp})
    return events


def _load_verified_ledger_entries_unlocked(ledger_path: Path) -> list[dict[str, Any]]:
    if not ledger_path.exists():
        return []
    raw_text = ledger_path.read_text(encoding="utf-8")
    entries: list[dict[str, Any]] = []
    expected_prev = _LIVE_FORWARD_CHAIN_GENESIS
    for raw_line in raw_text.splitlines():
        if not raw_line.strip():
            continue
        parsed = json.loads(raw_line)
        if not isinstance(parsed, Mapping):
            raise ValueError("LIVE_FORWARD_LEDGER_ENTRY_NOT_MAPPING")
        if parsed.get("schema_version") != LIVE_FORWARD_LEDGER_ENTRY_SCHEMA:
            raise ValueError("LIVE_FORWARD_LEDGER_SCHEMA_INVALID")
        if parsed.get("previous_entry_sha256") != expected_prev:
            raise ValueError("LIVE_FORWARD_LEDGER_CHAIN_BROKEN")
        entry_sha = parsed.get("entry_sha256")
        if not _is_sha256_hex(entry_sha):
            raise ValueError("LIVE_FORWARD_LEDGER_HASH_INVALID")
        body = {k: v for k, v in parsed.items() if k != "entry_sha256"}
        if _canonical_sha256(body) != entry_sha:
            raise ValueError("LIVE_FORWARD_LEDGER_DIGEST_MISMATCH")
        entries.append(dict(parsed))
        expected_prev = entry_sha
    return entries


def _validate_ledger_entry(parsed: object, expected_prev: str) -> dict[str, Any]:
    if not isinstance(parsed, Mapping):
        raise ValueError("LIVE_FORWARD_LEDGER_ENTRY_NOT_MAPPING")
    if parsed.get("schema_version") != LIVE_FORWARD_LEDGER_ENTRY_SCHEMA:
        raise ValueError("LIVE_FORWARD_LEDGER_SCHEMA_INVALID")
    if parsed.get("previous_entry_sha256") != expected_prev:
        raise ValueError("LIVE_FORWARD_LEDGER_CHAIN_BROKEN")
    entry_sha = parsed.get("entry_sha256")
    if not _is_sha256_hex(entry_sha):
        raise ValueError("LIVE_FORWARD_LEDGER_HASH_INVALID")
    body = {k: v for k, v in parsed.items() if k != "entry_sha256"}
    if _canonical_sha256(body) != entry_sha:
        raise ValueError("LIVE_FORWARD_LEDGER_DIGEST_MISMATCH")
    return dict(parsed)


def _parse_verified_ledger_bytes(raw: bytes) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    expected_prev = _LIVE_FORWARD_CHAIN_GENESIS
    for raw_line in raw.splitlines():
        if not raw_line.strip():
            continue
        try:
            parsed = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("LIVE_FORWARD_LEDGER_JSON_INVALID") from exc
        entry = _validate_ledger_entry(parsed, expected_prev)
        entries.append(entry)
        expected_prev = entry["entry_sha256"]
    return entries


def _create_or_verify_recovery_file(path: Path, content: bytes) -> None:
    if path.is_symlink():
        raise OSError("LIVE_FORWARD_LEDGER_RECOVERY_SYMLINKED")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError as exc:
        if path.read_bytes() != content:
            raise OSError("LIVE_FORWARD_LEDGER_RECOVERY_ARTIFACT_CONFLICT") from exc
        return
    try:
        view = memoryview(content)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("LIVE_FORWARD_LEDGER_RECOVERY_WRITE_INCOMPLETE")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _persist_recovery_proof(
    ledger_path: Path,
    *,
    action: str,
    original: bytes,
    verified_prefix: bytes,
    tail: bytes,
    verified_entry_count: int,
) -> dict[str, Any]:
    tail_sha = hashlib.sha256(tail).hexdigest()
    recovery_id = hashlib.sha256(verified_prefix + b"\x00" + tail).hexdigest()
    artifact_path = ledger_path.with_name(f"{ledger_path.name}.recovery-{recovery_id}.partial")
    proof_path = ledger_path.with_name(f"{ledger_path.name}.recovery-{recovery_id}.json")
    proof: dict[str, Any] = {
        "schema_version": LIVE_FORWARD_LEDGER_RECOVERY_SCHEMA,
        "recovery_id": recovery_id,
        "action": action,
        "ledger_name": ledger_path.name,
        "original_ledger_bytes": len(original),
        "verified_prefix_bytes": len(verified_prefix),
        "verified_prefix_sha256": hashlib.sha256(verified_prefix).hexdigest(),
        "verified_entry_count": verified_entry_count,
        "preserved_fragment_name": artifact_path.name,
        "preserved_fragment_bytes": len(tail),
        "preserved_fragment_sha256": tail_sha,
    }
    proof_bytes = (
        json.dumps(proof, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        + "\n"
    ).encode("utf-8")
    _create_or_verify_recovery_file(artifact_path, tail)
    _create_or_verify_recovery_file(proof_path, proof_bytes)
    return {**proof, "recovery_proof_sha256": hashlib.sha256(proof_bytes).hexdigest()}


def _recover_incomplete_trailing_entry_unlocked(ledger_path: Path) -> dict[str, Any] | None:
    """Recover only an unterminated tail, preserving its exact bytes and proof first.

    Complete newline-terminated records and complete-but-invalid JSON objects are never
    truncated or skipped. A malformed, unterminated fragment is quarantined only after
    the complete prefix has passed the hash-chain check. A valid JSON record missing its
    final newline is preserved and its framing terminator is completed instead.
    """
    if not ledger_path.exists():
        return None
    original = ledger_path.read_bytes()
    if not original or original.endswith(b"\n"):
        _parse_verified_ledger_bytes(original)
        return None

    last_newline = original.rfind(b"\n")
    prefix = original[: last_newline + 1] if last_newline >= 0 else b""
    tail = original[last_newline + 1 :]
    entries = _parse_verified_ledger_bytes(prefix)
    expected_prev = entries[-1]["entry_sha256"] if entries else _LIVE_FORWARD_CHAIN_GENESIS

    try:
        parsed_tail = json.loads(tail.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        proof = _persist_recovery_proof(
            ledger_path,
            action="QUARANTINED_UNTERMINATED_FRAGMENT",
            original=original,
            verified_prefix=prefix,
            tail=tail,
            verified_entry_count=len(entries),
        )
        with ledger_path.open("r+b") as stream:
            stream.truncate(len(prefix))
            stream.flush()
            os.fsync(stream.fileno())
        return proof

    _validate_ledger_entry(parsed_tail, expected_prev)
    proof = _persist_recovery_proof(
        ledger_path,
        action="COMPLETED_VALID_RECORD_TERMINATOR",
        original=original,
        verified_prefix=prefix,
        tail=tail,
        verified_entry_count=len(entries),
    )
    flags = os.O_APPEND | os.O_WRONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(ledger_path, flags)
    try:
        if os.write(fd, b"\n") != 1:
            raise OSError("LIVE_FORWARD_LEDGER_TERMINATOR_WRITE_INCOMPLETE")
        os.fsync(fd)
    finally:
        os.close(fd)
    return proof


def _receipt_observation_identity(receipt: Mapping[str, Any]) -> str | None:
    if receipt.get("schema_version") != LIVE_FORWARD_RECEIPT_SCHEMA:
        return None
    identity_fields = (
        "candidate_id",
        "frozen_at_ms",
        "first_observed_at_ms",
        "last_observed_at_ms",
        "observation_count",
        "observation_event_count",
        "observation_instant_count",
        "observation_timestamps_sha256",
        "observation_events_sha256",
        "paper_ledger_evidence_sha256",
        *_REQUIRED_DIGEST_FIELDS,
    )
    identity = {field: receipt.get(field) for field in identity_fields}
    try:
        return _canonical_sha256(identity)
    except (TypeError, ValueError):
        return None


def _legacy_receipt_observation_identity(receipt: Mapping[str, Any]) -> str | None:
    """Conservatively identify old observation windows, which cannot prove v4 binding."""
    if receipt.get("schema_version") not in {
        _LIVE_FORWARD_LEGACY_RECEIPT_SCHEMA,
        "hypersmart.copy_vault_live_forward_receipt.v3",
    }:
        return None
    identity_fields = (
        "candidate_id",
        "frozen_at_ms",
        "first_observed_at_ms",
        "last_observed_at_ms",
        "observation_count",
        *_REQUIRED_DIGEST_FIELDS,
    )
    identity = {field: receipt.get(field) for field in identity_fields}
    try:
        return _canonical_sha256(identity)
    except (TypeError, ValueError):
        return None


def _append_jsonl_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    encoded = (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(path, flags, 0o600)
    try:
        view = memoryview(encoded)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("LIVE_FORWARD_LEDGER_WRITE_INCOMPLETE")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def emit_direct_live_paper_receipt(
    root: str | Path,
    *,
    candidate_id: str,
    parameters_sha256: str,
    engine_source_sha256: str,
    campaign_config_sha256: str,
    selection_digest: str,
    source_asset_inventory_sha256: str,
    source_catalog_sha256: str,
    frozen_at_ms: int,
    paper_summary: FusionPaperEngineSummary,
    observation_timestamps_ms: Sequence[int],
    observation_event_ids: Sequence[str] | None = None,
    ttl_ms: int = 86_400_000,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Emit and persist an authoritative DIRECT_LIVE_PAPER receipt bound to PAPER engine output."""
    base = Path(root)
    current_ms = _now_ms(now_ms)
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise ValueError("LIVE_FORWARD_CANDIDATE_ID_REQUIRED")
    if not _is_strict_int(frozen_at_ms) or frozen_at_ms <= 0:
        raise ValueError("LIVE_FORWARD_FROZEN_AT_MS_INVALID")
    if not _is_strict_int(ttl_ms) or ttl_ms <= 0:
        raise ValueError("LIVE_FORWARD_TTL_MS_INVALID")

    digests = {
        "parameters_sha256": parameters_sha256,
        "selection_digest": selection_digest,
        "source_asset_inventory_sha256": source_asset_inventory_sha256,
        "source_catalog_sha256": source_catalog_sha256,
        "engine_source_sha256": engine_source_sha256,
        "campaign_config_sha256": campaign_config_sha256,
    }
    for field_name, digest_val in digests.items():
        if not _is_sha256_hex(digest_val):
            raise ValueError(f"LIVE_FORWARD_DIGEST_INVALID:{field_name}")

    obs_list = list(observation_timestamps_ms)
    if not obs_list or not all(_is_strict_int(ts) and ts > 0 for ts in obs_list):
        raise ValueError("LIVE_FORWARD_OBSERVATIONS_INVALID")
    if observation_event_ids is not None:
        event_ids = list(observation_event_ids)
        if len(event_ids) != len(obs_list) or any(
            not isinstance(event_id, str) or not event_id.strip() or len(event_id) > 512
            for event_id in event_ids
        ):
            raise ValueError("LIVE_FORWARD_OBSERVATION_EVENT_IDS_INVALID")
        if len(set(event_ids)) != len(event_ids):
            raise ValueError("LIVE_FORWARD_OBSERVATION_EVENT_IDS_DUPLICATED")
    first_obs = min(obs_list)
    last_obs = max(obs_list)
    if first_obs <= frozen_at_ms:
        raise ValueError("LIVE_FORWARD_OBSERVATION_NOT_POST_FREEZE")
    if last_obs > current_ms:
        raise ValueError("LIVE_FORWARD_OBSERVATION_FUTURE_DATED")

    paper_evidence_sha, decision_count, accepted_count = _paper_summary_evidence_digest(
        paper_summary
    )
    decision_events = _paper_decision_events(paper_summary)
    if obs_list != [event["observed_at_ms"] for event in decision_events]:
        raise ValueError("LIVE_FORWARD_OBSERVATIONS_NOT_BOUND_TO_PAPER_DECISIONS")
    if observation_event_ids is not None and event_ids != [event["event_id"] for event in decision_events]:
        raise ValueError("LIVE_FORWARD_OBSERVATION_IDS_NOT_BOUND_TO_PAPER_DECISIONS")
    observation_events = sorted(
        decision_events,
        key=lambda item: (item["observed_at_ms"], item["event_id"]),
    )

    if not _runtime_candidate_matches(paper_summary, {"candidate_id": candidate_id.strip(), **digests}):
        raise ValueError("LIVE_FORWARD_FROZEN_CANDIDATE_NOT_APPLIED")
    receipt: dict[str, Any] = {
        "schema_version": LIVE_FORWARD_RECEIPT_SCHEMA,
        "candidate_attribution_proven": True,
        "status": "PROVEN",
        "source": LIVE_FORWARD_SOURCE,
        "observation_mode": LIVE_FORWARD_OBSERVATION_MODE,
        "observed_live": True,
        "paper_read_only": True,
        "real_execution": False,
        "candidate_id": candidate_id.strip(),
        "frozen_at_ms": frozen_at_ms,
        "first_observed_at_ms": first_obs,
        "last_observed_at_ms": last_obs,
        "observation_count": len(obs_list),
        "observation_event_count": len(observation_events),
        "observation_instant_count": len({row["observed_at_ms"] for row in observation_events}),
        "observation_timestamps_sha256": _canonical_sha256(sorted(obs_list)),
        "observation_events_sha256": _canonical_sha256(observation_events),
        "observation_events": observation_events,
        "ttl_ms": ttl_ms,
        "expires_at_ms": last_obs + ttl_ms,
        "paper_ledger_evidence_sha256": paper_evidence_sha,
        "paper_decision_count": decision_count,
        "paper_accepted_count": accepted_count,
        **digests,
    }
    receipt["receipt_sha256"] = _canonical_sha256(receipt)

    ledger_dir, ledger_path, lock_path = _ledger_paths(base)
    if _has_symlink_component(base, (ledger_path, lock_path)):
        raise OSError("LIVE_FORWARD_LEDGER_SYMLINKED")
    ledger_dir.mkdir(parents=True, exist_ok=True)
    if _has_symlink_component(base, (ledger_path, lock_path)):
        raise OSError("LIVE_FORWARD_LEDGER_SYMLINKED")

    observation_identity = _receipt_observation_identity(receipt)
    legacy_observation_identity = _legacy_receipt_observation_identity(
        {**receipt, "schema_version": _LIVE_FORWARD_LEGACY_RECEIPT_SCHEMA}
    )
    with SingleWriterFileLock(lock_path):
        _recover_incomplete_trailing_entry_unlocked(ledger_path)
        existing = _load_verified_ledger_entries_unlocked(ledger_path)
        if observation_identity is not None:
            for existing_entry in existing:
                previous_receipt = existing_entry.get("receipt")
                if not isinstance(previous_receipt, Mapping):
                    continue
                if _legacy_receipt_observation_identity(previous_receipt) == legacy_observation_identity:
                    # Preserve the old record without presenting it as newly verified.
                    raise ValueError("LIVE_FORWARD_LEGACY_OBSERVATION_ALREADY_RECORDED")
                if _receipt_observation_identity(previous_receipt) == observation_identity:
                    # Idempotent replay returns the original expiry. It never refreshes
                    # freshness or adds another copy of the same observation.
                    return dict(previous_receipt)
        if receipt["expires_at_ms"] <= current_ms:
            raise ValueError("LIVE_FORWARD_OBSERVATION_EXPIRED")
        prev_hash = existing[-1]["entry_sha256"] if existing else _LIVE_FORWARD_CHAIN_GENESIS
        entry_body: dict[str, Any] = {
            "schema_version": LIVE_FORWARD_LEDGER_ENTRY_SCHEMA,
            "previous_entry_sha256": prev_hash,
            "recorded_at_ms": current_ms,
            "receipt": receipt,
        }
        entry = {**entry_body, "entry_sha256": _canonical_sha256(entry_body)}
        _append_jsonl_atomic(ledger_path, entry)

    return receipt


def verify_direct_live_paper_receipt(
    result: Mapping[str, Any],
    *,
    root: str | Path | None,
    now_ms: int | None = None,
    expected_engine_source_sha256: str | None = None,
) -> bool:
    """Verify a DIRECT_LIVE_PAPER receipt against the authoritative hash-chained PAPER ledger.

    Returns False on any missing ledger, self-attested mapping, symlink, broken chain,
    expired receipt, pre-freeze or future-dated observation, or binding mismatch. Under
    the ledger lock it may isolate an unterminated partial tail after preserving its exact
    bytes and recovery proof; complete doubtful records are never rewritten.
    """
    if root is None or not isinstance(result, Mapping):
        return False
    try:
        current_ms = _now_ms(now_ms)
        receipt = result.get("forward_observation_receipt")
        forward = result.get("forward")
        if not isinstance(receipt, Mapping) or not isinstance(forward, Mapping):
            return False

        if (
            receipt.get("schema_version") != LIVE_FORWARD_RECEIPT_SCHEMA
            or receipt.get("status") != "PROVEN"
            or receipt.get("candidate_attribution_proven") is not True
            or receipt.get("source") != LIVE_FORWARD_SOURCE
            or receipt.get("observation_mode") != LIVE_FORWARD_OBSERVATION_MODE
            or receipt.get("observed_live") is not True
            or receipt.get("paper_read_only") is not True
            or receipt.get("real_execution") is not False
        ):
            return False

        receipt_sha = receipt.get("receipt_sha256")
        if not _is_sha256_hex(receipt_sha):
            return False
        if (
            forward.get("observed_live") is not True
            or forward.get("observation_mode") != LIVE_FORWARD_OBSERVATION_MODE
            or forward.get("receipt_sha256") != receipt_sha
        ):
            return False

        body = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
        if _canonical_sha256(body) != receipt_sha:
            return False

        if (
            not _is_sha256_hex(receipt.get("paper_ledger_evidence_sha256"))
            or not _is_sha256_hex(receipt.get("observation_timestamps_sha256"))
            or not _is_sha256_hex(receipt.get("observation_events_sha256"))
            or not _is_strict_int(receipt.get("paper_decision_count"))
            or int(receipt["paper_decision_count"]) < 1
            or not _is_strict_int(receipt.get("paper_accepted_count"))
            or not 0 <= int(receipt["paper_accepted_count"]) <= int(receipt["paper_decision_count"])
        ):
            return False

        frozen_at = receipt.get("frozen_at_ms")
        first_obs = receipt.get("first_observed_at_ms")
        last_obs = receipt.get("last_observed_at_ms")
        obs_count = receipt.get("observation_count")
        event_count = receipt.get("observation_event_count")
        instant_count = receipt.get("observation_instant_count")
        ttl_ms = receipt.get("ttl_ms")
        expires_at = receipt.get("expires_at_ms")
        if not all(
            _is_strict_int(v) and v > 0
            for v in (
                frozen_at, first_obs, last_obs, obs_count, event_count,
                instant_count, ttl_ms, expires_at,
            )
        ):
            return False
        if event_count != obs_count or instant_count > event_count:
            return False
        events = receipt.get("observation_events")
        if not isinstance(events, list) or len(events) != event_count:
            return False
        if any(
            not isinstance(event, Mapping)
            or set(event) != {"event_id", "observed_at_ms"}
            or not isinstance(event.get("event_id"), str)
            or not event["event_id"].strip() or len(event["event_id"]) > 512
            or not _is_strict_int(event.get("observed_at_ms"))
            or event["observed_at_ms"] <= 0
            for event in events
        ):
            return False
        times = [event["observed_at_ms"] for event in events]
        if (
            len({event["event_id"] for event in events}) != event_count
            or event_count != receipt["paper_decision_count"]
            or events != sorted(events, key=lambda event: (event["observed_at_ms"], event["event_id"]))
            or min(times) != first_obs or max(times) != last_obs
            or len(set(times)) != instant_count
            or _canonical_sha256(sorted(times)) != receipt["observation_timestamps_sha256"]
            or _canonical_sha256(events) != receipt["observation_events_sha256"]
        ):
            return False
        if not (first_obs > frozen_at and last_obs >= first_obs):
            return False
        if (
            instant_count > last_obs - first_obs + 1
            or ((instant_count == 1) != (first_obs == last_obs))
        ):
            return False
        if expires_at != last_obs + ttl_ms:
            return False
        if last_obs > current_ms or expires_at <= current_ms:
            return False

        selected = result.get("selected_candidate")
        freeze = selected.get("freeze") if isinstance(selected, Mapping) else None
        if not isinstance(freeze, Mapping):
            return False

        expected_candidate_id = freeze.get("campaign_id") or result.get("candidate_id")
        if (
            not isinstance(expected_candidate_id, str)
            or not expected_candidate_id.strip()
            or receipt.get("candidate_id") != expected_candidate_id
        ):
            return False
        if (
            result.get("candidate_id") is not None
            and result.get("candidate_id") != receipt.get("candidate_id")
        ):
            return False

        parameters = freeze.get("parameters")
        if not isinstance(parameters, Mapping) or not parameters:
            return False
        # Reject malformed/non-finite parameters before using the registry's canonical hash.
        json.dumps(dict(parameters), allow_nan=False)
        from hl_observer.simulation.economic_freeze_registry import parameter_hash
        if (
            freeze.get("parameters_sha256") != receipt.get("parameters_sha256")
            or parameter_hash(parameters) != receipt.get("parameters_sha256")
            or not _is_strict_int(freeze.get("frozen_at_ms"))
            or freeze.get("frozen_at_ms") != frozen_at
        ):
            return False

        for field_name in _REQUIRED_DIGEST_FIELDS:
            val = receipt.get(field_name)
            if not _is_sha256_hex(val):
                return False
            if field_name != "parameters_sha256" and result.get(field_name) != val:
                return False

        if (
            expected_engine_source_sha256 is not None
            and receipt.get("engine_source_sha256") != expected_engine_source_sha256
        ):
            return False

        base = Path(root)
        _, ledger_path, lock_path = _ledger_paths(base)
        if _has_symlink_component(base, (ledger_path, lock_path)):
            return False
        if not ledger_path.exists():
            return False

        with SingleWriterFileLock(lock_path):
            _recover_incomplete_trailing_entry_unlocked(ledger_path)
            entries = _load_verified_ledger_entries_unlocked(ledger_path)

        expected_receipt = dict(receipt)
        return any(
            isinstance(entry.get("receipt"), Mapping)
            and dict(entry["receipt"]) == expected_receipt
            for entry in entries
        )
    except Exception:
        return False


def maybe_emit_direct_live_paper_receipt_for_runtime(
    root: str | Path,
    *,
    paper_summary: FusionPaperEngineSummary,
    observed_at_ms: int,
    binding: Mapping[str, Any] | None = None,
    now_ms: int | None = None,
) -> dict[str, Any] | None:
    """Emit a DIRECT_LIVE_PAPER receipt when a live PAPER runtime has an active frozen binding."""
    if not getattr(paper_summary, "decisions", None):
        return None
    if not _is_strict_int(observed_at_ms) or observed_at_ms <= 0:
        return None
    try:
        decision_rows = paper_summary.as_dict().get("decisions")
    except Exception:
        return None
    if not isinstance(decision_rows, list) or not decision_rows:
        return None
    event_ids = [
        row.get("evidence_hash") if isinstance(row, Mapping) else None
        for row in decision_rows
    ]
    if (
        len(decision_rows) != len(paper_summary.decisions)
        or any(not isinstance(event_id, str) or not event_id.strip() for event_id in event_ids)
        or len(set(event_ids)) != len(event_ids)
    ):
        return None
    try:
        events = _paper_decision_events(paper_summary)
    except (TypeError, ValueError):
        return None
    if any(event["observed_at_ms"] != observed_at_ms for event in events):
        return None
    active = dict(binding) if isinstance(binding, Mapping) else load_active_forward_candidate_binding(root)
    if not active or not _runtime_candidate_matches(paper_summary, active):
        return None
    return emit_direct_live_paper_receipt(
        root,
        candidate_id=str(active["candidate_id"]),
        parameters_sha256=str(active["parameters_sha256"]),
        engine_source_sha256=str(active["engine_source_sha256"]),
        campaign_config_sha256=str(active["campaign_config_sha256"]),
        selection_digest=str(active["selection_digest"]),
        source_asset_inventory_sha256=str(active["source_asset_inventory_sha256"]),
        source_catalog_sha256=str(active["source_catalog_sha256"]),
        frozen_at_ms=int(active["frozen_at_ms"]),
        paper_summary=paper_summary,
        observation_timestamps_ms=(int(observed_at_ms),) * len(event_ids),
        observation_event_ids=event_ids,
        ttl_ms=int(active.get("ttl_ms", 86_400_000)),
        now_ms=now_ms,
    )


__all__ = [
    "ACTIVE_CANDIDATE_BINDING_RELPATH",
    "ACTIVE_CANDIDATE_BINDING_SCHEMA",
    "LIVE_FORWARD_LEDGER_ENTRY_SCHEMA",
    "LIVE_FORWARD_LEDGER_RECOVERY_SCHEMA",
    "LIVE_FORWARD_LEDGER_RELPATH",
    "LIVE_FORWARD_OBSERVATION_MODE",
    "LIVE_FORWARD_RECEIPT_SCHEMA",
    "LIVE_FORWARD_SOURCE",
    "emit_direct_live_paper_receipt",
    "load_active_forward_candidate_binding",
    "maybe_emit_direct_live_paper_receipt_for_runtime",
    "verify_direct_live_paper_receipt",
    "write_active_forward_candidate_binding",
]
