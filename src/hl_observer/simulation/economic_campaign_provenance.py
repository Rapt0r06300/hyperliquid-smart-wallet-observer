"""Immutable dataset provenance and parameter-freeze helpers."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from collections.abc import Iterable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

from .economic_objective import canonical_family

REPORT_DIR = Path("runtime") / "reports" / "economic_campaigns"
_SAFE_IDENTIFIER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")


def _canonical_json(value: Any) -> str:
    """Serialize protocol material without accepting non-finite JSON numbers."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_json_sha256(value: Any) -> str:
    """Hash JSON with the one canonical encoding used by freeze contracts."""
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def canonical_parameters_sha256(parameters: Mapping[str, Any]) -> str:
    """Return a type-sensitive, Unicode-stable parameter digest."""
    if not isinstance(parameters, Mapping):
        raise TypeError("parameters must be a mapping")
    return canonical_json_sha256(dict(parameters))


def freeze_payload_sha256(payload: Mapping[str, Any]) -> str:
    """Hash every immutable freeze field, excluding only the hash itself."""
    material = dict(payload)
    material.pop("freeze_payload_sha256", None)
    return canonical_json_sha256(material)


def verified_freeze_payload(payload: object, family: str | None = None) -> bool:
    """Accept only a complete, intact PAPER freeze as an evidence boundary."""
    if not isinstance(payload, Mapping):
        return False
    frozen_at_ms = payload.get("frozen_at_ms")
    parameters = payload.get("parameters")
    parameter_digest = payload.get("parameters_sha256")
    try:
        expected_family = canonical_family(family) if family is not None else None
        actual_family = canonical_family(payload.get("family"))
        parameters_digest = canonical_parameters_sha256(parameters)
        return bool(
            payload.get("schema_version") == "hypersmart.economic_parameter_freeze.v1"
            and "revision" not in payload
            and (expected_family is None or actual_family == expected_family)
            and payload.get("selected_before_final_evaluation") is True
            and isinstance(parameters, Mapping)
            and isinstance(parameter_digest, str)
            and parameter_digest == parameters_digest
            and isinstance(frozen_at_ms, int)
            and not isinstance(frozen_at_ms, bool)
            and frozen_at_ms > 0
            and payload.get("paper_only") is True
            and payload.get("real_execution") is False
            and isinstance(payload.get("dataset_provenance"), Mapping)
            and payload.get("freeze_payload_sha256") == freeze_payload_sha256(payload)
        )
    except (TypeError, ValueError, OverflowError):
        return False


def _exact_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _same_protocol_value(actual: Any, expected: Any) -> bool:
    try:
        return _canonical_json(actual) == _canonical_json(expected)
    except (TypeError, ValueError, OverflowError):
        return False


def _sha256(path: Path, *, full_limit_bytes: int = 128 * 1024 * 1024) -> tuple[str, str]:
    """Hash a complete small file or both edges of a large append-only tape."""
    size = path.stat().st_size
    digest = hashlib.sha256()
    if size <= full_limit_bytes:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest(), "FULL_SHA256"
    edge = 1024 * 1024
    with path.open("rb") as handle:
        digest.update(handle.read(edge))
        handle.seek(max(0, size - edge))
        digest.update(handle.read(edge))
    digest.update(str(size).encode("ascii"))
    return digest.hexdigest(), "EDGE_SHA256_WITH_SIZE"


def _provenance_path(root: Path, value: str | Path) -> tuple[Path, str, str]:
    candidate = Path(value)
    absolute = candidate if candidate.is_absolute() else root / candidate
    resolved = absolute.resolve()
    try:
        display = resolved.relative_to(root).as_posix()
    except ValueError:
        display = str(resolved).replace("\\", "/")
    return resolved, display, display.casefold()


def _write_immutable_json(target: Path, payload: Mapping[str, Any]) -> None:
    """Fsync a same-directory temp file, then publish atomically without overwrite."""
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(
                payload,
                handle,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError:
            try:
                existing = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, TypeError, ValueError) as exc:
                raise RuntimeError(f"immutable freeze collision: {target}") from exc
            if existing != payload:
                raise RuntimeError(f"immutable freeze collision: {target}") from None
    finally:
        with suppress(FileNotFoundError):
            temporary.unlink()


def dataset_provenance(
    root: str | Path,
    paths: Iterable[str | Path],
    *,
    optional_paths: Iterable[str | Path] = (),
) -> dict[str, Any]:
    """Describe exact local inputs without pretending a partial hash is full."""
    project_root = Path(root).resolve()
    requested_paths = list(paths)
    optional_keys = {_provenance_path(project_root, value)[2] for value in optional_paths}
    path_keys = {_provenance_path(project_root, value)[2] for value in requested_paths}
    if not optional_keys.issubset(path_keys):
        raise ValueError("optional_paths must also appear in paths")
    files: list[dict[str, Any]] = []
    for value in requested_paths:
        path, display, path_key = _provenance_path(project_root, value)
        required = path_key not in optional_keys
        if not path.is_file():
            files.append({
                "path": display,
                "exists": False,
                "required": required,
            })
            continue
        digest, method = _sha256(path)
        stat = path.stat()
        files.append({
            "path": display,
            "exists": True,
            "required": required,
            "size_bytes": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "fingerprint": digest,
            "fingerprint_method": method,
        })
    material = _canonical_json(files)
    return {
        "files": files,
        "dataset_fingerprint": hashlib.sha256(material.encode("utf-8")).hexdigest(),
    }


def audit_frozen_dataset_provenance(
    root: str | Path, freeze_payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Allow exact reproduction only when every frozen input has an exact match.

    Edge hashes are useful for cheap change detection on large append-only tapes, but
    cannot prove byte-for-byte identity. They therefore never authorize reproduction.
    File mtimes are deliberately ignored: moving an identical immutable file must not
    change its content identity. Inputs that change while being hashed are rejected.
    """
    project_root = Path(root).resolve()
    freeze = freeze_payload.get("freeze")
    if not isinstance(freeze, Mapping):
        freeze = freeze_payload
    provenance = freeze.get("dataset_provenance") if isinstance(freeze, Mapping) else None
    frozen_files = provenance.get("files") if isinstance(provenance, Mapping) else None
    if not isinstance(frozen_files, list) or not frozen_files:
        return {
            "schema_version": "hypersmart.frozen_dataset_audit.v1",
            "status": "UNMEASURABLE_FROZEN_PROVENANCE_MISSING",
            "reproduction_allowed": False,
            "file_count": 0,
            "files": [],
        }

    reports: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in frozen_files:
        path_text = item.get("path") if isinstance(item, Mapping) else None
        if not isinstance(path_text, str) or not path_text.strip():
            reports.append({"path": None, "status": "INVALID_FROZEN_PATH"})
            continue
        relative = Path(path_text)
        if relative.is_absolute() or ".." in relative.parts:
            reports.append({"path": path_text.replace("\\", "/"), "status": "PATH_OUTSIDE_ROOT"})
            continue
        try:
            resolved = (project_root / relative).resolve()
            resolved.relative_to(project_root)
        except (OSError, ValueError):
            reports.append({"path": relative.as_posix(), "status": "PATH_OUTSIDE_ROOT"})
            continue
        display_path = relative.as_posix()
        key = display_path.casefold()
        if key in seen:
            reports.append({"path": display_path, "status": "DUPLICATE_FROZEN_PATH"})
            continue
        seen.add(key)

        expected_exists = item.get("exists")
        if not isinstance(expected_exists, bool):
            reports.append({"path": display_path, "status": "INVALID_FROZEN_EXISTENCE"})
            continue
        required = item.get("required", True)
        if not isinstance(required, bool):
            reports.append({"path": display_path, "status": "INVALID_FROZEN_REQUIREMENT"})
            continue
        if not resolved.exists():
            reports.append({
                "path": display_path,
                "status": (
                    "OPTIONAL_INPUT_ABSENT"
                    if not expected_exists and not required
                    else "REQUIRED_INPUT_ABSENT_AT_FREEZE"
                    if not expected_exists
                    else "FROZEN_INPUT_MISSING"
                ),
            })
            continue
        if not resolved.is_file():
            reports.append({"path": display_path, "status": "INPUT_NOT_A_FILE"})
            continue
        if not expected_exists:
            reports.append({"path": display_path, "status": "UNEXPECTED_INPUT_PRESENT"})
            continue

        expected_size = item.get("size_bytes")
        expected_hash = item.get("fingerprint")
        expected_method = item.get("fingerprint_method")
        if (
            isinstance(expected_size, bool)
            or not isinstance(expected_size, int)
            or expected_size < 0
            or not isinstance(expected_hash, str)
            or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_hash)
            or expected_method not in {"FULL_SHA256", "EDGE_SHA256_WITH_SIZE"}
        ):
            reports.append({"path": display_path, "status": "INVALID_FROZEN_FINGERPRINT"})
            continue

        try:
            before = resolved.stat()
            # Recompute a full digest when the freeze claims one; retain bounded edge
            # hashing only when the freeze itself recorded that weaker method.
            full_limit = max(1, before.st_size) if expected_method == "FULL_SHA256" else 0
            actual_hash, actual_method = _sha256(resolved, full_limit_bytes=full_limit)
            after = resolved.stat()
        except OSError as exc:
            reports.append({
                "path": display_path,
                "status": "INPUT_READ_ERROR",
                "error_type": type(exc).__name__,
            })
            continue
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            reports.append({"path": display_path, "status": "INPUT_CHANGED_DURING_AUDIT"})
            continue
        if before.st_size != expected_size:
            reports.append({"path": display_path, "status": "INPUT_SIZE_MISMATCH"})
            continue
        if actual_method != expected_method or actual_hash.casefold() != expected_hash.casefold():
            reports.append({"path": display_path, "status": "INPUT_FINGERPRINT_MISMATCH"})
            continue
        reports.append({
            "path": display_path,
            "status": (
                "MATCHED_FULL_SHA256"
                if expected_method == "FULL_SHA256"
                else "MATCHED_PARTIAL_EDGE_SHA256"
            ),
        })

    accepted = {"MATCHED_FULL_SHA256", "OPTIONAL_INPUT_ABSENT"}
    verified_full_input_count = sum(
        item.get("status") == "MATCHED_FULL_SHA256" for item in reports
    )
    reproduction_allowed = verified_full_input_count > 0 and all(
        item.get("status") in accepted for item in reports
    )
    has_partial = any(
        item.get("status") == "MATCHED_PARTIAL_EDGE_SHA256" for item in reports
    )
    return {
        "schema_version": "hypersmart.frozen_dataset_audit.v1",
        "status": (
            "EXACT_INPUT_MATCH"
            if reproduction_allowed
            else "UNMEASURABLE_PARTIAL_FINGERPRINT"
            if has_partial
            else "UNMEASURABLE_NO_VERIFIED_INPUTS"
            if not verified_full_input_count and all(
                item.get("status") == "OPTIONAL_INPUT_ABSENT" for item in reports
            )
            else "FROZEN_INPUTS_MISMATCH"
        ),
        "reproduction_allowed": reproduction_allowed,
        "file_count": len(reports),
        "verified_full_input_count": verified_full_input_count,
        "files": reports,
    }


def freeze_parameters(
    root: str | Path,
    family: str,
    parameters: Mapping[str, Any],
    datasets: Mapping[str, Any],
    *,
    campaign_id: str | None = None,
    frozen_at_ms: int | None = None,
) -> dict[str, Any]:
    """Write an immutable parameter selection before final evaluation."""
    project_root = Path(root).resolve()
    normalized = canonical_family(family)
    timestamp = (
        int(time.time() * 1000)
        if frozen_at_ms is None
        else _exact_non_negative_int(frozen_at_ms)
    )
    if timestamp is None or timestamp <= 0:
        raise ValueError(
            "frozen_at_ms must be an exact non-negative integer greater than zero"
        )
    parameter_hash = canonical_parameters_sha256(parameters)
    identifier = campaign_id or f"{timestamp}-{parameter_hash[:12]}"
    if not isinstance(identifier, str) or not _SAFE_IDENTIFIER_RE.fullmatch(identifier):
        raise ValueError("campaign_id must be a safe filename identifier")
    relative = REPORT_DIR / "freezes" / normalized / f"{identifier}.json"
    target = project_root / relative
    payload: dict[str, Any] = {
        "schema_version": "hypersmart.economic_parameter_freeze.v1",
        "campaign_id": identifier,
        "family": normalized,
        "frozen_at_ms": timestamp,
        "selected_before_final_evaluation": True,
        "parameters": dict(parameters),
        "parameters_sha256": parameter_hash,
        "dataset_provenance": dict(datasets),
        "paper_only": True,
        "real_execution": False,
        "path": relative.as_posix(),
    }
    payload["freeze_payload_sha256"] = freeze_payload_sha256(payload)
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_immutable_json(target, payload)
    return payload


def freeze_train_selected_parameters(
    root: str | Path,
    family: str,
    parameters: Mapping[str, Any],
    datasets: Mapping[str, Any],
    *,
    selection_eligible: bool,
) -> dict[str, Any] | None:
    """Freeze only a train-selected hypothesis that passed its economic gate."""
    if not selection_eligible:
        return None
    declared = parameters.get("training_selection_eligible")
    if declared is not True:
        raise ValueError(
            "refusing parameter freeze: training_selection_eligible must be true"
        )
    return freeze_parameters(root, family, parameters, datasets)


def freeze_or_reuse_parameters(
    root: str | Path,
    family: str,
    parameters: Mapping[str, Any],
    datasets: Mapping[str, Any],
) -> dict[str, Any]:
    """Reuse the oldest physical freeze for identical parameters."""
    project_root = Path(root).resolve()
    normalized = canonical_family(family)
    parameter_hash = canonical_parameters_sha256(parameters)
    directory = project_root / REPORT_DIR / "freezes" / normalized
    if directory.is_dir():
        reusable: list[dict[str, Any]] = []
        for path in sorted(directory.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if (
                verified_freeze_payload(payload, normalized)
                and payload.get("parameters_sha256") == parameter_hash
                and dict(payload.get("parameters") or {}) == dict(parameters)
            ):
                reusable.append(payload)
        if reusable:
            return min(
                reusable,
                key=lambda payload: _exact_non_negative_int(payload.get("frozen_at_ms")) or 0,
            )
    return freeze_parameters(project_root, normalized, parameters, datasets)


def find_oldest_parameter_freeze(
    root: str | Path,
    family: str,
    *,
    required_parameters: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Return the oldest immutable freeze matching a protocol signature."""
    if not isinstance(required_parameters, Mapping):
        return None
    project_root = Path(root).resolve()
    normalized = canonical_family(family)
    directory = project_root / REPORT_DIR / "freezes" / normalized
    if not directory.is_dir():
        return None
    matches: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not verified_freeze_payload(payload, normalized):
            continue
        parameters = payload["parameters"]
        frozen_at_ms = _exact_non_negative_int(payload.get("frozen_at_ms"))
        if (
            frozen_at_ms is not None
            and
            payload.get("family") == normalized
            and payload.get("selected_before_final_evaluation") is True
            and all(
                key in parameters
                and _same_protocol_value(parameters[key], value)
                for key, value in required_parameters.items()
            )
        ):
            matches.append(payload)
    if not matches:
        return None
    return min(
        matches,
        key=lambda payload: _exact_non_negative_int(payload.get("frozen_at_ms")) or 0,
    )


def merge_sources_with_frozen_provenance(
    root: str | Path,
    selected_sources: Iterable[str | Path],
    freeze: Mapping[str, Any] | None,
) -> list[Path]:
    """Preserve frozen input files while append-only datasets grow."""
    project_root = Path(root).resolve()
    candidates: list[Path] = [Path(value) for value in selected_sources]
    provenance = (
        freeze.get("dataset_provenance") if isinstance(freeze, Mapping) else None
    )
    files = provenance.get("files") if isinstance(provenance, Mapping) else None
    if isinstance(files, list):
        for item in files:
            path_text = item.get("path") if isinstance(item, Mapping) else None
            if isinstance(path_text, str) and path_text.strip():
                candidates.append(Path(path_text))
    merged: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        absolute = candidate if candidate.is_absolute() else project_root / candidate
        try:
            resolved = absolute.resolve()
            resolved.relative_to(project_root)
        except (OSError, ValueError):
            continue
        key = str(resolved).casefold()
        if key in seen or not resolved.is_file():
            continue
        seen.add(key)
        merged.append(resolved)
    return merged
