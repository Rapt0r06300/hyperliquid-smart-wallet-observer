from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

REGISTRE_RELPATH = Path("runtime") / "data" / "registre_essais.jsonl"
CHAMPS = (
    "family",
    "variant",
    "parameter_hash",
    "data_cutoff",
    "universe",
    "horizon",
    "cost_model_version",
    "execution_model_version",
    "result",
    "pass_kill",
    "preregistration_ts",
    "phase",  # phase âˆˆ {preregistration, resultat}; each is a separate append-only event.
    "event_id",  # stable identity; exact retries deduplicate, changed results remain new trials.
)
_INTEGRITY_FIELD = "_integrity"
_INTEGRITY_VERSION = 1
_HEAD_SCHEMA = "alina.experiment_registry_head.v1"
_LOCK_TIMEOUT_SECONDS = 30.0


class RegistreIntegriteError(ValueError):
    """Raised when an experiment ledger or its durable checkpoint is incomplete or altered."""


def parameter_hash(params: dict) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")



def _event_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Stable scientific event content, excluding only wall-clock metadata and identity fields."""
    fields = [champ for champ in CHAMPS if champ not in ("preregistration_ts", "event_id")]
    return {champ: row.get(champ) for champ in fields} | {"sharpe": row.get("sharpe")}


def _event_id(row: dict[str, Any]) -> str:
    supplied = row.get("event_id")
    if supplied is not None:
        if not isinstance(supplied, str) or not supplied.strip():
            raise ValueError("event_id must be a non-empty string")
        return supplied
    return hashlib.sha256(_canonical_json(_event_payload(row))).hexdigest()

def _head_path(path: Path) -> Path:
    return path.with_name(path.name + ".head.json")


def _lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


@contextlib.contextmanager
def _verrou_exclusif(path: Path) -> Iterator[None]:
    """Cross-process advisory lock, with the same protocol on Windows and POSIX."""
    lock_path = _lock_path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    acquired = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
            os.fsync(handle.fileno())
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    acquired = True
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out locking experiment registry: {path}") from exc
                    time.sleep(0.025)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            acquired = True
        yield
    finally:
        if acquired:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _checkpoint_from_path(path: Path) -> dict[str, Any] | None:
    checkpoint_path = _head_path(path)
    if not checkpoint_path.exists():
        return None
    try:
        value = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RegistreIntegriteError(f"Invalid registry head checkpoint: {checkpoint_path}") from exc
    if not isinstance(value, dict) or value.get("schema") != _HEAD_SCHEMA:
        raise RegistreIntegriteError(f"Unsupported registry head checkpoint: {checkpoint_path}")
    for key in ("byte_length", "record_count", "tail_length"):
        if isinstance(value.get(key), bool) or not isinstance(value.get(key), int) or value[key] < 0:
            raise RegistreIntegriteError(f"Invalid {key} in registry head checkpoint")
    if not isinstance(value.get("head_sha256"), str) or len(value["head_sha256"]) != 64:
        raise RegistreIntegriteError("Invalid head hash in registry checkpoint")
    tail_hash = value.get("tail_sha256")
    if tail_hash is not None and (not isinstance(tail_hash, str) or len(tail_hash) != 64):
        raise RegistreIntegriteError("Invalid tail hash in registry checkpoint")
    return value


def _scan(raw: bytes, checkpoint: dict[str, Any] | None = None) -> tuple[list[dict], dict[str, Any]]:
    if raw and not raw.endswith(b"\n"):
        raise RegistreIntegriteError("Truncated final JSONL record (missing newline)")

    rows: list[dict] = []
    legacy_hasher = hashlib.sha256()
    chain_started = False
    chain_head: str | None = None
    offset = 0
    checkpoint_seen = checkpoint is None
    checkpoint_offset = checkpoint["byte_length"] if checkpoint is not None else None
    if checkpoint_offset is not None and checkpoint_offset > len(raw):
        raise RegistreIntegriteError("Registry is shorter than its durable head checkpoint (truncated)")

    def state_hash() -> str:
        return chain_head if chain_started and chain_head is not None else legacy_hasher.hexdigest()

    if checkpoint_offset == 0:
        checkpoint_seen = True
        if checkpoint is not None and (
            checkpoint.get("record_count") != 0
            or checkpoint.get("head_sha256") != hashlib.sha256(b"").hexdigest()
            or checkpoint.get("tail_length") != 0
            or checkpoint.get("tail_sha256") is not None
        ):
            raise RegistreIntegriteError("Invalid empty registry checkpoint")

    for line_number, raw_line in enumerate(raw.splitlines(keepends=True), start=1):
        if not raw_line.endswith(b"\n"):
            raise RegistreIntegriteError(f"Truncated JSONL record at line {line_number}")
        line = raw_line.rstrip(b"\r\n")
        if not line.strip():
            if chain_started:
                raise RegistreIntegriteError(f"Blank line inside integrity chain at line {line_number}")
            legacy_hasher.update(raw_line)
            offset += len(raw_line)
        else:
            try:
                row = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RegistreIntegriteError(f"Invalid JSONL record at line {line_number}") from exc
            if not isinstance(row, dict):
                raise RegistreIntegriteError(f"Registry record {line_number} is not an object")

            integrity = row.get(_INTEGRITY_FIELD)
            if integrity is None:
                if chain_started:
                    raise RegistreIntegriteError(f"Unchained record after integrity chain at line {line_number}")
                legacy_hasher.update(raw_line)
            else:
                if not isinstance(integrity, dict) or integrity.get("version") != _INTEGRITY_VERSION:
                    raise RegistreIntegriteError(f"Unsupported integrity metadata at line {line_number}")
                expected_previous = chain_head if chain_started else legacy_hasher.hexdigest()
                payload = {key: value for key, value in row.items() if key != _INTEGRITY_FIELD}
                expected_record = hashlib.sha256(
                    expected_previous.encode("ascii") + b"\n" + _canonical_json(payload)
                ).hexdigest()
                if integrity.get("record_sha256") != expected_record:
                    raise RegistreIntegriteError(f"Record hash mismatch at line {line_number}")
                chain_started = True
                chain_head = expected_record
            rows.append(row)
            offset += len(raw_line)

        if checkpoint is not None and offset == checkpoint_offset:
            tail = raw_line if offset else b""
            expected_tail = hashlib.sha256(tail).hexdigest() if tail else None
            if (
                checkpoint.get("record_count") != len(rows)
                or checkpoint.get("head_sha256") != state_hash()
                or checkpoint.get("tail_length") != len(tail)
                or checkpoint.get("tail_sha256") != expected_tail
            ):
                raise RegistreIntegriteError("Registry prefix does not match durable head checkpoint")
            checkpoint_seen = True

    if not checkpoint_seen:
        raise RegistreIntegriteError("Registry checkpoint is not aligned to a complete record")
    state = {
        "schema": _HEAD_SCHEMA,
        "byte_length": len(raw),
        "record_count": len(rows),
        "head_sha256": state_hash(),
        "tail_length": len(raw.splitlines(keepends=True)[-1]) if raw else 0,
        "tail_sha256": hashlib.sha256(raw.splitlines(keepends=True)[-1]).hexdigest() if raw else None,
    }
    return rows, state


def _read_state_for_append(path: Path) -> tuple[list[dict], dict[str, Any]]:
    checkpoint = _checkpoint_from_path(path)
    if not path.exists():
        if checkpoint is not None:
            raise RegistreIntegriteError("Registry file is missing but its head checkpoint remains")
        return [], _scan(b"")[1]
    return _scan(path.read_bytes(), checkpoint)


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_checkpoint(path: Path, state: dict[str, Any]) -> None:
    checkpoint_path = _head_path(path)
    encoded = (json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    descriptor, temp_name = tempfile.mkstemp(prefix=checkpoint_path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(encoded)
            handle.flush()
        # The JSONL ledger is the durable source of truth (fsynced before this call).
        # This checkpoint is a rebuildable acceleration cache; atomic replace is enough.
        os.replace(temp_name, checkpoint_path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp_name)
        raise


def _normaliser_essai(essai: dict) -> dict[str, Any]:
    ligne = {champ: essai.get(champ) for champ in CHAMPS}
    if ligne["preregistration_ts"] is None:
        ligne["preregistration_ts"] = int(time.time() * 1000)
    if ligne["parameter_hash"] is None and isinstance(essai.get("params"), dict):
        ligne["parameter_hash"] = parameter_hash(essai["params"])
    ligne["sharpe"] = essai.get("sharpe")
    ligne["event_id"] = _event_id(ligne)
    _canonical_json(ligne)  # Reject NaN/Infinity and non-JSON values before touching the ledger.
    return ligne


def enregistrer_plusieurs(root: Path, essais: list[dict] | tuple[dict, ...]) -> list[dict]:
    """Durably append a batch; exact retries are deduplicated by stable scientific event identity."""
    lignes = [_normaliser_essai(essai) for essai in essais]
    if not lignes:
        return []

    path = Path(root) / REGISTRE_RELPATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with _verrou_exclusif(path):
        existants, state = _read_state_for_append(path)
        par_id: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        for existant in existants:
            event_id = _event_id(existant)
            contenu = _event_payload(existant)
            previous = par_id.get(event_id)
            if previous is not None and previous[1] != contenu:
                raise RegistreIntegriteError(f"Conflicting existing records share event_id {event_id}")
            par_id.setdefault(event_id, (existant, contenu))

        a_ecrire: list[dict[str, Any]] = []
        resultat_par_id: dict[str, dict[str, Any]] = {}
        for ligne in lignes:
            event_id = ligne["event_id"]
            contenu = _event_payload(ligne)
            previous = par_id.get(event_id)
            if previous is not None:
                if previous[1] != contenu:
                    raise ValueError(f"event_id reused with a different experiment payload: {event_id}")
                resultat_par_id[event_id] = previous[0]
                continue
            par_id[event_id] = (ligne, contenu)
            resultat_par_id[event_id] = ligne
            a_ecrire.append(ligne)

        if not a_ecrire:
            return [resultat_par_id[ligne["event_id"]] for ligne in lignes]

        previous_hash = state["head_sha256"]
        encoded_rows: list[bytes] = []
        for ligne in a_ecrire:
            record_hash = hashlib.sha256(
                previous_hash.encode("ascii") + b"\n" + _canonical_json(ligne)
            ).hexdigest()
            ligne[_INTEGRITY_FIELD] = {
                "version": _INTEGRITY_VERSION,
                "record_sha256": record_hash,
            }
            encoded_rows.append(
                (json.dumps(ligne, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
            )
            previous_hash = record_hash

        batch = b"".join(encoded_rows)
        descriptor = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0),
            0o666,
        )
        try:
            remaining = memoryview(batch)
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise OSError("Could not append experiment ledger batch")
                remaining = remaining[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

        _write_checkpoint(
            path,
            {
                "schema": _HEAD_SCHEMA,
                "byte_length": state["byte_length"] + len(batch),
                "record_count": state["record_count"] + len(a_ecrire),
                "head_sha256": previous_hash,
                "tail_length": len(encoded_rows[-1]),
                "tail_sha256": hashlib.sha256(encoded_rows[-1]).hexdigest(),
            },
        )
    return [resultat_par_id[ligne["event_id"]] for ligne in lignes]


def enregistrer(root: Path, essai: dict) -> dict:
    """Append one durable event; batch callers should use `enregistrer_plusieurs`."""
    return enregistrer_plusieurs(root, [essai])[0]


def charger(root: Path) -> list[dict]:
    """Load and verify the append-only registry; never treat corruption as an empty ledger."""
    path = Path(root) / REGISTRE_RELPATH
    with _verrou_exclusif(path):
        checkpoint = _checkpoint_from_path(path)
        if not path.exists():
            if checkpoint is not None:
                raise RegistreIntegriteError("Registry file is missing but its head checkpoint remains")
            return []
        rows, _ = _scan(path.read_bytes(), checkpoint)
        return rows


def sharpes_tous_essais(essais: list[dict], *, family: str | None = None) -> list[float]:
    """Sharpe de TOUS les essais (gagnants et KILL), jamais uniquement des survivants."""
    out = []
    for essai in essais:
        if family and essai.get("family") != family:
            continue
        sharpe = essai.get("sharpe")
        if isinstance(sharpe, (int, float)) and not isinstance(sharpe, bool) and math.isfinite(float(sharpe)):
            out.append(float(sharpe))
    return out


__all__ = [
    "enregistrer",
    "enregistrer_plusieurs",
    "charger",
    "parameter_hash",
    "sharpes_tous_essais",
    "CHAMPS",
    "REGISTRE_RELPATH",
    "RegistreIntegriteError",
]
