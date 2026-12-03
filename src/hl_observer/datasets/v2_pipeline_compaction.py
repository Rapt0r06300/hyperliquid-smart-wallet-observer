"""Deterministic grouping helpers for compatible dataset bundle compaction."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any


def _compaction_groups(
    rows: list[tuple[Path, dict[str, Any]]],
    *,
    target_bytes: int,
) -> list[list[tuple[Path, dict[str, Any]]]]:
    """Group only compatible, ordered shards; zero preserves legacy behavior."""
    if target_bytes <= 0:
        return [[row] for row in rows]
    result: list[list[tuple[Path, dict[str, Any]]]] = []
    for row in sorted(rows, key=lambda item: (_compaction_key(item[1]), _int(item[1].get("start_ts_ms")) or 0)):
        if not result:
            result.append([row])
            continue
        current = result[-1]
        current_bytes = sum(int(item[1].get("bytes") or 0) for item in current)
        previous_end = _int(current[-1][1].get("end_ts_ms"))
        next_start = _int(row[1].get("start_ts_ms"))
        compatible = (
            _compaction_key(current[-1][1]) == _compaction_key(row[1])
            and current_bytes + int(row[1].get("bytes") or 0) <= target_bytes
            and previous_end is not None
            and next_start is not None
            and next_start >= previous_end
        )
        if compatible:
            current.append(row)
        else:
            result.append([row])
    return result


def _compaction_key(manifest: Mapping[str, Any]) -> tuple[Any, ...]:
    synchronization = manifest.get("synchronization")
    connection_ids = ()
    if isinstance(synchronization, Mapping):
        connection_ids = tuple(sorted(str(value) for value in synchronization.get("connection_ids") or ()))
    integrity = manifest.get("integrity")
    safe_class = "clean"
    if isinstance(integrity, Mapping) and any(
        int(integrity.get(key) or 0) > 0
        for key in ("gap_count", "regression_count", "desync_count")
    ):
        safe_class = "unsafe"
    return (
        str(manifest.get("venue") or ""),
        str(manifest.get("family") or ""),
        str(manifest.get("symbol") or ""),
        connection_ids,
        safe_class,
    )


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError, OverflowError):
        return None
