"""Compact, local-only resume context for Codex Discovery V3.2."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from hl_observer.research.hypothesis_ledger import FAMILIES, compact_status, load_records
from hl_observer.research.process_memory import (
    combine_process_records,
    load_process_records,
    process_memory_followup,
    process_memory_summary,
)
from hl_observer.strategies.active_scope import (
    active_strategy_families,
    require_active_strategy,
)

DEFAULT_LEDGER = Path("runtime/codex_research/HYPOTHESIS_LEDGER.jsonl")
DEFAULT_PROCESS_MEMORY = Path("runtime/codex_research/PROCESS_MEMORY.jsonl")
HISTORICAL_PROCESS_MEMORY = Path("docs/quant/HISTORICAL_EXPERIMENT_MEMORY.jsonl")
SEMANTIC_STATUS = Path("runtime/codex_research/SEMANTIC_DISCOVERY_STATUS.json")
SEMANTIC_SHORTLIST = Path("runtime/codex_research/SEMANTIC_SHORTLIST.json")
DEFAULT_SEMANTIC_CATALOG = Path(
    ".agents/skills/alina-quant-research/references/semantic-catalog-v32.json"
)
SEMANTIC_CODE_INPUTS = {
    "semantic_engine": Path("src/hl_observer/research/semantic_discovery.py"),
    "semantic_availability": Path("src/hl_observer/research/semantic_availability.py"),
    "sample_fill_source": Path("src/hl_observer/collection/forward_poll_fills.py"),
    "sample_l2_validation": Path("src/hl_observer/normalization/l2_book.py"),
    "sample_manifest_validation": Path("src/hl_observer/backtesting/copy_vault_labo_deux_phases.py"),
    "sample_external_bridge": Path("src/hl_observer/backtesting/copy_vault_telechargements_vers_labo.py"),
    "sample_book_validation": Path("src/hl_observer/backtesting/copy_vault_carnet_validation.py"),
    "semantic_cli": Path("tools/codex_semantic_discovery.py"),
    "active_scope": Path("src/hl_observer/strategies/active_scope.py"),
    "hypothesis_ledger_code": Path("src/hl_observer/research/hypothesis_ledger.py"),
    "process_memory_code": Path("src/hl_observer/research/process_memory.py"),
    "measured_laws_code": Path("src/hl_observer/research/lois_mesurees.py"),
    "research_context_code": Path("src/hl_observer/research/research_context.py"),
}
# Le sondage facultatif exécute ces règles de prix, de coût et de causalité.
# Une modification locale doit invalider la sélection même sans nouveau commit.
_REPLAY_SOURCES = (
    "backtesting/copy_vault_executable.py",
    "backtesting/copy_vault_executable_execution.py",
    "backtesting/copy_vault_book_index.py",
    "backtesting/copy_vault_book_loader.py",
    "backtesting/copy_vault_causal_selection.py",
    "backtesting/copy_vault_execution_math.py",
    "backtesting/copy_vault_funding_realise.py",
    "backtesting/copy_vault_funding_fields.py",
    "backtesting/copy_vault_protocol.py",
    "backtesting/copy_vault_evidence.py",
    "economics/assumptions.py",
    "economics/families.py",
    "economics/numeric.py",
    "economics/proof_binding.py",
    "config/frais_venues.py",
    "contrat_paper.py",
    "instrument_identity.py",
    "funding/funding_times.py",
)
SEMANTIC_CODE_INPUTS.update({
    f"episode_probe_{path}": Path("src/hl_observer") / path for path in _REPLAY_SOURCES
})
SEMANTIC_REQUIRED_SOURCE_INPUTS = frozenset({"catalog", *SEMANTIC_CODE_INPUTS})
_FINGERPRINT_CHUNK_BYTES = 1024 * 1024
_DATA_HINTS = (
    "data/bbo_synchro.jsonl",
    "runtime/data/bbo_synchro.jsonl",
    "runtime/bbo_synchro.jsonl",
    "runtime/codex_research/HYPOTHESIS_LEDGER.jsonl",
    "runtime/codex_research/PROCESS_MEMORY.jsonl",
    "runtime/copy_vault",
    "runtime/lead_lag",
    "runtime/cross_venue",
)
_BBO_HINTS = frozenset(
    {
        "data/bbo_synchro.jsonl",
        "runtime/data/bbo_synchro.jsonl",
        "runtime/bbo_synchro.jsonl",
    }
)
_BBO_MAX_AGE_SECONDS = 300.0
_SEMANTIC_SHORTLIST_MAX_BYTES = 256 * 1024
_SEMANTIC_SHORTLIST_PREVIEW_LIMIT = 5
_SEMANTIC_SHORTLIST_FIELDS = (
    "semantic_key",
    "event",
    "context",
    "data_surface",
    "temporal_operator",
    "regime",
    "target",
    "execution",
    "mechanism",
)


def semantic_input_paths(
    repo_root: str | Path,
    *,
    catalog_path: str | Path | None = None,
    ledger_path: str | Path | None = None,
    process_memory_path: str | Path | None = None,
    historical_process_memory_path: str | Path | None = None,
) -> dict[str, Path]:
    """Return every data and code input that can change semantic discovery."""
    root = Path(repo_root).resolve()

    def resolve(value: str | Path | None, default: Path) -> Path:
        candidate = Path(value) if value is not None else default
        return candidate if candidate.is_absolute() else root / candidate

    inputs = {
        "catalog": resolve(catalog_path, DEFAULT_SEMANTIC_CATALOG),
        "hypothesis_ledger": resolve(ledger_path, DEFAULT_LEDGER),
        "runtime_process_memory": resolve(process_memory_path, DEFAULT_PROCESS_MEMORY),
        "historical_process_memory": resolve(
            historical_process_memory_path, HISTORICAL_PROCESS_MEMORY
        ),
    }
    inputs.update({name: root / path for name, path in SEMANTIC_CODE_INPUTS.items()})
    return inputs


def fingerprint_semantic_inputs(
    repo_root: str | Path, inputs: dict[str, Path]
) -> dict[str, dict[str, int | str | None]]:
    """Hash the exact, bounded set of source and data files used by discovery."""
    root = Path(repo_root).resolve()
    fingerprints: dict[str, dict[str, int | str | None]] = {}
    for name, path in inputs.items():
        resolved = path.resolve()
        try:
            display_path = resolved.relative_to(root).as_posix()
        except ValueError:
            display_path = f"external/{resolved.name}"

        digest = hashlib.sha256()
        size_bytes = 0
        try:
            with resolved.open("rb") as handle:
                while chunk := handle.read(_FINGERPRINT_CHUNK_BYTES):
                    digest.update(chunk)
                    size_bytes += len(chunk)
        except FileNotFoundError:
            fingerprints[name] = {
                "path": display_path,
                "status": "MISSING",
                "size_bytes": None,
                "sha256": None,
            }
            continue
        fingerprints[name] = {
            "path": display_path,
            "status": "VERIFIED",
            "size_bytes": size_bytes,
            "sha256": digest.hexdigest(),
        }
    return fingerprints


def _git_dir(repo_root: Path) -> Path | None:
    marker = repo_root / ".git"
    if marker.is_dir():
        return marker
    if marker.is_file():
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
        if text.startswith("gitdir:"):
            raw = text.split(":", 1)[1].strip()
            path = Path(raw)
            return path if path.is_absolute() else (repo_root / path).resolve()
    return None


def _common_git_dir(git_dir: Path) -> Path:
    marker = git_dir / "commondir"
    if not marker.exists():
        return git_dir
    raw = marker.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return git_dir
    path = Path(raw)
    return path if path.is_absolute() else (git_dir / path).resolve()


def _valid_sha(value: str) -> bool:
    return len(value) == 40 and all(char in "0123456789abcdefABCDEF" for char in value)


def _read_ref_from_dir(directory: Path, ref: str) -> str | None:
    ref_path = directory / ref
    if ref_path.exists():
        value = ref_path.read_text(encoding="utf-8", errors="replace").strip()
        if _valid_sha(value):
            return value.lower()
    packed = directory / "packed-refs"
    if packed.exists():
        for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(("#", "^")):
                continue
            parts = line.split()
            if len(parts) == 2 and parts[1] == ref and _valid_sha(parts[0]):
                return parts[0].lower()
    return None


def _read_head(repo_root: Path) -> str:
    git_dir = _git_dir(repo_root)
    if git_dir is None:
        return "UNKNOWN"
    head_path = git_dir / "HEAD"
    if not head_path.exists():
        return "UNKNOWN"
    head = head_path.read_text(encoding="utf-8", errors="replace").strip()
    if _valid_sha(head):
        return head.lower()
    if not head.startswith("ref:"):
        return "UNKNOWN"
    ref = head.split(":", 1)[1].strip()
    common_dir = _common_git_dir(git_dir)
    for directory in dict.fromkeys((git_dir, common_dir)):
        resolved = _read_ref_from_dir(directory, ref)
        if resolved is not None:
            return resolved
    return "UNKNOWN"


def read_repository_head(repo_root: str | Path) -> str:
    """Read the exact local repository HEAD without invoking git or the network."""
    return _read_head(Path(repo_root).resolve())


def _resolve(repo_root: Path, value: str | Path | None, default: Path) -> Path:
    path = Path(value) if value is not None else default
    return path if path.is_absolute() else repo_root / path


def _select_family(records: list[dict[str, Any]]) -> str:
    del records  # Historical activity never changes the authoritative family scope.
    active = sorted(active_strategy_families())
    if len(active) != 1:
        raise RuntimeError("research auto-selection requires exactly one active family")
    return require_active_strategy(active[0])


def _next_actions(status: dict[str, Any]) -> list[str]:
    if status["records"] == 0:
        return ["establish_baseline", "generate_semantic_shortlist"]
    if status["rediscovery_required"]:
        return ["pivot_semantic_discovery", "generate_semantic_shortlist"]
    if status["challenger_required"]:
        return ["run_champion_challenger", "generate_semantic_shortlist"]
    return ["continue_v31_controller", "generate_semantic_shortlist"]


def _semantic_status(
    repo_root: Path,
    family: str,
    head: str,
    *,
    ledger_path: Path | None = None,
    process_memory_path: Path | None = None,
) -> dict[str, Any]:
    path = repo_root / SEMANTIC_STATUS
    empty = {
        "available": False,
        "family": family,
        "data_availability_status": "UNKNOWN",
        "physical_data_verified": False,
        "certifying": False,
        "generated": 0,
        "shortlisted": 0,
        "filtered_before_llm": 0,
    }
    if not path.exists() or head == "UNKNOWN":
        return empty
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return empty
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != 2
        or payload.get("head") != head
        or not isinstance(payload.get("families"), dict)
    ):
        return empty
    family_payload = payload["families"].get(family)
    if not isinstance(family_payload, dict) or family_payload.get("family") != family:
        return empty
    # A valid hypothesis shortlist is not evidence that its required market
    # data exists, is physically present, or has passed certification.
    if (
        family_payload.get("data_availability_status") not in ("NOT_CHECKED", "EXPLORATORY_SAMPLE_CHECKED")
        or family_payload.get("physical_data_verified") is not False
        or family_payload.get("certifying") is not False
    ):
        return empty

    try:
        expected_inputs = fingerprint_semantic_inputs(
            repo_root,
            semantic_input_paths(
                repo_root,
                ledger_path=ledger_path,
                process_memory_path=process_memory_path,
            ),
        )
    except OSError:
        return empty
    recorded_inputs = family_payload.get("source_inputs")
    if not isinstance(recorded_inputs, dict) or recorded_inputs != expected_inputs:
        return empty
    if any(
        expected_inputs[name]["status"] != "VERIFIED"
        for name in SEMANTIC_REQUIRED_SOURCE_INPUTS
    ):
        return empty
    output = family_payload.get("shortlist_output")
    if not isinstance(output, dict) or output.get("status") != "VERIFIED":
        return empty
    output_path = output.get("path")
    if not isinstance(output_path, str) or output_path.startswith("external/"):
        return empty
    resolved_output = (repo_root / output_path).resolve()
    try:
        relative_output = resolved_output.relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return empty
    try:
        current_output = fingerprint_semantic_inputs(
            repo_root, {"shortlist": resolved_output}
        )["shortlist"]
    except OSError:
        return empty
    if (
        output != current_output
        or output.get("path") != relative_output
        or type(output.get("size_bytes")) is not int
        or output["size_bytes"] <= 0
    ):
        return empty

    values: dict[str, int] = {}
    for key in ("generated", "shortlisted", "filtered_before_llm"):
        value = family_payload.get(key, 0)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return empty
        values[key] = value
    if (
        values["shortlisted"] > values["generated"]
        or values["filtered_before_llm"]
        != values["generated"] - values["shortlisted"]
    ):
        return empty

    try:
        if resolved_output.stat().st_size > _SEMANTIC_SHORTLIST_MAX_BYTES:
            return empty
        shortlist_payload = json.loads(resolved_output.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return empty
    candidates = shortlist_payload.get("shortlist") if isinstance(shortlist_payload, dict) else None
    if (
        not isinstance(shortlist_payload, dict)
        or shortlist_payload.get("schema_version") != 2
        or shortlist_payload.get("head") != head
        or shortlist_payload.get("family") != family
        or not isinstance(candidates, list)
        or len(candidates) != values["shortlisted"]
    ):
        return empty

    availability_status = family_payload["data_availability_status"]
    sample = family_payload.get("exploratory_sample")
    if shortlist_payload.get("exploratory_sample") != sample:
        return empty
    if availability_status == "EXPLORATORY_SAMPLE_CHECKED":
        if not isinstance(sample, dict):
            return empty
        try:
            from hl_observer.research.semantic_availability import verifier_liaison_sondage

            verifier_liaison_sondage(repo_root, sample)
        except (OSError, ValueError, TypeError, RuntimeError, ImportError):
            return empty
    elif sample is not None:
        return empty

    preview: list[dict[str, Any]] = []
    for candidate in candidates:
        if (
            not isinstance(candidate, dict)
            or candidate.get("family") != family
            or candidate.get("physical_data_verified") is not False
        ):
            return empty
        surface = str(candidate.get("data_surface", "")).casefold()
        count = sample["observed_counts"].get(surface) if sample is not None else None
        externe = sample is not None and sample.get("scope") == "EXTERNAL_EXPLORATORY_SAMPLE"
        expected_status = ("NOT_CHECKED" if count is None else "NOT_OBSERVED_IN_SAMPLE" if not count else
                           "OBSERVED_IN_EXTERNAL_EXPLORATORY_SAMPLE" if externe else "OBSERVED_IN_EXPLORATORY_SAMPLE")
        expected_basis = ("CATALOG_PRIOR_UNVERIFIED" if count is None else
                          "VERIFIED_EXTERNAL_SAMPLE_SCHEDULING_ONLY" if externe else "VERIFIED_LOCAL_SAMPLE_SCHEDULING_ONLY")
        if (candidate.get("data_availability_status") != expected_status
                or candidate.get("data_feasibility_basis") != expected_basis
                or candidate.get("sample_observations") != count
                or (count is not None and type(candidate.get("sample_observations")) is not int)):
            return empty
        expected_episode = None
        if sample is not None and sample.get("replay_feasibility") is not None:
            from hl_observer.research.semantic_availability import signal_rejouabilite

            try:
                expected_episode = signal_rejouabilite(sample["replay_feasibility"], candidate)
            except (ValueError, TypeError):
                return empty
        if candidate.get("episode_feasibility") != expected_episode:
            return empty
        if any(
            not isinstance(candidate.get(field), str)
            or not candidate[field].strip()
            or len(candidate[field]) > (512 if field == "mechanism" else 160)
            for field in _SEMANTIC_SHORTLIST_FIELDS
        ):
            return empty
        semantic_key = candidate["semantic_key"]
        if len(semantic_key) != 64 or any(char not in "0123456789abcdef" for char in semantic_key):
            return empty
        law_memory = candidate.get("prior_measured_law_memory")
        matches = law_memory.get("matches") if isinstance(law_memory, dict) else None
        if (
            not isinstance(law_memory, dict)
            or law_memory.get("source") != "src/hl_observer/research/lois_mesurees.py"
            or law_memory.get("policy") != "ADVISORY_ONLY"
            or law_memory.get("evidence_status") != "HISTORICAL_REQUIRES_REVALIDATION"
            or not isinstance(matches, list)
            or len(matches) > 4
        ):
            return empty
        for match in matches:
            if not isinstance(match, dict) or any(
                not isinstance(match.get(field), str)
                or not match[field].strip()
                or len(match[field]) > max_chars
                for field, max_chars in (
                    ("key", 128),
                    ("verdict", 64),
                    ("date", 32),
                    ("title", 240),
                    ("measured_summary", 240),
                    ("reopen_condition", 320),
                )
            ):
                return empty
        if len(preview) < _SEMANTIC_SHORTLIST_PREVIEW_LIMIT:
            preview.append(
                {
                    **{field: candidate[field] for field in _SEMANTIC_SHORTLIST_FIELDS},
                    "data_availability_status": expected_status,
                    "physical_data_verified": False,
                    **({"sample_observations": count} if count is not None else {}),
                    **({"episode_feasibility": expected_episode} if expected_episode is not None else {}),
                    "prior_measured_law_memory": law_memory,
                }
            )
    return {
        "available": True,
        "family": family,
        "source_inputs_verified": True,
        "shortlist_path": relative_output,
        "shortlist_preview": preview,
        "shortlist_items_total": values["shortlisted"],
        "shortlist_items_included": len(preview),
        "shortlist_preview_truncated": values["shortlisted"] > len(preview),
        "data_availability_status": availability_status,
        "sample_counts_independently_verified": False,
        "physical_data_verified": False,
        "certifying": False,
        **values,
    }


def _last_nonblank_json_object(path: Path) -> bool:
    """Validate only the bounded JSONL tail so large captures stay cheap to inspect."""
    try:
        size = path.stat().st_size
        if size <= 0:
            return False
        with path.open("rb") as handle:
            handle.seek(max(0, size - 8192))
            tail = handle.read().decode("utf-8", errors="replace").splitlines()
        last = next((line.strip() for line in reversed(tail) if line.strip()), None)
        if last is None:
            return False
        return isinstance(json.loads(last), dict)
    except (OSError, json.JSONDecodeError):
        return False


def _fresh_bbo_hint(path: Path, *, now: float | None = None) -> bool:
    try:
        stat = path.stat()
    except OSError:
        return False
    if not path.is_file() or stat.st_size <= 0:
        return False
    current = time.time() if now is None else now
    age = current - stat.st_mtime
    if age < -5.0 or age > _BBO_MAX_AGE_SECONDS:
        return False
    return _last_nonblank_json_object(path)


def _data_surface_hints(root: Path) -> list[str]:
    hints: list[str] = []
    for item in _DATA_HINTS:
        target = root / item
        if item in _BBO_HINTS:
            if _fresh_bbo_hint(target):
                hints.append(item)
            continue
        if target.exists():
            hints.append(item)
    return hints


def build_research_context(
    repo_root: str | Path,
    family: str | None = None,
    ledger_path: str | Path | None = None,
    process_memory_path: str | Path | None = None,
) -> dict[str, Any]:
    """Build a compact deterministic context pack using local files only."""
    root = Path(repo_root).resolve()
    selected_family = _select_family([]) if family is None else require_active_strategy(family)
    if selected_family not in FAMILIES:
        raise ValueError(f"family must be one of {sorted(FAMILIES)}")
    ledger_target = _resolve(root, ledger_path, DEFAULT_LEDGER)
    process_target = _resolve(root, process_memory_path, DEFAULT_PROCESS_MEMORY)
    ledger_records = load_records(ledger_target)

    selected_status = compact_status(ledger_records, family=selected_family)

    runtime_memory = load_process_records(process_target)
    historical_target = root / HISTORICAL_PROCESS_MEMORY
    historical_memory = load_process_records(historical_target) if historical_target.exists() else []
    combined_memory = combine_process_records(historical_memory, runtime_memory)
    memory = process_memory_summary(combined_memory, family=selected_family)
    memory_followup = process_memory_followup(
        ledger_records,
        runtime_memory,
        family="copy_vault",
    )

    all_status = compact_status(ledger_records)
    parameter_only = all_status["change_class_counts"].get("PARAMETER_ONLY", 0)
    rejected = all_status["stage_counts"].get("REJECTED", 0)
    blocked = all_status["stage_counts"].get("BLOCKED", 0)
    head = _read_head(root)
    semantic = _semantic_status(
        root,
        selected_family,
        head,
        ledger_path=ledger_target,
        process_memory_path=process_target,
    )
    next_actions = _next_actions(selected_status)
    memory_action = {
        "REVIEW_STALE_BINDINGS": "inspect_stale_process_memory_bindings",
        "REVIEW_ELIGIBLE_LESSONS": "review_and_bind_eligible_process_memory_lessons",
        "NO_LEARNABLE_EVIDENCE": "review_process_memory_followup",
    }[memory_followup["next_action"]]
    next_actions.insert(0, memory_action)

    return {
        "schema_version": 1,
        "head": head,
        "family": selected_family,
        "network_io": False,
        "quota_policy": {
            "resume_source": "compact_context_only",
            "full_history_scan": False,
            "sealed_775_scan": False,
            "raw_log_scan": False,
            "model_roundtrips": "decision_only",
        },
        "ledger": selected_status,
        "process_memory": memory,
        "process_memory_followup": memory_followup,
        "trial_accounting": {
            "ledger_trials": all_status["trial_count"],
            "unique_hypotheses": all_status["unique_hypotheses"],
            "parameter_only_records": parameter_only,
            "rejected_or_blocked_records": rejected + blocked,
            "semantic_candidates_filtered_before_llm": semantic["filtered_before_llm"],
        },
        "semantic_discovery": semantic,
        "memory_sources": {
            "historical_records": len(historical_memory),
            "runtime_records": len(runtime_memory),
        },
        "data_surface_hints": _data_surface_hints(root),
        "next_actions": next_actions,
    }


__all__ = [
    "DEFAULT_LEDGER",
    "DEFAULT_PROCESS_MEMORY",
    "HISTORICAL_PROCESS_MEMORY",
    "SEMANTIC_STATUS",
    "build_research_context",
    "read_repository_head",
]
