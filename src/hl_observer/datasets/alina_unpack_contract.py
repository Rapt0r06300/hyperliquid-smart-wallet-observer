"""Canonical, fail-closed interpretation of AlinaSync UNPACK_REPORT receipts."""
from __future__ import annotations

from typing import Any


def unpack_report_contract(report: object) -> dict[str, Any]:
    """Normalize physical extraction and verified streaming claims.

    ``unpack_scope_complete`` covers the declared extraction scope;
    ``unpack_complete`` covers the complete restore selection. A verified
    stream-only receipt is admissible for consumers that read compressed SAFE
    inputs directly, but it never claims physical JSONL materialization.
    """
    empty: dict[str, Any] = {
        "unpack_status": None,
        "unpack_certified": False,
        "unpack_complete": False,
        "unpack_scope_complete": False,
        "unpack_selection_scope": None,
        "unpack_scope": None,
        "unpack_certified_shards": None,
        "unpack_scope_shards": None,
        "unpack_unpacked_shards": None,
        "unpack_streamable_shards": None,
        "unpack_physical_jsonl_available": False,
        "unpack_streamable_gzip_available": False,
        "unpack_read_mode": None,
    }
    if (
        not isinstance(report, dict)
        or report.get("schema") != "alina.safe_unpack_report.v1"
    ):
        return empty

    status = report.get("status")
    mode = report.get("mode")
    selection_scope = report.get("selection_scope")
    unpack_scope = report.get("unpack_scope")
    certified_shards = report.get("certified_shards")
    scope_shards = report.get("unpack_scope_shards")
    unpacked_shards = report.get("unpacked_shards")
    streamable_shards = report.get("streamable_shards")
    physical = report.get("physical_jsonl_available") is True
    streamable = report.get("streamable_gzip_available") is True
    read_mode = report.get("replay_read_mode")

    valid_counts = (
        type(certified_shards) is int
        and certified_shards > 0
        and type(scope_shards) is int
        and 0 < scope_shards <= certified_shards
        and type(unpacked_shards) is int
        and 0 <= unpacked_shards <= scope_shards
        and type(streamable_shards) is int
        and streamable_shards == scope_shards
    )
    valid_scope = (
        selection_scope in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}
        and unpack_scope in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}
        and valid_counts
        and (
            (
                unpack_scope == "ALL_SAFE_REPLAYABLE"
                and selection_scope == "ALL_SAFE_REPLAYABLE"
                and scope_shards == certified_shards
            )
            or unpack_scope == "COPY_VAULT_ONLY"
        )
    )
    physical_scope_complete = valid_scope and unpacked_shards == scope_shards
    full_jsonl_scope = (
        status == "SAFE_UNPACK_COMPLETE"
        and mode == "FULL_JSONL"
        and physical
        and streamable
        and read_mode == "JSONL"
        and physical_scope_complete
    )
    seal_only_scope = (
        status == "SAFE_SEAL_CERTIFICATION_COMPLETE"
        and mode == "SEAL_ONLY"
        and not physical
        and streamable
        and read_mode == "GZIP_STREAM"
        and valid_scope
        and unpacked_shards < scope_shards
    )
    full_selection_materialized = (
        full_jsonl_scope
        and unpack_scope == selection_scope
        and scope_shards == certified_shards
    )

    return {
        **empty,
        "unpack_status": status,
        "unpack_certified": full_jsonl_scope or seal_only_scope,
        "unpack_complete": full_selection_materialized,
        "unpack_scope_complete": full_jsonl_scope,
        "unpack_selection_scope": selection_scope,
        "unpack_scope": unpack_scope,
        "unpack_certified_shards": certified_shards,
        "unpack_scope_shards": scope_shards,
        "unpack_unpacked_shards": unpacked_shards,
        "unpack_streamable_shards": streamable_shards,
        "unpack_physical_jsonl_available": physical,
        "unpack_streamable_gzip_available": streamable,
        "unpack_read_mode": read_mode,
    }


def sync_report_matches_alinasync_chain(
    sync: object,
    restore: object,
    unpack: object,
    *,
    restore_sha256: str,
    unpack_sha256: str,
    catalog_sha256: str,
) -> bool:
    """Require SYNC_REPORT to bind the exact current restore and unpack receipts."""
    if not all(isinstance(value, dict) for value in (sync, restore, unpack)):
        return False
    assert isinstance(sync, dict) and isinstance(restore, dict) and isinstance(unpack, dict)

    classification = restore.get("classification")
    catalog_verification = restore.get("catalog_verification")
    if not isinstance(classification, dict) or not isinstance(catalog_verification, dict):
        return False
    usable_shards = classification.get("usable_shards")
    failures_ok = (
        classification.get("failures") in (None, [])
        or classification.get("failures_empty") is True
    )
    unpack_contract = unpack_report_contract(unpack)
    if (
        restore.get("repository") != "Rapt0r06300/hyperliquid-smart-wallet-observer"
        or restore.get("status") != "REPLAY_READY_COMPLETE"
        or classification.get("materialization_complete") is not True
        or not failures_ok
        or type(usable_shards) is not int
        or usable_shards <= 0
        or catalog_verification.get("source_index_sha256") != catalog_sha256
        or unpack.get("catalog_index_sha256") != catalog_sha256
        or unpack.get("restore_report_sha256") != restore_sha256
        or unpack_contract["unpack_certified"] is not True
    ):
        return False

    contract_fields = {
        "unpack_status": "unpack_status",
        "unpack_certified": "unpack_certified",
        "unpack_complete": "unpack_complete",
        "unpack_scope_complete": "unpack_scope_complete",
        "unpack_selection_scope": "unpack_selection_scope",
        "unpack_scope": "unpack_scope",
        "unpack_certified_shards": "unpack_certified_shards",
        "unpack_scope_shards": "unpack_scope_shards",
        "unpack_unpacked_shards": "unpack_unpacked_shards",
        "unpack_streamable_shards": "unpack_streamable_shards",
        "unpack_physical_jsonl_available": "unpack_physical_jsonl_available",
        "unpack_streamable_gzip_available": "unpack_streamable_gzip_available",
        "unpack_read_mode": "unpack_read_mode",
    }
    selection_scope = restore.get("selection_scope")
    return (
        sync.get("schema") == "alina.main_sync.v1"
        and sync.get("repository") == "Rapt0r06300/hyperliquid-smart-wallet-observer"
        and sync.get("branch") == "main"
        and sync.get("status") == "REPLAY_READY_COMPLETE"
        and sync.get("restore_report_status") == "REPLAY_READY_COMPLETE"
        and sync.get("restore_report") == "RESTORE_REPORT.json"
        and sync.get("restore_report_sha256") == restore_sha256
        and sync.get("source_inventory_sha256") == restore.get("source_inventory_sha256")
        and sync.get("catalog_index_sha256") == catalog_sha256
        and sync.get("selection_scope") == selection_scope
        and sync.get("safe_replayable_shards") == usable_shards
        and sync.get("unpack_requested") is True
        and sync.get("unpack_report") == "UNPACK_REPORT.json"
        and sync.get("unpack_report_sha256") == unpack_sha256
        and unpack_contract["unpack_selection_scope"] == selection_scope
        and unpack_contract["unpack_certified_shards"] == usable_shards
        and all(
            sync.get(field) == unpack_contract[contract_field]
            for field, contract_field in contract_fields.items()
        )
    )
