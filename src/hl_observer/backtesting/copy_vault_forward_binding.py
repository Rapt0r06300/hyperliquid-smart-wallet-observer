"""Liaison du candidat gelé actif pour la boucle PAPER en direct (écriture atomique, lecture fail-closed).

10/12/2026 : extraite telle quelle de ``copy_vault_live_forward_receipt`` (le fichier dépassait 800 lignes) ;
ces noms restent importables depuis ce module-là (ré-export). PAPER seulement, aucune exécution réelle.
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hl_observer.backtesting.copy_vault_forward_primitives import (
    _REQUIRED_DIGEST_FIELDS,
    _has_symlink_component,
    _is_sha256_hex,
    _is_strict_int,
)

if TYPE_CHECKING:
    from hl_observer.paper_trading.fusion_paper_engine_adapter import FusionPaperEngineSummary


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
                _noter_echec("hl_observer/backtesting/copy_vault_forward_binding.py:binding_tmp_unlink")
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
