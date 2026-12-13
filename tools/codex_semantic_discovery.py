#!/usr/bin/env python3
"""Generate and rank a local semantic Discovery V3.2 candidate pool."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC = REPO_ROOT / "src"
for _path in (_SRC, REPO_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from hl_observer.research.hypothesis_ledger import FAMILIES, load_records  # noqa: E402
from hl_observer.research.process_memory import (  # noqa: E402
    combine_process_records,
    load_process_records,
)
from hl_observer.research.research_context import (  # noqa: E402
    DEFAULT_SEMANTIC_CATALOG,
    SEMANTIC_SHORTLIST,
    fingerprint_semantic_inputs,
    read_repository_head,
    semantic_input_paths,
)
from hl_observer.research.semantic_discovery import (  # noqa: E402
    generate_semantic_plans,
    load_catalog,
    rank_semantic_plans,
)
from hl_observer.strategies.active_scope import require_active_strategy  # noqa: E402

DEFAULT_CATALOG = REPO_ROOT / DEFAULT_SEMANTIC_CATALOG
DEFAULT_LEDGER = REPO_ROOT / "runtime/codex_research/HYPOTHESIS_LEDGER.jsonl"
DEFAULT_PROCESS_MEMORY = REPO_ROOT / "runtime/codex_research/PROCESS_MEMORY.jsonl"
DEFAULT_HISTORICAL_PROCESS_MEMORY = REPO_ROOT / "docs/quant/HISTORICAL_EXPERIMENT_MEMORY.jsonl"
DEFAULT_STATUS = REPO_ROOT / "runtime/codex_research/SEMANTIC_DISCOVERY_STATUS.json"
DEFAULT_SHORTLIST = REPO_ROOT / SEMANTIC_SHORTLIST


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=sorted(FAMILIES), required=True)
    parser.add_argument("--pool-size", type=int, default=2000)
    parser.add_argument("--shortlist", type=int, default=12)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--process-memory", type=Path, default=DEFAULT_PROCESS_MEMORY)
    parser.add_argument(
        "--historical-process-memory",
        type=Path,
        default=DEFAULT_HISTORICAL_PROCESS_MEMORY,
        help="stable historical process-memory seed loaded before runtime memory",
    )
    parser.add_argument(
        "--retest-evidence",
        action="append",
        default=[],
        help=(
            "declared retest label for exploratory ranking only; this CLI does not "
            "verify the evidence or certify outcomes; repeatable"
        ),
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--status-out",
        type=Path,
        default=DEFAULT_STATUS,
        help="machine-readable search-accounting sidecar",
    )
    return parser


def _output_path(path: Path) -> Path:
    return path if path.is_absolute() else REPO_ROOT / "runtime/codex_research" / path.name


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(encoded + "\n", encoding="utf-8")
    temporary.replace(path)


def _load_aggregate_status(path: Path, head: str) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != 2
        or payload.get("head") != head
        or not isinstance(payload.get("families"), dict)
    ):
        return {}
    output: dict[str, dict] = {}
    for family, value in payload["families"].items():
        if family in FAMILIES and isinstance(value, dict) and value.get("family") == family:
            output[family] = value
    return output


def main() -> int:
    args = _parser().parse_args()
    try:
        family = require_active_strategy(args.family)
        input_paths = semantic_input_paths(
            REPO_ROOT,
            catalog_path=args.catalog,
            ledger_path=args.ledger,
            process_memory_path=args.process_memory,
            historical_process_memory_path=args.historical_process_memory,
        )
        source_inputs_before = fingerprint_semantic_inputs(REPO_ROOT, input_paths)
        catalog = load_catalog(args.catalog)
        plans = generate_semantic_plans(catalog, family, args.pool_size, args.seed)
        ledger = load_records(args.ledger)
        historical = load_process_records(args.historical_process_memory)
        runtime = load_process_records(args.process_memory)
        source_inputs_after = fingerprint_semantic_inputs(REPO_ROOT, input_paths)
        if source_inputs_before != source_inputs_after:
            raise ValueError("discovery inputs changed while the candidate pool was being built")
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    if args.retest_evidence:
        plans = [{**plan, "retest_evidence": list(args.retest_evidence)} for plan in plans]
    process = combine_process_records(historical, runtime)
    ranked = rank_semantic_plans(plans, ledger, process, args.shortlist)
    filtered = max(0, len(plans) - len(ranked))
    try:
        source_inputs_final = fingerprint_semantic_inputs(REPO_ROOT, input_paths)
        if source_inputs_final != source_inputs_after:
            raise ValueError("discovery inputs changed while the shortlist was being ranked")
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    source_inputs_after = source_inputs_final
    head = read_repository_head(REPO_ROOT)
    family_status = {
        "family": family,
        "generated": len(plans),
        "shortlisted": len(ranked),
        "distinct_mechanisms": len({row["mechanism_signature"] for row in ranked}),
        "distinct_archetypes": len({row["causal_archetype_key"] for row in ranked}),
        "distinct_measurement_archetypes": len({row["archetype_key"] for row in ranked}),
        "filtered_before_llm": filtered,
        "historical_memory_records": len(historical),
        "runtime_memory_records": len(runtime),
        "pool_size": args.pool_size,
        "shortlist_limit": args.shortlist,
        "seed": args.seed,
        "source_inputs": source_inputs_after,
        "data_availability_status": "NOT_CHECKED",
        "physical_data_verified": False,
        "data_feasibility_basis": "CATALOG_PRIOR_UNVERIFIED",
        "retest_evidence_status": (
            "UNVERIFIED_ASSERTION" if args.retest_evidence else "NONE"
        ),
        "network_io": False,
        "certifying": False,
    }
    payload = {
        "schema_version": 2,
        "head": head,
        **family_status,
        "shortlist": ranked,
    }
    # Keep stdout portable on Windows consoles using legacy code pages. The
    # persisted JSON artifact remains Unicode through _atomic_json.
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    status_path = _output_path(args.status_out)
    if args.out is not None:
        output = _output_path(args.out)
    elif status_path.resolve() == DEFAULT_STATUS.resolve():
        # The standard launcher keeps a recoverable artifact while preserving
        # its existing JSON stdout contract. Isolated callers can still use a
        # custom status path without writing into the repository runtime.
        output = DEFAULT_SHORTLIST
    else:
        output = None
    if output is not None:
        _atomic_json(output, payload)
        shortlist_output = fingerprint_semantic_inputs(
            REPO_ROOT, {"shortlist": output}
        )["shortlist"]
    else:
        shortlist_output = {"status": "STDOUT_ONLY"}
    family_status["shortlist_output"] = shortlist_output
    families = _load_aggregate_status(status_path, head)
    families[family] = family_status
    _atomic_json(
        status_path,
        {
            "schema_version": 2,
            "head": head,
            "families": families,
        },
    )
    if args.out is None:
        print(encoded)
        return 0
    print(str(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
