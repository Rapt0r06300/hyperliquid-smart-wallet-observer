#!/usr/bin/env python3
"""Bind explicit research lessons to exact Copy-Vault ledger evidence."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
for path in (SRC, REPO_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from hl_observer.research.hypothesis_ledger import (  # noqa: E402
    HypothesisValidationError,
    load_records,
)
from hl_observer.research.process_memory import (  # noqa: E402
    ProcessMemoryValidationError,
    append_process_record,
    bind_process_memory_to_source,
    load_process_records,
    process_memory_followup,
)

DEFAULT_LEDGER = Path("runtime/codex_research/HYPOTHESIS_LEDGER.jsonl")
DEFAULT_MEMORY = Path("runtime/codex_research/PROCESS_MEMORY.jsonl")


def _repo_path(value: Path) -> Path:
    return value if value.is_absolute() else REPO_ROOT / value


def _load_payload(path: Path) -> Mapping[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProcessMemoryValidationError(f"cannot read learning payload: {exc}") from exc
    if not isinstance(value, Mapping):
        raise ProcessMemoryValidationError("learning payload must be a JSON object")
    return value


def _emit(payload: Mapping[str, Any], stream=None) -> None:
    print(
        json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
        file=stream or sys.stdout,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--memory", "--process-memory", dest="memory", type=Path, default=DEFAULT_MEMORY)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Report eligible, missing, and stale lesson bindings")
    learn = commands.add_parser("learn", help="Append one explicitly prepared, evidence-bound lesson")
    learn.add_argument("payload", type=Path, help="JSON payload containing source IDs and process_memory")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    ledger_path = _repo_path(args.ledger)
    memory_path = _repo_path(args.memory)
    try:
        ledger_records = load_records(ledger_path)
        memory_records = load_process_records(memory_path)
        if args.command == "status":
            _emit(process_memory_followup(ledger_records, memory_records, family="copy_vault"))
            return 0

        payload = _load_payload(_repo_path(args.payload))
        source_id = payload.get("source_record_id")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ProcessMemoryValidationError("source_record_id is required")
        matches = [row for row in ledger_records if row["record_id"] == source_id]
        if len(matches) != 1:
            raise ProcessMemoryValidationError("source_record_id must identify exactly one ledger row")
        if any(row.get("source_record_id") == source_id for row in memory_records):
            raise ProcessMemoryValidationError("source record already has a runtime memory binding")
        record = bind_process_memory_to_source(matches[0], payload)
        appended = append_process_record(memory_path, record)
        _emit(
            {
                "status": "LEARNED",
                "record_id": appended["record_id"],
                "source_record_id": appended["source_record_id"],
                "source_record_sha256": appended["source_record_sha256"],
                "outcome": appended["outcome"],
                "evidence_count": appended["evidence_count"],
                "certifying": False,
                "memory": str(memory_path),
            }
        )
        return 0
    except (OSError, ValueError, HypothesisValidationError) as exc:
        _emit({"status": "BLOCKED", "error": str(exc)}, stream=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
