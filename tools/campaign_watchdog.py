#!/usr/bin/env python3
"""Produce a durable, fail-closed campaign watchdog receipt."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PENDING_CONTROLLER_SLO_SECONDS = 15 * 60
HOT_HANDOFF_LEAD_SECONDS = 15 * 60
HOT_HANDOFF_DISPATCH_COOLDOWN_SECONDS = 30 * 60


def parse(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _run_state(run_id: str) -> tuple[str, str]:
    if not run_id:
        return "missing", ""
    try:
        cp = subprocess.run(
            ["gh", "run", "view", run_id, "--json", "status,conclusion"],
            text=True,
            capture_output=True,
            check=False,
        )
        if cp.returncode != 0:
            return "unknown", (cp.stderr or "").strip()[-300:]
        payload = json.loads(cp.stdout or "{}")
        return str(payload.get("status") or "unknown"), str(payload.get("conclusion") or "")
    except (OSError, ValueError):
        return "unknown", "gh_unavailable"


def _reconcile_finished_owner(
    row: dict,
    now: datetime,
    *,
    run_state=_run_state,
) -> bool:
    """Revoke a lease whose GitHub owner run has already terminated.

    A GitHub-hosted worker cannot make further progress after its owning run is
    completed. Keeping that lease alive until its wall-clock TTL expires can
    stall ANALYZE for hours. Preserve the failed ownership evidence, clear the
    lease, and mark the campaign STUCK so the canonical controller/proof
    workflow can reconcile or retry from durable state.
    """
    if row.get("schema_version") != "alina.resumable_campaign.v2":
        return False
    if str(row.get("status") or "") not in {
        "PENDING",
        "RUNNING",
        "CONTINUATION_REQUIRED",
        "STUCK",
    }:
        return False
    lease = row.get("lease")
    if not isinstance(lease, dict):
        return False
    owner = (
        lease.get("owner_run_id")
        or lease.get("owner")
        or lease.get("owner_id")
    )
    if not owner:
        return False
    owner_status, owner_conclusion = run_state(str(owner))
    if owner_status != "completed":
        return False

    previous_status = str(row.get("status") or "")
    previous_lease = dict(lease)
    timestamp = now.isoformat().replace("+00:00", "Z")
    reason = "OWNER_RUN_COMPLETED_WITH_ACTIVE_LEASE"
    row["lease"] = None
    row["status"] = "STUCK"
    row["status_reason"] = reason
    row["stuck_reason"] = reason
    row["updated_at"] = timestamp
    row.setdefault("history", []).append({
        "at_utc": timestamp,
        "event": "WATCHDOG_OWNER_RUN_TERMINATED",
        "previous_status": previous_status,
        "previous_lease": previous_lease,
        "owner_run_id": str(owner),
        "owner_run_status": owner_status,
        "owner_run_conclusion": owner_conclusion,
        "reason": reason,
    })
    return True



def _campaign_created_at(row: dict) -> datetime | None:
    raw = row.get("created_at_utc") or row.get("created_at") or row.get("updated_at")
    if not raw:
        return None
    try:
        return parse(raw)
    except (TypeError, ValueError):
        return None


def _market_handoff_key(row: dict) -> tuple[int, int, int] | None:
    if (
        not isinstance(row, dict)
        or row.get("kind") != "market_collection"
        or row.get("creation_phase") != "COLLECT"
    ):
        return None
    cursor = row.get("cursor") if isinstance(row.get("cursor"), dict) else {}
    try:
        epoch = int(row.get("phase_epoch"))
        shard_count = int(cursor.get("market_shard_count"))
        shard_index = int(cursor.get("market_shard_index"))
    except (TypeError, ValueError):
        return None
    if shard_count < 1 or shard_index < 0 or shard_index >= shard_count:
        return None
    return epoch, shard_count, shard_index


def _select_market_handoff_successor(
    predecessor: dict,
    candidates: list[dict],
    now: datetime,
    *,
    lead_seconds: float = HOT_HANDOFF_LEAD_SECONDS,
) -> tuple[dict | None, str]:
    """Select the newest pending campaign for the same stable market shard.

    Existing coins keep the same shard because market plans use sha256_coin_mod.
    The successor has a different campaign id, so its lease/concurrency domain is
    independent and can overlap the predecessor without sharing mutable ownership.
    """
    if predecessor.get("status") != "RUNNING":
        return None, "predecessor_not_running"
    key = _market_handoff_key(predecessor)
    if key is None:
        return None, "invalid_predecessor_shard"

    cursor = predecessor.get("cursor") if isinstance(predecessor.get("cursor"), dict) else {}
    marker = cursor.get("hot_handoff_successor_campaign_id")
    if marker:
        return None, "handoff_already_dispatched"

    lease = predecessor.get("lease")
    if not isinstance(lease, dict):
        return None, "predecessor_lease_missing"
    owner_run_id = str(
        lease.get("owner_run_id") or lease.get("owner") or lease.get("owner_id") or ""
    )
    if not owner_run_id:
        return None, "predecessor_owner_missing"
    acquired_raw = lease.get("acquired_at") or lease.get("acquired_at_utc")
    try:
        acquired_at = parse(acquired_raw)
        duration_s = max(1.0, float(cursor.get("duration_s") or 0))
    except (TypeError, ValueError):
        return None, "predecessor_timing_missing"
    elapsed_s = max(0.0, (now - acquired_at).total_seconds())
    trigger_after_s = max(0.0, duration_s - max(0.0, float(lead_seconds)))
    if elapsed_s < trigger_after_s:
        return None, "handoff_not_due"

    predecessor_created = _campaign_created_at(predecessor)
    viable: list[tuple[datetime, dict]] = []
    predecessor_id = str(predecessor.get("campaign_id") or "")
    for candidate in candidates:
        if candidate is predecessor:
            continue
        if candidate.get("status") != "PENDING" or candidate.get("lease") is not None:
            continue
        if _market_handoff_key(candidate) != key:
            continue
        candidate_id = str(candidate.get("campaign_id") or "")
        if not candidate_id or candidate_id == predecessor_id:
            continue
        # Keep all explicit safety declarations fail-closed.
        if (
            candidate.get("paper_only") is False
            or candidate.get("read_only") is False
            or candidate.get("real_execution") is True
        ):
            continue
        candidate_created = _campaign_created_at(candidate)
        if candidate_created is None:
            continue
        if predecessor_created is not None and candidate_created <= predecessor_created:
            continue
        viable.append((candidate_created, candidate))

    if not viable:
        return None, "handoff_successor_unavailable"
    viable.sort(key=lambda item: item[0], reverse=True)
    return viable[0][1], "handoff_ready"


def _dispatch_market_handoff(
    predecessor: dict,
    successor: dict,
    repository: str,
    now: datetime,
) -> tuple[bool, str]:
    predecessor_cursor = (
        predecessor.get("cursor") if isinstance(predecessor.get("cursor"), dict) else {}
    )
    lease = predecessor.get("lease") if isinstance(predecessor.get("lease"), dict) else {}
    predecessor_run_id = str(
        lease.get("owner_run_id") or lease.get("owner") or lease.get("owner_id") or ""
    )
    successor_id = str(successor.get("campaign_id") or "")
    if not predecessor_run_id or not successor_id:
        return False, "handoff_identity_missing"

    marker_raw = predecessor_cursor.get("hot_handoff_dispatch_at_utc")
    if marker_raw:
        try:
            if (
                parse(marker_raw)
                + timedelta(seconds=HOT_HANDOFF_DISPATCH_COOLDOWN_SECONDS)
                > now
            ):
                return False, "handoff_dispatch_recent"
        except (TypeError, ValueError):
            pass

    generation = int(
        predecessor_cursor.get("generation")
        if predecessor_cursor.get("generation") is not None
        else predecessor.get("chunk_index") or 0
    ) + 1
    timestamp = now.isoformat().replace("+00:00", "Z")
    command = [
        "gh", "workflow", "run", "resumable-campaign-worker.yml",
        "--repo", repository,
        "--ref", "main",
        "-f", f"campaign_id={successor_id}",
        "-f", f"phase_epoch={predecessor.get('phase_epoch')}",
        "-f", f"generation={generation}",
        "-f", f"predecessor_run_id={predecessor_run_id}",
        "-f", f"requested_handoff_at_utc={timestamp}",
    ]
    last_detail = "dispatch_failed"
    for attempt in range(1, 7):
        cp = subprocess.run(command, text=True, capture_output=True, check=False)
        if cp.returncode == 0:
            successor_cursor = (
                successor.get("cursor")
                if isinstance(successor.get("cursor"), dict)
                else {}
            )
            predecessor_cursor["hot_handoff_successor_campaign_id"] = successor_id
            predecessor_cursor["hot_handoff_dispatch_at_utc"] = timestamp
            predecessor_cursor["hot_handoff_predecessor_run_id"] = predecessor_run_id
            predecessor_cursor["hot_handoff_generation"] = generation
            predecessor_cursor["hot_handoff_predecessor_universe_digest"] = (
                predecessor_cursor.get("universe_digest")
            )
            predecessor_cursor["hot_handoff_successor_universe_digest"] = (
                successor_cursor.get("universe_digest")
            )
            predecessor["cursor"] = predecessor_cursor
            predecessor["updated_at"] = timestamp
            predecessor.setdefault("history", []).append({
                "at": timestamp,
                "event": "HOT_HANDOFF_SUCCESSOR_DISPATCHED",
                "predecessor_run_id": predecessor_run_id,
                "successor_campaign_id": successor_id,
                "generation": generation,
            })
            return True, "handoff_dispatched"

        last_detail = (cp.stderr or cp.stdout or "dispatch_failed").strip()[-500:]
        transient = any(
            marker in last_detail.lower()
            for marker in (
                "rate limit", "http 403", "http 429", "secondary rate",
                "temporar", "timeout", "timed out", "connection reset",
                "502", "503", "504",
            )
        )
        if not transient:
            return False, last_detail
        if attempt < 6:
            time.sleep(min(5 * attempt * attempt, 60))
    return False, f"bounded transient handoff retry exhausted: {last_detail}"


def _durable_collection_window(row: dict) -> dict | None:
    completed = row.get("completed_units")
    if not isinstance(completed, dict):
        return None
    candidates = []
    for unit_id, unit in completed.items():
        if not isinstance(unit, dict):
            continue
        result = unit.get("result")
        if not isinstance(result, dict) or result.get("durable_persisted") is not True:
            continue
        metrics = result.get("collection_metrics")
        if not isinstance(metrics, dict):
            continue
        try:
            started_at_ms = int(metrics.get("started_at_ms") or 0)
            ended_at_ms = int(metrics.get("ended_at_ms") or 0)
            record_count = int(metrics.get("record_count_observed") or 0)
            shard_count = int(metrics.get("shard_count") or 0)
        except (TypeError, ValueError):
            continue
        if (
            started_at_ms <= 0
            or ended_at_ms <= started_at_ms
            or record_count <= 0
            or shard_count <= 0
            or metrics.get("trade_count_coverage_complete") is not True
            or metrics.get("uncompressed_size_coverage_complete") is not True
        ):
            continue
        candidates.append({
            "unit_id": str(unit_id),
            "unit_sha256": str(unit.get("sha256") or ""),
            "started_at_ms": started_at_ms,
            "ended_at_ms": ended_at_ms,
            "record_count_observed": record_count,
            "shard_count": shard_count,
            "release_tag": result.get("release_tag"),
            "release_repository": result.get("release_repository"),
            "collection_plan_sha256": result.get("collection_plan_sha256"),
        })
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item["ended_at_ms"], item["unit_id"]), reverse=True)
    return candidates[0]


def _build_market_handoff_proof(
    predecessor: dict,
    successor: dict,
    *,
    observed_at: datetime,
) -> dict | None:
    predecessor_cursor = (
        predecessor.get("cursor") if isinstance(predecessor.get("cursor"), dict) else {}
    )
    successor_cursor = (
        successor.get("cursor") if isinstance(successor.get("cursor"), dict) else {}
    )
    successor_id = str(successor.get("campaign_id") or "")
    if (
        not successor_id
        or predecessor_cursor.get("hot_handoff_successor_campaign_id") != successor_id
    ):
        return None
    if _market_handoff_key(predecessor) != _market_handoff_key(successor):
        return None

    expected_predecessor_run = str(
        predecessor_cursor.get("hot_handoff_predecessor_run_id") or ""
    )
    observed_predecessor_run = str(successor_cursor.get("predecessor_run_id") or "")
    if (
        not expected_predecessor_run
        or observed_predecessor_run != expected_predecessor_run
    ):
        return None

    predecessor_window = _durable_collection_window(predecessor)
    successor_window = _durable_collection_window(successor)
    if predecessor_window is None or successor_window is None:
        return None

    overlap_start_ms = max(
        predecessor_window["started_at_ms"],
        successor_window["started_at_ms"],
    )
    overlap_end_ms = min(
        predecessor_window["ended_at_ms"],
        successor_window["ended_at_ms"],
    )
    overlap_ms = overlap_end_ms - overlap_start_ms
    if overlap_ms <= 0:
        return None

    epoch, shard_count, shard_index = _market_handoff_key(predecessor) or (0, 0, 0)
    proof = {
        "schema_version": "alina.collection_handoff_proof.v1",
        "phase": "COLLECT",
        "phase_epoch": epoch,
        "market_shard_count": shard_count,
        "market_shard_index": shard_index,
        "predecessor_campaign_id": predecessor.get("campaign_id"),
        "successor_campaign_id": successor_id,
        "predecessor_run_id": expected_predecessor_run,
        "successor_run_id": successor_cursor.get("last_run_id"),
        "requested_handoff_at_utc": successor_cursor.get(
            "requested_handoff_at_utc"
        ),
        "dispatch_at_utc": predecessor_cursor.get("hot_handoff_dispatch_at_utc"),
        "predecessor_universe_digest": predecessor_cursor.get("universe_digest"),
        "successor_universe_digest": successor_cursor.get("universe_digest"),
        "predecessor_window": predecessor_window,
        "successor_window": successor_window,
        "overlap_start_ms": overlap_start_ms,
        "overlap_end_ms": overlap_end_ms,
        "overlap_ms": overlap_ms,
        "durable_overlap_proven": True,
        "dedupe_required": True,
        "dedupe_contract": "canonical_dataset_v2_identity_reconciliation",
        "observed_at_utc": observed_at.isoformat().replace("+00:00", "Z"),
        "paper_only": True,
        "read_only": True,
        "real_execution": False,
    }
    proof["proof_digest"] = hashlib.sha256(
        json.dumps(proof, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return proof


def _update_collection_handoff_receipt(
    target: Path,
    rows: list[dict],
    phase: dict,
    now: datetime,
) -> dict:
    existing = {}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError, TypeError):
            existing = {}
    proofs_by_pair = {}
    for proof in existing.get("proofs") or []:
        if not isinstance(proof, dict):
            continue
        key = (
            str(proof.get("predecessor_campaign_id") or ""),
            str(proof.get("successor_campaign_id") or ""),
        )
        if all(key):
            proofs_by_pair[key] = proof

    rows_by_id = {
        str(row.get("campaign_id")): row
        for row in rows
        if isinstance(row, dict) and row.get("campaign_id")
    }
    for predecessor in rows_by_id.values():
        cursor = (
            predecessor.get("cursor")
            if isinstance(predecessor.get("cursor"), dict)
            else {}
        )
        successor_id = str(cursor.get("hot_handoff_successor_campaign_id") or "")
        if not successor_id:
            continue
        successor = rows_by_id.get(successor_id)
        if successor is None:
            continue
        proof = _build_market_handoff_proof(
            predecessor,
            successor,
            observed_at=now,
        )
        if proof is not None:
            proofs_by_pair[
                (
                    str(proof["predecessor_campaign_id"]),
                    str(proof["successor_campaign_id"]),
                )
            ] = proof

    proofs = sorted(
        proofs_by_pair.values(),
        key=lambda item: (
            int(item.get("phase_epoch") or 0),
            int(item.get("overlap_end_ms") or 0),
            str(item.get("predecessor_campaign_id") or ""),
        ),
    )
    current_epoch = int(phase.get("epoch") or 0)
    current_proofs = [
        proof
        for proof in proofs
        if proof.get("phase") == "COLLECT"
        and int(proof.get("phase_epoch") or 0) == current_epoch
        and proof.get("durable_overlap_proven") is True
    ]
    receipt = {
        "schema_version": "alina.collection_handoff_receipt.v1",
        "generated_at_utc": now.isoformat().replace("+00:00", "Z"),
        "phase": phase.get("phase"),
        "phase_epoch": current_epoch,
        "status": "READY" if current_proofs else "PENDING",
        "proof_count": len(proofs),
        "current_epoch_proof_count": len(current_proofs),
        "latest_current_epoch_proof": current_proofs[-1] if current_proofs else None,
        "proofs": proofs,
        "paper_only": True,
        "read_only": True,
        "real_execution": False,
    }
    receipt["receipt_digest"] = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    _write_atomic(target, receipt)
    return receipt


def _dispatch_successor(row: dict, repository: str, now: datetime) -> tuple[bool, str]:
    campaign_id = str(row.get("campaign_id") or "")
    cursor = row.get("cursor") if isinstance(row.get("cursor"), dict) else {}
    marker = cursor.get("successor_dispatch_at_utc")
    if marker:
        try:
            if parse(marker) + timedelta(minutes=20) > now:
                return False, "dispatch_recent"
        except (TypeError, ValueError):
            pass
    predecessor = str(cursor.get("last_run_id") or "")
    status, detail = _run_state(predecessor)
    if predecessor and status != "completed":
        return False, "predecessor_active"
    command = [
        "gh", "workflow", "run", "resumable-campaign-worker.yml",
        "--repo", repository,
        "--ref", "main",
        "-f", f"campaign_id={campaign_id}",
        "-f", f"phase_epoch={row.get('phase_epoch')}",
        "-f", f"generation={int(row.get('chunk_index') or 0)}",
        "-f", f"predecessor_run_id={predecessor or 'unknown'}",
        "-f", f"requested_handoff_at_utc={now.isoformat().replace('+00:00', 'Z')}",
    ]
    last_detail = "dispatch_failed"
    for attempt in range(1, 7):
        cp = subprocess.run(command, text=True, capture_output=True, check=False)
        if cp.returncode == 0:
            cursor["successor_dispatch_at_utc"] = now.isoformat().replace("+00:00", "Z")
            row["cursor"] = cursor
            row["updated_at"] = now.isoformat().replace("+00:00", "Z")
            return True, "dispatched"

        last_detail = (cp.stderr or cp.stdout or "dispatch_failed").strip()[-500:]
        transient = any(
            marker in last_detail.lower()
            for marker in (
                "rate limit",
                "http 403",
                "http 429",
                "secondary rate",
                "temporar",
                "timeout",
                "timed out",
                "connection reset",
                "502",
                "503",
                "504",
            )
        )
        if not transient:
            return False, last_detail
        if attempt < 6:
            time.sleep(min(5 * attempt * attempt, 60))

    return False, f"bounded transient dispatch retry exhausted: {last_detail}"



def _reconcile_drain_stuck(row: dict, phase: dict, now: datetime) -> bool:
    """Close an interrupted pre-cutoff collection claim during ANALYZE/DRAIN."""
    if (
        phase.get("phase") != "ANALYZE"
        or phase.get("analysis_stage") != "DRAIN"
        or row.get("schema_version") != "alina.resumable_campaign.v2"
        or row.get("creation_phase") != "COLLECT"
        or int(row.get("phase_epoch") or 0) != int(phase.get("source_collection_epoch") or 0)
        or row.get("status") != "STUCK"
        or row.get("stuck_reason") != "LEASE_EXPIRED_REQUIRES_RECONCILIATION"
        or row.get("lease") is not None
    ):
        return False
    cutoff_raw = phase.get("collection_cutoff_at_utc")
    if not cutoff_raw:
        return False
    try:
        cutoff = parse(cutoff_raw)
    except (TypeError, ValueError):
        return False
    previous_lease = None
    for event in reversed(row.get("history") or []):
        if isinstance(event, dict) and event.get("event") == "WATCHDOG_LEASE_EXPIRED":
            candidate = event.get("previous_lease")
            if isinstance(candidate, dict):
                previous_lease = candidate
                break
    acquired = None
    if previous_lease:
        acquired_raw = previous_lease.get("acquired_at") or previous_lease.get("acquired_at_utc")
        if acquired_raw:
            try:
                acquired = parse(acquired_raw)
            except (TypeError, ValueError):
                acquired = None
    completed = row.get("completed_units") if isinstance(row.get("completed_units"), dict) else {}
    if acquired is None:
        terminal_status = "FAILED"
        reason = "DRAIN_MISSING_PRE_CUTOFF_CLAIM_EVIDENCE"
    elif acquired > cutoff:
        terminal_status = "FAILED"
        reason = "DRAIN_CLAIM_STARTED_AFTER_CUTOFF"
    elif completed:
        terminal_status = "PARTIAL"
        reason = "DRAIN_CUTOFF_INTERRUPTED_AFTER_DURABLE_PROGRESS"
    else:
        terminal_status = "UNAVAILABLE"
        reason = "DRAIN_CUTOFF_INTERRUPTED_WITHOUT_DURABLE_PROGRESS"
    campaign_id = str(row.get("campaign_id") or "")
    row["status"] = terminal_status
    row["status_reason"] = reason
    row["stuck_reason"] = None
    row["lease"] = None
    row["updated_at"] = now.isoformat().replace("+00:00", "Z")
    row.setdefault("history", []).append({
        "at_utc": row["updated_at"],
        "event": "WATCHDOG_DRAIN_CUTOFF_TERMINALIZED",
        "previous_status": "STUCK",
        "terminal_status": terminal_status,
        "reason": reason,
        "collection_cutoff_at_utc": cutoff_raw,
        "source_collection_epoch": phase.get("source_collection_epoch"),
    })
    row["terminal_evidence_digest"] = hashlib.sha256(json.dumps({
        "campaign_id": campaign_id,
        "terminal_status": terminal_status,
        "reason": reason,
        "completed_units": completed,
        "collection_cutoff_at_utc": cutoff_raw,
        "source_collection_epoch": phase.get("source_collection_epoch"),
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return True

def _reconcile_epoch_superseded(row: dict, phase: dict, now: datetime) -> bool:
    """Close a campaign stranded by an epoch the controller has already left.

    WHY THIS EXISTS (measured 2026-11-21). `_reconcile_finished_owner` revokes the lease
    of a dead GitHub owner run and marks the campaign STUCK, expecting the canonical
    controller to reconcile it. When the controller moves on to a later epoch instead,
    nothing can ever close it: `_reconcile_drain_stuck` only accepts
    LEASE_EXPIRED_REQUIRES_RECONCILIATION during ANALYZE/DRAIN with a cutoff and a
    matching epoch, and `_terminalize_superseded_stuck` only acts on the CURRENT epoch
    with a market replacement. Thirteen campaigns had been frozen since 2026-10-07 and
    309 more were pending from superseded epochs, holding the watchdog at ATTENTION.

    A past collection window cannot be reopened, so these campaigns are unrepairable.
    They are therefore ISOLATED with a named reason rather than left pending:

    * only when no lease is live -- a claimed campaign is somebody's work in progress ;
    * only when `phase_epoch` is STRICTLY older than the controller epoch, so the
      current epoch is never touched ;
    * PARTIAL when `completed_units` holds durable progress, UNAVAILABLE otherwise: work
      already done is never downgraded to nothing ;
    * history, completed units and the manifest are preserved -- nothing is destroyed.
    """
    if row.get("schema_version") != "alina.resumable_campaign.v2":
        return False
    if row.get("lease") is not None:
        return False
    if str(row.get("status") or "") not in {
        "PENDING",
        "RUNNING",
        "CONTINUATION_REQUIRED",
        "STUCK",
    }:
        return False
    try:
        epoch_row = int(row.get("phase_epoch"))
        epoch_phase = int(phase.get("epoch"))
    except (TypeError, ValueError):
        return False
    if epoch_row >= epoch_phase:
        return False

    completed = row.get("completed_units") if isinstance(row.get("completed_units"), dict) else {}
    terminal_status = "PARTIAL" if completed else "UNAVAILABLE"
    reason = (
        "EPOCH_SUPERSEDED_WITH_DURABLE_PROGRESS" if completed
        else "EPOCH_SUPERSEDED_COLLECTION_WINDOW_CLOSED"
    )
    campaign_id = str(row.get("campaign_id") or "")
    previous_status = str(row.get("status") or "")
    previous_reason = row.get("stuck_reason")
    row["status"] = terminal_status
    row["status_reason"] = reason
    row["stuck_reason"] = None
    row["updated_at"] = now.isoformat().replace("+00:00", "Z")
    row.setdefault("history", []).append({
        "at_utc": row["updated_at"],
        "event": "WATCHDOG_EPOCH_SUPERSEDED_TERMINALIZED",
        "previous_status": previous_status,
        "previous_stuck_reason": previous_reason,
        "terminal_status": terminal_status,
        "reason": reason,
        "campaign_phase_epoch": epoch_row,
        "controller_epoch": epoch_phase,
    })
    row["terminal_evidence_digest"] = hashlib.sha256(json.dumps({
        "campaign_id": campaign_id,
        "terminal_status": terminal_status,
        "reason": reason,
        "completed_units": completed,
        "campaign_phase_epoch": epoch_row,
        "controller_epoch": epoch_phase,
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return True


#: Combien de fois une campagne de l'epoque courante peut etre reprise apres la mort de
#: son run proprietaire. BORNE VOLONTAIREMENT BASSE : si trois runs successifs meurent
#: dessus, le probleme n'est pas la malchance, et une quatrieme tentative ne ferait que
#: masquer la cause en consommant du quota GitHub.
MAX_REPRISES_APRES_RUN_MORT = 3


def _reconcile_retry_current_epoch(row: dict, phase: dict, now: datetime) -> bool:
    """Return a current-epoch campaign to PENDING after its owner run died.

    WHY (measured 2026-11-21). `_reconcile_finished_owner` revokes the lease of a dead
    GitHub run and marks the campaign STUCK, expecting the controller to << reconcile or
    RETRY from durable state >>. Nothing retried: eight campaigns of the CURRENT epoch
    had been frozen since 2026-11-01. Unlike a superseded epoch, the collection window
    is still open here, so isolating them would throw away collectable data.

    The retry is BOUNDED and recorded in the manifest. On exhaustion the campaign becomes
    terminal with a NAMED reason -- never an endless loop, never a silent drop. Durable
    progress (`completed_units`) is always preserved, so a retry resumes instead of
    restarting.
    """
    if row.get("schema_version") != "alina.resumable_campaign.v2":
        return False
    if row.get("lease") is not None:
        return False
    status = str(row.get("status") or "")
    stuck_reason = str(row.get("stuck_reason") or "")
    status_reason = str(row.get("status_reason") or "")
    is_stuck_dead_owner = (
        status == "STUCK" and stuck_reason == "OWNER_RUN_COMPLETED_WITH_ACTIVE_LEASE"
    )
    is_pending_watchdog_retry = (
        status == "PENDING" and status_reason == "RETRY_AFTER_OWNER_RUN_DEATH"
    )
    if not (is_stuck_dead_owner or is_pending_watchdog_retry):
        return False
    try:
        if int(row.get("phase_epoch")) != int(phase.get("epoch")):
            return False
    except (TypeError, ValueError):
        return False

    expires_raw = row.get("expires_at")
    is_expired = False
    if isinstance(expires_raw, str) and expires_raw.strip():
        try:
            is_expired = parse(expires_raw) <= now
        except ValueError:
            is_expired = False

    if is_pending_watchdog_retry and not is_expired:
        return False

    try:
        deja = int(row.get("watchdog_retries") or 0)
    except (TypeError, ValueError):
        deja = 0
    completed = row.get("completed_units") if isinstance(row.get("completed_units"), dict) else {}
    campaign_id = str(row.get("campaign_id") or "")
    timestamp = now.isoformat().replace("+00:00", "Z")

    if is_expired:
        terminal_status = "PARTIAL" if completed else "FAILED"
        reason = "EXPIRED_BEFORE_WATCHDOG_RETRY"
        row["status"] = terminal_status
        row["status_reason"] = reason
        row["stuck_reason"] = None
        row["updated_at"] = timestamp
        row.setdefault("history", []).append({
            "at_utc": timestamp,
            "event": "WATCHDOG_EXPIRED_UNEXECUTABLE",
            "previous_status": status,
            "terminal_status": terminal_status,
            "reason": reason,
            "expires_at": expires_raw,
            "preserved_completed_units": sorted(completed) if completed else [],
        })
        row["terminal_evidence_digest"] = hashlib.sha256(json.dumps({
            "campaign_id": campaign_id,
            "terminal_status": terminal_status,
            "reason": reason,
            "expires_at": expires_raw,
            "completed_units": completed,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        return True

    if deja >= MAX_REPRISES_APRES_RUN_MORT:
        terminal_status = "PARTIAL" if completed else "FAILED"
        reason = "RETRIES_EXHAUSTED_AFTER_OWNER_RUN_FAILURES"
        row["status"] = terminal_status
        row["status_reason"] = reason
        row["stuck_reason"] = None
        row["updated_at"] = timestamp
        row.setdefault("history", []).append({
            "at_utc": timestamp,
            "event": "WATCHDOG_RETRIES_EXHAUSTED",
            "previous_status": "STUCK",
            "terminal_status": terminal_status,
            "reason": reason,
            "retries": deja,
            "max_retries": MAX_REPRISES_APRES_RUN_MORT,
        })
        row["terminal_evidence_digest"] = hashlib.sha256(json.dumps({
            "campaign_id": campaign_id,
            "terminal_status": terminal_status,
            "reason": reason,
            "retries": deja,
            "completed_units": completed,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        return True

    row["status"] = "PENDING"
    row["status_reason"] = "RETRY_AFTER_OWNER_RUN_DEATH"
    row["stuck_reason"] = None
    row["watchdog_retries"] = deja + 1
    row["updated_at"] = timestamp
    row.setdefault("history", []).append({
        "at_utc": timestamp,
        "event": "WATCHDOG_RETRY_CURRENT_EPOCH",
        "previous_status": "STUCK",
        "previous_stuck_reason": "OWNER_RUN_COMPLETED_WITH_ACTIVE_LEASE",
        "retry": deja + 1,
        "max_retries": MAX_REPRISES_APRES_RUN_MORT,
        "controller_epoch": phase.get("epoch"),
        "preserved_completed_units": sorted(completed) if completed else [],
    })
    return True


def _market_replacement_key(row: dict) -> tuple | None:
    if row.get("kind") != "market_collection":
        return None
    cursor = row.get("cursor") if isinstance(row.get("cursor"), dict) else {}
    phase_epoch = row.get("phase_epoch")
    shard_index = cursor.get("market_shard_index")
    universe_digest = cursor.get("universe_digest")
    plan_sha256 = cursor.get("plan_sha256")
    if (
        not isinstance(phase_epoch, int)
        or shard_index is None
        or not universe_digest
        or not plan_sha256
    ):
        return None
    return (phase_epoch, int(shard_index), str(universe_digest), str(plan_sha256))


def _progressed_market_replacement(row: dict) -> bool:
    status = str(row.get("status") or "")
    if status not in {"RUNNING", "CONTINUATION_REQUIRED", "COMPLETE"}:
        return False
    return bool(
        int(row.get("attempts") or 0) > 0
        or row.get("completed_units")
        or row.get("lease")
    )


def _terminalize_superseded_stuck(
    row: dict, replacement: dict, now: datetime
) -> bool:
    """Preserve a failed campaign as terminal once a newer equivalent shard progresses."""
    if str(row.get("status") or "") != "STUCK":
        return False
    if not _progressed_market_replacement(replacement):
        return False
    key = _market_replacement_key(row)
    if key is None or key != _market_replacement_key(replacement):
        return False
    campaign_id = str(row.get("campaign_id") or "")
    replacement_id = str(replacement.get("campaign_id") or "")
    if not campaign_id or not replacement_id or campaign_id == replacement_id:
        return False
    try:
        old_created = parse(row.get("created_at") or row.get("created_at_utc") or row.get("updated_at"))
        new_created = parse(
            replacement.get("created_at")
            or replacement.get("created_at_utc")
            or replacement.get("updated_at")
        )
    except (TypeError, ValueError):
        return False
    if new_created <= old_created:
        return False

    previous_reason = row.get("status_reason") or row.get("stuck_reason") or "STUCK"
    timestamp = now.isoformat().replace("+00:00", "Z")
    row["status"] = "FAILED"
    row["status_reason"] = "SUPERSEDED_BY_NEWER_MARKET_CAMPAIGN"
    row["stuck_reason"] = None
    row["lease"] = None
    row["updated_at"] = timestamp
    row.setdefault("history", []).append({
        "at_utc": timestamp,
        "event": "WATCHDOG_STUCK_SUPERSEDED",
        "previous_status": "STUCK",
        "previous_reason": previous_reason,
        "replacement_campaign_id": replacement_id,
        "reason": row["status_reason"],
    })
    row["terminal_evidence_digest"] = hashlib.sha256(
        json.dumps(
            {
                "campaign_id": campaign_id,
                "terminal_status": "FAILED",
                "reason": row["status_reason"],
                "previous_reason": previous_reason,
                "replacement_campaign_id": replacement_id,
                "completed_units": row.get("completed_units") or {},
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return True


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--campaign-root", default="catalog/campaigns")
    p.add_argument("--phase-state", default="control/alina-phase.json")
    p.add_argument("--output", default="catalog/CAMPAIGN_WATCHDOG_RECEIPT.json")
    p.add_argument(
        "--handoff-output",
        default="catalog/COLLECTION_HANDOFF_RECEIPT.json",
    )
    p.add_argument("--dispatch", action="store_true")
    a = p.parse_args()
    now = datetime.now(timezone.utc)
    active = {"PENDING", "RUNNING", "CONTINUATION_REQUIRED", "STUCK"}
    counts = {}
    kind_counts = {}
    backlog_by_kind = {}
    campaign_health = []
    pending_ages_seconds = []
    stalled_pending = []
    next_due_candidates = []
    lease_summary = []
    stuck = []
    expired_leases = []
    unsafe = []
    manifests = sorted(Path(a.campaign_root).glob("*.json"))
    market_replacements = {}
    market_handoff_candidates = []
    for candidate_path in manifests:
        try:
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(candidate, dict) and candidate.get("kind") == "market_collection":
            market_handoff_candidates.append(candidate)
        if not isinstance(candidate, dict) or not _progressed_market_replacement(candidate):
            continue
        key = _market_replacement_key(candidate)
        if key is None:
            continue
        current = market_replacements.get(key)
        if current is None:
            market_replacements[key] = candidate
            continue
        try:
            candidate_created = parse(
                candidate.get("created_at")
                or candidate.get("created_at_utc")
                or candidate.get("updated_at")
            )
            current_created = parse(
                current.get("created_at")
                or current.get("created_at_utc")
                or current.get("updated_at")
            )
        except (TypeError, ValueError):
            continue
        if candidate_created > current_created:
            market_replacements[key] = candidate
    dispatched = []
    dispatch_failures = []
    hot_handoff_dispatches = []
    hot_handoff_failures = []
    lease_repairs = []
    drain_reconciled = []
    epoch_superseded = []
    reprises = []
    phase = {}
    phase_error = None
    try:
        phase = json.loads(Path(a.phase_state).read_text(encoding="utf-8"))
        if (
            not isinstance(phase, dict)
            or phase.get("phase") not in {"IDLE", "COLLECT", "ANALYZE"}
            or not isinstance(phase.get("epoch"), int)
        ):
            raise ValueError("invalid phase state")
    except (OSError, ValueError):
        phase = {}
        phase_error = "invalid_phase_state"
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    for path in manifests:
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            unsafe.append(path.name)
            counts["INVALID_MANIFEST"] = counts.get("INVALID_MANIFEST", 0) + 1
            dispatch_failures.append({
                "campaign_id": path.stem,
                "reason": "invalid_manifest",
                "detail": str(exc)[-300:],
            })
            continue
        if not isinstance(row, dict):
            unsafe.append(path.name)
            counts["INVALID_MANIFEST"] = counts.get("INVALID_MANIFEST", 0) + 1
            dispatch_failures.append({
                "campaign_id": path.stem,
                "reason": "manifest_not_object",
            })
            continue
        status = str(row.get("status") or "")
        kind = str(row.get("kind") or "UNKNOWN")
        if row.get("schema_version") == "alina.resumable_campaign.v1" and status in active:
            campaign_id = str(row.get("campaign_id") or path.stem)
            previous_lease = row.get("lease")
            history = row.setdefault("history", [])
            history.append({
                "at_utc": now.isoformat().replace("+00:00", "Z"),
                "event": "WATCHDOG_LEGACY_V1_TERMINALIZED",
                "previous_status": status,
                "previous_lease": previous_lease,
                "reason": "LEGACY_SCHEMA_HAS_NO_PHASE_EPOCH_AND_CANNOT_RESUME",
            })
            row["lease"] = None
            row["status"] = "FAILED"
            row["status_reason"] = "LEGACY_V1_EXPIRED_EPOCH"
            row["updated_at"] = now.isoformat().replace("+00:00", "Z")
            row["terminal_evidence_digest"] = hashlib.sha256(
                json.dumps(
                    {
                        "campaign_id": campaign_id,
                        "previous_status": status,
                        "reason": row["status_reason"],
                        "completed_units": row.get("completed_units") or {},
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            lease_repairs.append(campaign_id)
            _write_atomic(path, row)
            status = "FAILED"
        if _reconcile_drain_stuck(row, phase, now):
            status = str(row.get("status") or "")
            campaign_id = str(row.get("campaign_id") or path.stem)
            drain_reconciled.append(campaign_id)
            lease_repairs.append(campaign_id)
            _write_atomic(path, row)
        if _reconcile_finished_owner(row, now):
            status = str(row.get("status") or "")
            campaign_id = str(row.get("campaign_id") or path.stem)
            lease_repairs.append(campaign_id)
            _write_atomic(path, row)
        if _reconcile_epoch_superseded(row, phase, now):
            status = str(row.get("status") or "")
            campaign_id = str(row.get("campaign_id") or path.stem)
            epoch_superseded.append(campaign_id)
            _write_atomic(path, row)
        if _reconcile_retry_current_epoch(row, phase, now):
            status = str(row.get("status") or "")
            campaign_id = str(row.get("campaign_id") or path.stem)
            reprises.append(campaign_id)
            _write_atomic(path, row)
        replacement = market_replacements.get(_market_replacement_key(row))
        if (
            phase.get("phase") == "COLLECT"
            and row.get("phase_epoch") == phase.get("epoch")
            and replacement is not None
            and _terminalize_superseded_stuck(row, replacement, now)
        ):
            status = str(row.get("status") or "")
            campaign_id = str(row.get("campaign_id") or path.stem)
            lease_repairs.append(campaign_id)
            _write_atomic(path, row)
        counts[status] = counts.get(status, 0) + 1
        kind_counts[kind] = kind_counts.get(kind, 0) + 1
        if status in active:
            backlog_by_kind[kind] = backlog_by_kind.get(kind, 0) + 1
        created_raw = row.get("created_at_utc") or row.get("created_at") or row.get("updated_at")
        created_age = None
        if created_raw:
            try:
                created_age = max(0.0, (now - parse(created_raw)).total_seconds())
                if status == "PENDING":
                    pending_ages_seconds.append(created_age)
            except (TypeError, ValueError):
                created_age = None
        cursor = row.get("cursor") if isinstance(row.get("cursor"), dict) else {}
        due_raw = row.get("next_due_at_utc") or row.get("next_due_at") or cursor.get("next_due_at_utc")
        if due_raw:
            try:
                next_due_candidates.append({"campaign_id": str(row.get("campaign_id") or path.stem), "at_utc": parse(due_raw).isoformat().replace("+00:00", "Z")})
            except (TypeError, ValueError):
                pass
        lease = row.get("lease") if isinstance(row.get("lease"), dict) else None
        if lease:
            lease_summary.append({
                "campaign_id": str(row.get("campaign_id") or path.stem),
                "owner": lease.get("owner") or lease.get("owner_id"),
                "acquired_at_utc": lease.get("acquired_at_utc"),
                "expires_at_utc": lease.get("expires_at") or lease.get("expires_at_utc"),
            })
        if (
            status == "PENDING"
            and created_age is not None
            and created_age > PENDING_CONTROLLER_SLO_SECONDS
            and int(row.get("attempts") or cursor.get("attempts") or 0) == 0
        ):
            stalled_pending.append(str(row.get("campaign_id") or path.stem))
        campaign_health.append({
            "campaign_id": str(row.get("campaign_id") or path.stem),
            "kind": kind,
            "status": status,
            "phase": row.get("creation_phase"),
            "phase_epoch": row.get("phase_epoch"),
            "execution_backend": row.get("execution_backend") or "github-hosted",
            "created_age_seconds": created_age,
            "next_due_at_utc": due_raw,
            "lease": lease,
            "chunk_index": row.get("chunk_index") or cursor.get("chunk_index"),
            "attempts": row.get("attempts") or cursor.get("attempts"),
            "no_progress_count": row.get("no_progress_count"),
            "consecutive_failure_count": row.get("consecutive_failure_count"),
            "last_checkpoint": row.get("checkpoint") or row.get("last_checkpoint"),
            "reason": row.get("stuck_reason") or row.get("blocking_reason") or row.get("reason"),
        })
        if status in active and (
            row.get("paper_only") is not True
            or row.get("read_only") is not True
            or row.get("real_execution") is not False
        ):
            unsafe.append(path.name)
        if status == "STUCK":
            stuck.append(str(row.get("campaign_id") or path.stem))
        if (
            a.dispatch
            and phase.get("phase") == "COLLECT"
            and row.get("creation_phase") == "COLLECT"
            and row.get("phase_epoch") == phase.get("epoch")
            and kind == "market_collection"
            and status == "RUNNING"
            and repository
        ):
            successor, handoff_reason = _select_market_handoff_successor(
                row,
                market_handoff_candidates,
                now,
            )
            if successor is not None:
                ok, detail = _dispatch_market_handoff(
                    row,
                    successor,
                    repository,
                    now,
                )
                predecessor_id = str(row.get("campaign_id") or path.stem)
                successor_id = str(successor.get("campaign_id") or "")
                if ok:
                    dispatched.append(successor_id)
                    hot_handoff_dispatches.append({
                        "predecessor_campaign_id": predecessor_id,
                        "successor_campaign_id": successor_id,
                        "predecessor_run_id": (
                            (row.get("cursor") or {}).get(
                                "hot_handoff_predecessor_run_id"
                            )
                        ),
                        "generation": (
                            (row.get("cursor") or {}).get("hot_handoff_generation")
                        ),
                        "dispatched_at_utc": (
                            (row.get("cursor") or {}).get(
                                "hot_handoff_dispatch_at_utc"
                            )
                        ),
                    })
                    _write_atomic(path, row)
                elif detail not in {"handoff_dispatch_recent"}:
                    hot_handoff_failures.append({
                        "predecessor_campaign_id": predecessor_id,
                        "successor_campaign_id": successor_id,
                        "reason": detail,
                    })
            elif handoff_reason not in {
                "handoff_not_due",
                "handoff_already_dispatched",
                "handoff_successor_unavailable",
                "predecessor_not_running",
            }:
                hot_handoff_failures.append({
                    "predecessor_campaign_id": str(
                        row.get("campaign_id") or path.stem
                    ),
                    "successor_campaign_id": None,
                    "reason": handoff_reason,
                })

        if (
            a.dispatch
            and phase.get("phase") == "COLLECT"
            and row.get("creation_phase") == "COLLECT"
            and row.get("phase_epoch") == phase.get("epoch")
            and status == "CONTINUATION_REQUIRED"
            and repository
        ):
            ok, detail = _dispatch_successor(row, repository, now)
            if ok:
                dispatched.append(str(row.get("campaign_id") or path.stem))
                _write_atomic(path, row)
            else:
                dispatch_failures.append({
                    "campaign_id": str(row.get("campaign_id") or path.stem),
                    "reason": detail,
                })
        lease = row.get("lease")
        if isinstance(lease, dict) and lease.get("expires_at"):
            try:
                lease_expired = parse(lease["expires_at"]) <= now
            except (TypeError, ValueError):
                lease_expired = True
            if lease_expired and status in active:
                campaign_id = str(row.get("campaign_id") or path.stem)
                expired_leases.append(campaign_id)
                # Expired ownership must not remain resumable or appear alive to
                # the operator surface. Preserve the evidence, revoke the lease,
                # and force the next worker to reconcile from the last checkpoint.
                history = row.setdefault("history", [])
                history.append({
                    "at_utc": now.isoformat().replace("+00:00", "Z"),
                    "event": "WATCHDOG_LEASE_EXPIRED",
                    "previous_status": status,
                    "previous_lease": dict(lease),
                })
                row["lease"] = None
                row["status"] = "STUCK"
                counts[status] = max(0, counts.get(status, 0) - 1)
                counts["STUCK"] = counts.get("STUCK", 0) + 1
                row["stuck_reason"] = "LEASE_EXPIRED_REQUIRES_RECONCILIATION"
                row["updated_at"] = now.isoformat().replace("+00:00", "Z")
                lease_repairs.append(campaign_id)
                _write_atomic(path, row)
    final_rows = []
    for manifest_path in manifests:
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(loaded, dict):
            final_rows.append(loaded)
    handoff_receipt = _update_collection_handoff_receipt(
        Path(a.handoff_output),
        final_rows,
        phase,
        now,
    )

    receipt = {
        "schema": "alina.campaign_watchdog_receipt.v1",
        "generated_at_utc": now.isoformat().replace("+00:00", "Z"),
        "campaign_count": len(manifests),
        "status_counts": dict(sorted(counts.items())),
        "kind_counts": dict(sorted(kind_counts.items())),
        "backlog_by_kind": dict(sorted(backlog_by_kind.items())),
        "oldest_pending_age_seconds": max(pending_ages_seconds) if pending_ages_seconds else None,
        "pending_controller_slo_seconds": PENDING_CONTROLLER_SLO_SECONDS,
        "stalled_pending_campaigns": sorted(stalled_pending),
        "next_due_campaigns": sorted(next_due_candidates, key=lambda item: item["at_utc"]),
        "active_leases": sorted(lease_summary, key=lambda item: item["campaign_id"]),
        "campaign_health": sorted(campaign_health, key=lambda item: item["campaign_id"]),
        "stuck_campaigns": sorted(stuck),
        "expired_leases": sorted(expired_leases),
        "lease_repairs": sorted(set(lease_repairs)),
        "drain_reconciled_campaigns": sorted(set(drain_reconciled)),
        "epoch_superseded_campaigns": sorted(set(epoch_superseded)),
        "retried_campaigns": sorted(set(reprises)),
        "unsafe_campaigns": sorted(unsafe),
        "successors_dispatched": sorted(set(dispatched)),
        "successor_dispatch_failures": sorted(
            dispatch_failures, key=lambda item: item["campaign_id"]
        ),
        "hot_handoff_dispatches": sorted(
            hot_handoff_dispatches,
            key=lambda item: (
                item["predecessor_campaign_id"],
                item["successor_campaign_id"],
            ),
        ),
        "hot_handoff_failures": sorted(
            hot_handoff_failures,
            key=lambda item: (
                item["predecessor_campaign_id"],
                str(item.get("successor_campaign_id") or ""),
            ),
        ),
        "collection_handoff_status": handoff_receipt.get("status"),
        "collection_handoff_receipt_digest": handoff_receipt.get("receipt_digest"),
        "collection_handoff_current_epoch_proof_count": handoff_receipt.get(
            "current_epoch_proof_count"
        ),
        "phase_checked": phase,
        "phase_error": phase_error,
        "paper_only": True,
        "read_only": True,
        "real_execution": False,
        "watchdog_status": (
            "BLOCKED"
            if unsafe or phase_error
            else (
                "ATTENTION"
                if (
                    stuck
                    or expired_leases
                    or dispatch_failures
                    or hot_handoff_failures
                    or stalled_pending
                )
                else "HEALTHY"
            )
        ),
    }
    target = Path(a.output)
    _write_atomic(target, receipt)


if __name__ == "__main__":
    main()
