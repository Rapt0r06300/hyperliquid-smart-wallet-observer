"""Provenance fields attached to observed books.

Structural hashes identify bytes and their declared dataset; they do not prove
SAFE admission. Catalog-backed fields are exposed only when every admission
flag is present and valid.
"""
from __future__ import annotations

import re
from typing import Any, Literal

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
EvidenceCounter = Literal["unavailable", "complete", "incomplete_or_invalid"]


def source_evidence_fields(
    *,
    source_dataset_id: object,
    source_shard_sha256: object,
    source_raw_sha256: object,
    source_catalog_sha256: object,
    source_quality_status: object,
    source_manifest_verified: object,
    source_replay_compatible: object,
) -> tuple[dict[str, Any], EvidenceCounter]:
    """Return displayable provenance fields and the matching aggregate counter.

    ``STRUCTURALLY_COMPLETE`` means only that dataset identity and byte hashes
    are well formed. It is intentionally weaker than a SAFE, replay-compatible
    admission, which requires the catalog hash and all explicit verification
    flags below.
    """
    provenance = (source_dataset_id, source_shard_sha256, source_raw_sha256)
    if all(value is None for value in provenance):
        return {"source_evidence_status": "UNAVAILABLE"}, "unavailable"

    if not (
        isinstance(source_dataset_id, str)
        and bool(source_dataset_id.strip())
        and isinstance(source_shard_sha256, str)
        and _SHA256_RE.fullmatch(source_shard_sha256) is not None
        and isinstance(source_raw_sha256, str)
        and _SHA256_RE.fullmatch(source_raw_sha256) is not None
    ):
        return {"source_evidence_status": "INCOMPLETE_OR_INVALID"}, "incomplete_or_invalid"

    fields: dict[str, Any] = {
        "source_dataset_id": source_dataset_id.strip(),
        "source_shard_sha256": source_shard_sha256.lower(),
        "source_raw_sha256": source_raw_sha256.lower(),
        "source_evidence_status": "STRUCTURALLY_COMPLETE",
    }
    if (
        isinstance(source_catalog_sha256, str)
        and _SHA256_RE.fullmatch(source_catalog_sha256) is not None
        and source_quality_status == "SAFE"
        and source_manifest_verified is True
        and source_replay_compatible is True
    ):
        fields.update({
            "source_catalog_sha256": source_catalog_sha256.lower(),
            "source_quality_status": "SAFE",
            "source_manifest_verified": True,
            "source_replay_compatible": True,
        })
    return fields, "complete"


__all__ = ["EvidenceCounter", "source_evidence_fields"]
