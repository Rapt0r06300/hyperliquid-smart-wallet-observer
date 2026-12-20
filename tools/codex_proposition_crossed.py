#!/usr/bin/env python3
"""Verify an additive crossed-field patch without modifying Claude's source file."""
from __future__ import annotations

import argparse
import copy
import difflib
import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("src/hl_observer/backtesting/copy_vault_causal_selection.py")
ANCHOR = '            "action": row["action"],\n            "source_dataset_id": row.get("source_dataset_id"),\n'
REPLACEMENT = (
    '            "action": row["action"],\n'
    '            "crossed": row.get("crossed") if type(row.get("crossed")) is bool else None,\n'
    '            "source_dataset_id": row.get("source_dataset_id"),\n'
)


def _load_cluster(source: str) -> Any:
    namespace: dict[str, Any] = {"__name__": "crossed_patch_verification"}
    exec(compile(source, str(SOURCE), "exec"), namespace)
    return namespace["cluster_metaorders"]


def verify() -> tuple[dict[str, Any], str]:
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    original = (ROOT / SOURCE).read_text(encoding="utf-8")
    if original.count(ANCHOR) != 1:
        raise ValueError("Source changed or already patched; inspect it before proposing a patch")
    proposed = original.replace(ANCHOR, REPLACEMENT)
    before, after = _load_cluster(original), _load_cluster(proposed)
    cases = []
    for native, expected in ((True, True), (False, False), (None, None), ("false", None), (1, None)):
        first = {
            "event_id": "first", "ts_ms": 1000, "received_at_ms": 1010,
            "direction": 1, "coin": "ETH", "vault": "0xabc", "action": "OPEN",
            "dir": "Open Long", "taille_usd": 100.0, "move_frac": 0.0,
            "source": "LIVE_POLL", "is_snapshot": False, "crossed": native,
        }
        later = {**first, "event_id": "later", "ts_ms": 1001, "received_at_ms": 1011,
                 "action": "ADD", "crossed": True}
        old, old_audit = before([first, later])
        new, new_audit = after([first, later])
        assert len(old) == len(new) == 1 and old_audit == new_audit
        assert "crossed" not in old[0]["member_events"][0]
        assert new[0]["member_events"][0]["crossed"] is expected
        assert new[0]["member_events"][1]["crossed"] is True
        stripped = copy.deepcopy(new)
        for member in stripped[0]["member_events"]:
            del member["crossed"]
        assert stripped == old
        cases.append({"input": native, "preserved": expected})
    patch = "".join(difflib.unified_diff(
        original.splitlines(keepends=True), proposed.splitlines(keepends=True),
        fromfile=f"a/{SOURCE.as_posix()}", tofile=f"b/{SOURCE.as_posix()}",
    ))
    return {
        "status": "PROPOSED_ONLY", "fixture_only": True,
        "source_normalized_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "patch_sha256": hashlib.sha256(patch.encode()).hexdigest(),
        "cases": cases, "unchanged_without_new_field": True,
    }, patch


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--patch-out", type=Path)
    args = parser.parse_args()
    proof, patch = verify()
    if args.patch_out:
        with args.patch_out.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(patch)
    print(json.dumps(proof, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
