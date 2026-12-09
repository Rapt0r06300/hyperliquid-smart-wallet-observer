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
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hl_observer.alerts.durability import SingleWriterFileLock

if TYPE_CHECKING:
    from hl_observer.paper_trading.fusion_paper_engine_adapter import FusionPaperEngineSummary

LIVE_FORWARD_LEDGER_RELPATH = ("runtime", "paper_forward", "DIRECT_LIVE_PAPER_LEDGER.jsonl")
LIVE_FORWARD_LOCK_NAME = ".DIRECT_LIVE_PAPER_LEDGER.lock"
LIVE_FORWARD_RECEIPT_SCHEMA = "hypersmart.copy_vault_live_forward_receipt.v2"
LIVE_FORWARD_LEDGER_ENTRY_SCHEMA = "hypersmart.copy_vault_live_forward_ledger_entry.v1"
LIVE_FORWARD_SOURCE = "COLLECTOR_FORWARD_PAPER"
LIVE_FORWARD_OBSERVATION_MODE = "DIRECT_LIVE_PAPER"
_LIVE_FORWARD_CHAIN_GENESIS = "0" * 64
_HEX_CHARS = frozenset("0123456789abcdef")

_REQUIRED_DIGEST_FIELDS = (
    "parameters_sha256",
    "selection_digest",
    "source_asset_inventory_sha256",
    "source_catalog_sha256",
    "engine_source_sha256",
    "campaign_config_sha256",
)


def _canonical_sha256(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _is_sha256_hex(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in _HEX_CHARS for ch in value)


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _now_ms(override: int | None = None) -> int:
    if override is not None:
        if not _is_strict_int(override) or override <= 0:
            raise ValueError("LIVE_FORWARD_NOW_MS_INVALID")
        return override
    return int(datetime.now(UTC).timestamp() * 1000)


def _ledger_paths(root: Path) -> tuple[Path, Path, Path]:
    base = Path(root)
    ledger_dir = base / LIVE_FORWARD_LEDGER_RELPATH[0] / LIVE_FORWARD_LEDGER_RELPATH[1]
    ledger_path = ledger_dir / LIVE_FORWARD_LEDGER_RELPATH[2]
    lock_path = ledger_dir / LIVE_FORWARD_LOCK_NAME
    return ledger_dir, ledger_path, lock_path


def _has_symlink_component(root: Path, paths: Sequence[Path]) -> bool:
    runtime_dir = root / LIVE_FORWARD_LEDGER_RELPATH[0]
    forward_dir = runtime_dir / LIVE_FORWARD_LEDGER_RELPATH[1]
    for candidate in (runtime_dir, forward_dir, *paths):
        if candidate.is_symlink():
            return True
    return False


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
    if len(set(obs_list)) != len(obs_list):
        raise ValueError("LIVE_FORWARD_OBSERVATIONS_DUPLICATED")
    first_obs = min(obs_list)
    last_obs = max(obs_list)
    if first_obs <= frozen_at_ms:
        raise ValueError("LIVE_FORWARD_OBSERVATION_NOT_POST_FREEZE")
    if last_obs > current_ms:
        raise ValueError("LIVE_FORWARD_OBSERVATION_FUTURE_DATED")

    paper_evidence_sha, decision_count, accepted_count = _paper_summary_evidence_digest(
        paper_summary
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
        "expires_at_ms": current_ms + ttl_ms,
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

    with SingleWriterFileLock(lock_path):
        existing = _load_verified_ledger_entries_unlocked(ledger_path)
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
    expired receipt, pre-freeze or future-dated observation, or binding mismatch.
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
        expires_at = receipt.get("expires_at_ms")
        if not all(
            _is_strict_int(v) and v > 0
            for v in (frozen_at, first_obs, last_obs, obs_count, expires_at)
        ):
            return False
        if not (first_obs > frozen_at and last_obs >= first_obs):
            return False
        if obs_count > last_obs - first_obs + 1 or ((obs_count == 1) != (first_obs == last_obs)):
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
            entries = _load_verified_ledger_entries_unlocked(ledger_path)

        expected_receipt = dict(receipt)
        return any(
            isinstance(entry.get("receipt"), Mapping)
            and dict(entry["receipt"]) == expected_receipt
            for entry in entries
        )
    except Exception:
        return False



ACTIVE_CANDIDATE_BINDING_RELPATH = ("runtime", "paper_forward", "ACTIVE_CANDIDATE_BINDING.json")
ACTIVE_CANDIDATE_BINDING_SCHEMA = "hypersmart.copy_vault_live_forward_binding.v1"


def write_active_forward_candidate_binding(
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
    ttl_ms: int = 86_400_000,
) -> Path:
    """Atomically write the active frozen candidate binding for the live PAPER loop."""
    import tempfile

    base = Path(root)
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
    for field_name, val in digests.items():
        if not _is_sha256_hex(val):
            raise ValueError(f"LIVE_FORWARD_DIGEST_INVALID:{field_name}")

    binding_path = base.joinpath(*ACTIVE_CANDIDATE_BINDING_RELPATH)
    if _has_symlink_component(base, (binding_path,)):
        raise OSError("LIVE_FORWARD_BINDING_SYMLINKED")
    binding_path.parent.mkdir(parents=True, exist_ok=True)
    if _has_symlink_component(base, (binding_path,)):
        raise OSError("LIVE_FORWARD_BINDING_SYMLINKED")

    payload: dict[str, Any] = {
        "schema_version": ACTIVE_CANDIDATE_BINDING_SCHEMA,
        "paper_read_only": True,
        "real_execution": False,
        "candidate_id": candidate_id.strip(),
        "frozen_at_ms": frozen_at_ms,
        "ttl_ms": ttl_ms,
        **digests,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    fd, tmp_name = tempfile.mkstemp(prefix=".ACTIVE_CANDIDATE_BINDING.", suffix=".tmp", dir=binding_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(encoded + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, binding_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                from hl_observer.ops.echec_silencieux import noter as _noter_echec
                _noter_echec("hl_observer/backtesting/copy_vault_live_forward_receipt.py:binding_tmp_unlink")
    return binding_path


def load_active_forward_candidate_binding(root: str | Path) -> dict[str, Any] | None:
    """Read and validate ACTIVE_CANDIDATE_BINDING.json fail-closed."""
    try:
        base = Path(root)
        binding_path = base.joinpath(*ACTIVE_CANDIDATE_BINDING_RELPATH)
        if _has_symlink_component(base, (binding_path,)) or not binding_path.exists():
            return None
        parsed = json.loads(binding_path.read_text(encoding="utf-8"))
        if not isinstance(parsed, Mapping):
            return None
        if (
            parsed.get("schema_version") != ACTIVE_CANDIDATE_BINDING_SCHEMA
            or parsed.get("paper_read_only") is not True
            or parsed.get("real_execution") is not False
            or not isinstance(parsed.get("candidate_id"), str)
            or not parsed["candidate_id"].strip()
            or not _is_strict_int(parsed.get("frozen_at_ms"))
            or int(parsed["frozen_at_ms"]) <= 0
            or not _is_strict_int(parsed.get("ttl_ms"))
            or int(parsed["ttl_ms"]) <= 0
        ):
            return None
        if any(not _is_sha256_hex(parsed.get(f)) for f in _REQUIRED_DIGEST_FIELDS):
            return None
        return dict(parsed)
    except Exception:
        return None


def _runtime_candidate_matches(paper_summary: FusionPaperEngineSummary, binding: Mapping[str, Any]) -> bool:
    """A binding is a requested candidate, not proof of what the engine used."""
    candidate_id = binding.get("candidate_id")
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        return False
    expected = {key: binding.get(key) for key in _REQUIRED_DIGEST_FIELDS}
    if not all(_is_sha256_hex(value) for value in expected.values()):
        return False
    decisions = getattr(paper_summary, "decisions", ())
    if not decisions:
        return False
    for decision in decisions:
        context = getattr(decision, "decision_context", None)
        proof = context.get("copy_vault_frozen_candidate") if isinstance(context, Mapping) else None
        if not isinstance(proof, Mapping) or proof.get("candidate_id") != candidate_id:
            return False
        if any(proof.get(key) != value for key, value in expected.items()):
            return False
    return True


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
        observation_timestamps_ms=(int(observed_at_ms),),
        ttl_ms=int(active.get("ttl_ms", 86_400_000)),
        now_ms=now_ms,
    )


__all__ = [
    "ACTIVE_CANDIDATE_BINDING_RELPATH",
    "ACTIVE_CANDIDATE_BINDING_SCHEMA",
    "LIVE_FORWARD_LEDGER_ENTRY_SCHEMA",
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
