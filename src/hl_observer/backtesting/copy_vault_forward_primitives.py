"""Briques communes du reçu de suivi en avant PAPER direct (constantes, empreintes, chemins).

10/12/2026 : extraites telles quelles de ``copy_vault_live_forward_receipt`` (le fichier dépassait 800 lignes) ;
tous ces noms restent importables depuis ce module-là (ré-export). Aucun ordre, aucune signature.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

LIVE_FORWARD_LEDGER_RELPATH = ("runtime", "paper_forward", "DIRECT_LIVE_PAPER_LEDGER.jsonl")
LIVE_FORWARD_LOCK_NAME = ".DIRECT_LIVE_PAPER_LEDGER.lock"
LIVE_FORWARD_RECEIPT_SCHEMA = "hypersmart.copy_vault_live_forward_receipt.v3"
_LIVE_FORWARD_LEGACY_RECEIPT_SCHEMA = "hypersmart.copy_vault_live_forward_receipt.v2"
LIVE_FORWARD_LEDGER_ENTRY_SCHEMA = "hypersmart.copy_vault_live_forward_ledger_entry.v1"
LIVE_FORWARD_LEDGER_RECOVERY_SCHEMA = "hypersmart.copy_vault_live_forward_ledger_recovery.v1"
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
    return any(candidate.is_symlink() for candidate in (runtime_dir, forward_dir, *paths))
