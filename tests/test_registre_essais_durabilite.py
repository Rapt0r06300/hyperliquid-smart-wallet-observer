from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hl_observer.experimental import registre_essais as REG


def _ledger(root: Path) -> Path:
    return root / REG.REGISTRE_RELPATH


def _head(root: Path) -> Path:
    path = _ledger(root)
    return path.with_name(path.name + ".head.json")


def test_registry_chains_new_records_to_legacy_prefix_and_checks_them(tmp_path: Path) -> None:
    path = _ledger(tmp_path)
    path.parent.mkdir(parents=True)
    legacy = json.dumps({"family": "COPY_VAULT", "variant": "legacy", "sharpe": -0.1}) + "\n"
    legacy_bytes = legacy.encode("utf-8")
    path.write_bytes(legacy_bytes)

    result = REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "new", "phase": "resultat"})

    assert result["_integrity"]["version"] == 1
    payload = {key: value for key, value in result.items() if key != "_integrity"}
    expected_hash = hashlib.sha256(
        hashlib.sha256(legacy_bytes).hexdigest().encode("ascii") + b"\n" + REG._canonical_json(payload)
    ).hexdigest()
    assert result["_integrity"]["record_sha256"] == expected_hash
    assert len(REG.charger(tmp_path)) == 2
    assert _head(tmp_path).is_file()


def test_registry_refuses_modified_record_after_hash_chain_starts(tmp_path: Path) -> None:
    REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "original"})
    path = _ledger(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["variant"] = "modified"
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="integrity|intÃ©gritÃ©|hash"):
        REG.charger(tmp_path)


def test_registry_detects_truncated_tail_even_if_the_tail_is_not_json(tmp_path: Path) -> None:
    REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "one"})
    path = _ledger(tmp_path)
    path.write_bytes(path.read_bytes()[:-3])

    with pytest.raises(ValueError, match="(?i)truncated|tronqu|checkpoint|hash"):
        REG.charger(tmp_path)


def test_registry_recovers_valid_fsynced_records_after_stale_head_checkpoint(tmp_path: Path) -> None:
    REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "one"})
    checkpoint = _head(tmp_path).read_bytes()
    REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "two"})
    _head(tmp_path).write_bytes(checkpoint)

    assert [row["variant"] for row in REG.charger(tmp_path)] == ["one", "two"]
    REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "three"})
    assert [row["variant"] for row in REG.charger(tmp_path)] == ["one", "two", "three"]


def test_registry_serializes_concurrent_process_appends_and_keeps_the_chain(tmp_path: Path) -> None:
    source = str(Path(__file__).resolve().parents[1] / "src")
    code = (
        "import sys; sys.path.insert(0, " + repr(source) + "); "
        "from pathlib import Path; "
        "from hl_observer.experimental.registre_essais import enregistrer; "
        "root=Path(" + repr(str(tmp_path)) + "); "
        "[enregistrer(root, {'family':'COPY_VAULT','variant':f'p{sys.argv[1]}-{i}'}) for i in range(40)]"
    )
    processes = [
        subprocess.Popen([sys.executable, "-c", code, str(index)], cwd=tmp_path)
        for index in range(2)
    ]
    assert [process.wait(timeout=30) for process in processes] == [0, 0]

    records = REG.charger(tmp_path)
    assert len(records) == 80
    assert len({row["variant"] for row in records}) == 80
    assert all("_integrity" in row for row in records)


def test_registry_batches_are_durable_once_and_chain_every_row(tmp_path: Path, monkeypatch) -> None:
    REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "seed"})
    sync_calls: list[int] = []
    monkeypatch.setattr(REG.os, "fsync", lambda descriptor: sync_calls.append(descriptor))

    batch = REG.enregistrer_plusieurs(
        tmp_path,
        [{"family": "COPY_VAULT", "variant": f"batch-{index}"} for index in range(25)],
    )

    assert len(batch) == 25
    assert len(sync_calls) == 1  # one durable sync covers the complete preregistration/result batch
    rows = REG.charger(tmp_path)
    assert len(rows) == 26
    assert all("_integrity" in row for row in rows)
    assert rows[-1]["_integrity"]["record_sha256"] != rows[-2]["_integrity"]["record_sha256"]


def test_empty_registry_batch_is_a_noop(tmp_path: Path) -> None:
    assert REG.enregistrer_plusieurs(tmp_path, []) == []
    assert not _ledger(tmp_path).exists()


def test_registry_deduplicates_exact_retries_but_keeps_changed_results(tmp_path: Path) -> None:
    event = {
        "family": "COPY_VAULT",
        "variant": "cell-1",
        "params": {"direction": "LONG", "horizon_h": 4},
        "data_cutoff": "dataset-sha-1",
        "phase": "resultat",
        "result": "KILL",
        "pass_kill": "KILL",
        "sharpe": -0.2,
    }
    first = REG.enregistrer(tmp_path, event)
    retry = REG.enregistrer(tmp_path, event)
    changed = REG.enregistrer(tmp_path, {**event, "sharpe": -0.3})

    assert first["event_id"] == retry["event_id"]
    assert changed["event_id"] != first["event_id"]
    assert len(REG.charger(tmp_path)) == 2


def test_registry_rejects_reused_explicit_event_id_with_different_payload(tmp_path: Path) -> None:
    REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "a", "event_id": "fixed-id"})

    with pytest.raises(ValueError, match="event_id"):
        REG.enregistrer(tmp_path, {"family": "COPY_VAULT", "variant": "b", "event_id": "fixed-id"})
