from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from hl_observer.ops import collector_lease
from hl_observer.ops.bounded_collection import (
    _background_creation_flags,
    attach_bounded_collectors,
    ensure_bounded_collectors,
    inspect_bounded_collectors,
    resolve_project_python,
    start_bounded_collectors,
)
from hl_observer.ops.collecteur_registry import (
    COLLECTEURS_CAMPAGNE,
    REGISTRE,
    collecteurs_pour_profil,
)
from hl_observer.ops.collector_lease import (
    create_lease,
    public_lease,
    validate_lease,
)


class _FakeProcess:
    def __init__(self, pid: int, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


def test_resolve_project_python_uses_latest_backup_before_tools_runtime(
    tmp_path: Path,
) -> None:
    older = tmp_path / "portable_runtime/python_backup_20260802_181823/python.exe"
    latest = tmp_path / "portable_runtime/python_backup_20260813_224532/python.exe"
    tools_runtime = tmp_path / "tools/python/python.exe"
    for executable in (older, latest, tools_runtime):
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.write_bytes(b"MZ")

    assert resolve_project_python(tmp_path) == latest.resolve()


def test_windows_background_collectors_break_away_from_parent_job() -> None:
    flags = _background_creation_flags("nt")

    assert flags & 0x08000000  # CREATE_NO_WINDOW
    assert flags & 0x00000200  # CREATE_NEW_PROCESS_GROUP
    assert flags & 0x01000000  # CREATE_BREAKAWAY_FROM_JOB
    assert flags & 0x00000040  # IDLE_PRIORITY_CLASS: yield to desktop workloads


def test_non_windows_background_collectors_use_no_creation_flags() -> None:
    assert _background_creation_flags("posix") == 0


def test_checkpoint_companion_is_campaign_only_and_never_in_launcher_profiles() -> None:
    assert {row["nom"] for row in COLLECTEURS_CAMPAGNE} == {"copy-vault-checkpoints"}
    for profile in ("core", "maintenance", "research", "harvest", "all"):
        assert "copy-vault-checkpoints" not in {
            row["nom"] for row in collecteurs_pour_profil(profile)
        }


def test_checkpoint_roles_designent_un_seul_redacteur_lie() -> None:
    roles = {
        row["nom"]: row.get("copy_vault_checkpoint_role")
        for row in REGISTRE + COLLECTEURS_CAMPAGNE
        if row["nom"] in {"userfills-live", "copy-vault-checkpoints"}
    }

    assert roles == {
        "userfills-live": "UNBOUND_SOURCE",
        "copy-vault-checkpoints": "BOUND_WRITER",
    }
    assert list(roles.values()).count("BOUND_WRITER") == 1


def test_lease_is_bounded_replaced_and_never_publicly_exposes_token(tmp_path: Path) -> None:
    lease_file, first = create_lease(
        tmp_path, duration_s=60.0, now=100.0, token="first-token"
    )
    assert validate_lease(lease_file, "first-token", tmp_path, now=159.999)[0] is True
    assert validate_lease(lease_file, "first-token", tmp_path, now=160.0)[:2] == (
        False,
        "COLLECTOR_LEASE_EXPIRED",
    )

    _, second = create_lease(
        tmp_path, duration_s=60.0, now=200.0, token="second-token"
    )
    assert validate_lease(lease_file, "first-token", tmp_path, now=201.0)[:2] == (
        False,
        "COLLECTOR_LEASE_REPLACED",
    )
    assert validate_lease(lease_file, "second-token", tmp_path, now=201.0)[0] is True
    assert "token" not in public_lease(second)
    assert public_lease(second)["paper_read_only"] is True
    assert public_lease(second)["real_execution"] is False
    assert first["lease_id"] != second["lease_id"]


def test_lease_replace_retries_transient_windows_file_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_replace = collector_lease.os.replace
    attempts = 0

    def flaky_replace(source: str | Path, destination: str | Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            error = PermissionError("temporary sharing violation")
            error.winerror = 5
            raise error
        real_replace(source, destination)

    monkeypatch.setattr(collector_lease.os, "replace", flaky_replace)
    monkeypatch.setattr(collector_lease.time, "sleep", lambda _seconds: None)

    lease_file, payload = create_lease(
        tmp_path, duration_s=60.0, now=100.0, token="retry-token"
    )

    assert attempts == 3
    assert validate_lease(lease_file, "retry-token", tmp_path, now=101.0)[0] is True
    assert payload["paper_read_only"] is True


def test_lease_fails_closed_for_wrong_root_and_safety_tampering(tmp_path: Path) -> None:
    lease_file, payload = create_lease(
        tmp_path, duration_s=60.0, now=100.0, token="token"
    )
    assert validate_lease(lease_file, "token", tmp_path / "other", now=101.0)[:2] == (
        False,
        "COLLECTOR_LEASE_ROOT_MISMATCH",
    )
    payload["real_execution"] = True
    lease_file.write_text(json.dumps(payload), encoding="utf-8")
    assert validate_lease(lease_file, "token", tmp_path, now=101.0)[:2] == (
        False,
        "COLLECTOR_LEASE_SAFETY_INVALID",
    )


@pytest.mark.parametrize("duration", [True, "60", float("nan"), float("inf"), 29.999])
def test_lease_creation_rejects_non_strict_duration_values(
    tmp_path: Path, duration: object
) -> None:
    with pytest.raises(ValueError):
        create_lease(tmp_path, duration_s=duration)  # type: ignore[arg-type]


@pytest.mark.parametrize("expires_at_ms", [True, "160000", 160000.5, 0])
def test_lease_validation_rejects_non_exact_expiration_values(
    tmp_path: Path, expires_at_ms: object
) -> None:
    lease_file, payload = create_lease(
        tmp_path, duration_s=60.0, now=100.0, token="token"
    )
    payload["expires_at_ms"] = expires_at_ms
    lease_file.write_text(json.dumps(payload), encoding="utf-8")

    assert validate_lease(lease_file, "token", tmp_path, now=101.0)[:2] == (
        False,
        "COLLECTOR_LEASE_EXPIRY_INVALID",
    )


def test_lease_validation_rejects_non_finite_clock(tmp_path: Path) -> None:
    lease_file, _ = create_lease(
        tmp_path, duration_s=60.0, now=100.0, token="token"
    )

    assert validate_lease(lease_file, "token", tmp_path, now=float("nan"))[:2] == (
        False,
        "COLLECTOR_LEASE_CLOCK_INVALID",
    )


def test_bounded_start_reuses_launcher_collector_and_starts_only_missing(
    tmp_path: Path,
) -> None:
    commands: list[list[str]] = []
    environments: list[dict[str, str]] = []
    sleeps: list[float] = []

    def inventory(_root: str | Path) -> list[dict[str, object]]:
        return [
            {
                "pid": 41,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/collecter_allmids.py --une-fois",
            }
        ]

    def spawn(command: list[str], _root: Path, environment: dict[str, str]) -> _FakeProcess:
        commands.append(command)
        environments.append(environment)
        return _FakeProcess(90)

    result = start_bounded_collectors(
        tmp_path,
        ["allmids-collector", "bbo-collector"],
        duration_s=60.0,
        startup_wait_s=2.0,
        process_inventory=inventory,
        spawner=spawn,
        sleeper=sleeps.append,
    )

    assert result["reutilises"] == ["allmids-collector"]
    assert result["demarres_et_verifies"] == ["bbo-collector"]
    assert result["pids"] == {"allmids-collector": 41, "bbo-collector": 90}
    assert result["manquants"] == []
    assert sleeps == [2.0]
    assert len(commands) == 1
    assert commands[0][0] == str(Path(sys.executable).resolve())
    assert "run_bounded_collector.py" in commands[0][1]
    assert "--lease-token" not in commands[0]
    assert environments[0]["HYPERSMART_COLLECTOR_LEASE_TOKEN"]
    assert "token" not in result["lease"]
    persisted = json.loads(
        (tmp_path / "runtime/data/economic_collection_pids.json").read_text(
            encoding="utf-8"
        )
    )
    assert persisted["pids"] == result["pids"]
    assert "token" not in json.dumps(persisted)


def test_bounded_start_never_reports_process_that_dies_during_startup(
    tmp_path: Path,
) -> None:
    def spawn(_command: list[str], _root: Path, _environment: dict[str, str]) -> _FakeProcess:
        return _FakeProcess(91, returncode=7)

    result = start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=60.0,
        startup_wait_s=0.25,
        process_inventory=lambda _root: [],
        spawner=spawn,
        sleeper=lambda _seconds: None,
    )

    assert result["pids"] == {}
    assert result["demarres_et_verifies"] == []
    assert result["manquants"] == ["bbo-collector"]
    assert result["early_returncodes"] == {"bbo-collector": 7}


def test_old_bounded_wrapper_is_not_reused_after_lease_replacement(tmp_path: Path) -> None:
    spawned: list[list[str]] = []

    def inventory(_root: str | Path) -> list[dict[str, object]]:
        return [
            {
                "pid": 50,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
            }
        ]

    def spawn(command: list[str], _root: Path, _environment: dict[str, str]) -> _FakeProcess:
        spawned.append(command)
        return _FakeProcess(51)

    result = start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=60.0,
        startup_wait_s=0.1,
        process_inventory=inventory,
        spawner=spawn,
        sleeper=lambda _seconds: None,
    )

    assert spawned
    assert result["reutilises"] == []
    assert result["pids"] == {"bbo-collector": 51}


def test_inspection_preserves_verified_active_campaign_without_restart(tmp_path: Path) -> None:
    def spawn(_command: list[str], _root: Path, _environment: dict[str, str]) -> _FakeProcess:
        return _FakeProcess(91)

    started = start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=60.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=spawn,
        sleeper=lambda _seconds: None,
    )
    lease = json.loads(
        (tmp_path / "runtime/data/economic_collection_lease.json").read_text(
            encoding="utf-8"
        )
    )
    now = float(lease["issued_at_ms"]) / 1000.0 + 1.0
    inspected = inspect_bounded_collectors(
        tmp_path,
        process_inventory=lambda _root: [
            {
                "pid": 91,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
            }
        ],
        now=now,
    )

    assert inspected is not None
    assert inspected["status"] == "ACTIVE"
    assert inspected["actifs"] == {"bbo-collector": 91}
    assert inspected["arretes"] == []
    assert inspected["lease_valid"] is True
    assert "token" not in json.dumps(inspected)
    assert inspected["pids"] == started["pids"]


def test_inspection_exposes_protocol_only_for_heartbeat_owned_by_active_pid(
    tmp_path: Path,
) -> None:
    def spawn(_command: list[str], _root: Path, _environment: dict[str, str]) -> _FakeProcess:
        return _FakeProcess(191)

    start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=60.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=spawn,
        sleeper=lambda _seconds: None,
    )
    heartbeat_dir = tmp_path / "runtime/research_lab/heartbeats"
    heartbeat_dir.mkdir(parents=True, exist_ok=True)
    heartbeat = heartbeat_dir / "bbo-collector.json"
    lease = json.loads(
        (tmp_path / "runtime/data/economic_collection_lease.json").read_text(
            encoding="utf-8"
        )
    )
    now = float(lease["issued_at_ms"]) / 1000.0 + 1.0
    heartbeat.write_text(
        json.dumps(
            {
                "pid": 191,
                "protocol": "bbo-causal-v2",
                "ts_ms": int(now * 1000) - 500,
            }
        ),
        encoding="utf-8",
    )
    def inventory(_root: Path) -> list[dict[str, object]]:
        return [
            {
                "pid": 191,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
            }
        ]

    inspected = inspect_bounded_collectors(tmp_path, process_inventory=inventory, now=now)
    assert inspected["protocols"] == {"bbo-collector": "bbo-causal-v2"}

    heartbeat.write_text(
        json.dumps(
            {
                "pid": 999,
                "protocol": "forged-protocol",
                "ts_ms": int(now * 1000) - 500,
            }
        ),
        encoding="utf-8",
    )
    inspected = inspect_bounded_collectors(tmp_path, process_inventory=inventory, now=now)
    assert inspected["protocols"] == {}


def test_inspection_reports_expired_or_missing_process_fail_closed(tmp_path: Path) -> None:
    def spawn(_command: list[str], _root: Path, _environment: dict[str, str]) -> _FakeProcess:
        return _FakeProcess(92)

    start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=60.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=spawn,
        sleeper=lambda _seconds: None,
    )
    lease = json.loads(
        (tmp_path / "runtime/data/economic_collection_lease.json").read_text(
            encoding="utf-8"
        )
    )
    after_expiry = float(lease["expires_at_ms"]) / 1000.0 + 1.0
    inspected = inspect_bounded_collectors(
        tmp_path,
        process_inventory=lambda _root: [],
        now=after_expiry,
    )

    assert inspected is not None
    assert inspected["status"] == "DEGRADED"
    assert inspected["actifs"] == {}
    assert inspected["arretes"] == ["bbo-collector"]
    assert inspected["lease_valid"] is False
    assert inspected["lease_reason"] == "COLLECTOR_LEASE_EXPIRED"


def test_inspection_rejects_replaced_lease_and_pid_reuse(tmp_path: Path) -> None:
    def spawn(_command: list[str], _root: Path, _environment: dict[str, str]) -> _FakeProcess:
        return _FakeProcess(93)

    start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=60.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=spawn,
        sleeper=lambda _seconds: None,
    )
    _, replacement = create_lease(
        tmp_path,
        duration_s=60.0,
        now=200.0,
        token="replacement-token",
    )
    inspected = inspect_bounded_collectors(
        tmp_path,
        process_inventory=lambda _root: [
            {
                "pid": 93,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python unrelated.py --name bbo-collector",
            }
        ],
        now=201.0,
    )

    assert inspected is not None
    assert inspected["status"] == "DEGRADED"
    assert inspected["actifs"] == {}
    assert inspected["arretes"] == ["bbo-collector"]
    assert inspected["lease_valid"] is False
    assert inspected["lease_reason"] == "COLLECTOR_LEASE_REPLACED"
    assert inspected["lease"]["lease_id"] == replacement["lease_id"]
    assert "token" not in json.dumps(inspected)


def test_attach_campaign_collector_preserves_active_lease_and_existing_pid(
    tmp_path: Path,
) -> None:
    spawned: list[list[str]] = []
    environments: list[dict[str, str]] = []

    start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=600.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=lambda _command, _root, _environment: _FakeProcess(301),
        sleeper=lambda _seconds: None,
    )
    lease_before = json.loads(
        (tmp_path / "runtime/data/economic_collection_lease.json").read_text(
            encoding="utf-8"
        )
    )

    def inventory(_root: str | Path) -> list[dict[str, object]]:
        return [
            {
                "pid": 301,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
            }
        ]

    def spawn(command: list[str], _root: Path, environment: dict[str, str]) -> _FakeProcess:
        spawned.append(command)
        environments.append(environment)
        return _FakeProcess(302)

    result = attach_bounded_collectors(
        tmp_path,
        ["copy-vault-checkpoints"],
        startup_wait_s=1.0,
        process_inventory=inventory,
        spawner=spawn,
        sleeper=lambda _seconds: None,
        now=float(lease_before["issued_at_ms"]) / 1000.0 + 1.0,
    )
    lease_after = json.loads(
        (tmp_path / "runtime/data/economic_collection_lease.json").read_text(
            encoding="utf-8"
        )
    )

    assert result["attached_without_lease_replacement"] is True
    assert result["pids"] == {"bbo-collector": 301, "copy-vault-checkpoints": 302}
    assert result["lease"]["lease_id"] == lease_before["lease_id"]
    assert lease_after == lease_before
    assert "token" not in json.dumps(result)
    assert environments[0]["HYPERSMART_COLLECTOR_LEASE_TOKEN"] == lease_before["token"]
    assert "collecter_copy_vault_checkpoints.py" in " ".join(spawned[0])
    assert "--lease-token" not in spawned[0]


def test_attach_campaign_collector_rejects_expired_or_replaced_lease(
    tmp_path: Path,
) -> None:
    start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=60.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=lambda _command, _root, _environment: _FakeProcess(401),
        sleeper=lambda _seconds: None,
    )
    lease = json.loads(
        (tmp_path / "runtime/data/economic_collection_lease.json").read_text(
            encoding="utf-8"
        )
    )
    inventory = lambda _root: [  # noqa: E731 - compact deterministic fake
        {
            "pid": 401,
            "ppid": 1,
            "name": "python.exe",
            "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
        }
    ]
    after_expiry = float(lease["expires_at_ms"]) / 1000.0 + 1.0
    try:
        attach_bounded_collectors(
            tmp_path,
            ["copy-vault-checkpoints"],
            process_inventory=inventory,
            now=after_expiry,
        )
    except RuntimeError as exc:
        assert "ACTIVE_CAMPAIGN:DEGRADED" in str(exc)
    else:
        raise AssertionError("expired lease must fail closed")

    create_lease(tmp_path, duration_s=60.0, now=after_expiry + 10, token="replacement")
    try:
        attach_bounded_collectors(
            tmp_path,
            ["copy-vault-checkpoints"],
            process_inventory=inventory,
            now=after_expiry + 11,
        )
    except RuntimeError as exc:
        assert "ACTIVE_CAMPAIGN:DEGRADED" in str(exc)
    else:
        raise AssertionError("replaced lease must fail closed")


def test_ensure_attaches_campaign_companion_without_replacing_active_lease(
    tmp_path: Path,
) -> None:
    start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=600.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=lambda _command, _root, _environment: _FakeProcess(501),
        sleeper=lambda _seconds: None,
    )
    lease_path = tmp_path / "runtime/data/economic_collection_lease.json"
    lease_before = json.loads(lease_path.read_text(encoding="utf-8"))

    result = ensure_bounded_collectors(
        tmp_path,
        ["bbo-collector", "copy-vault-checkpoints"],
        startup_wait_s=0.0,
        process_inventory=lambda _root: [
            {
                "pid": 501,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
            }
        ],
        spawner=lambda _command, _root, _environment: _FakeProcess(502),
        sleeper=lambda _seconds: None,
        now=float(lease_before["issued_at_ms"]) / 1000.0 + 1.0,
    )
    lease_after = json.loads(lease_path.read_text(encoding="utf-8"))

    assert result["status"] == "ACTIVE"
    assert result["actifs"] == {
        "bbo-collector": 501,
        "copy-vault-checkpoints": 502,
    }
    assert result["attached_without_lease_replacement"] is True
    assert lease_after == lease_before
    assert result["lease"]["lease_id"] == lease_before["lease_id"]
    assert "token" not in json.dumps(result)


def test_ensure_attaches_missing_normal_collector_without_replacing_lease(
    tmp_path: Path,
) -> None:
    start_bounded_collectors(
        tmp_path,
        ["bbo-collector"],
        duration_s=600.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=lambda _command, _root, _environment: _FakeProcess(601),
        sleeper=lambda _seconds: None,
    )
    lease_path = tmp_path / "runtime/data/economic_collection_lease.json"
    lease_before = lease_path.read_bytes()
    spawn_calls: list[list[str]] = []

    result = ensure_bounded_collectors(
        tmp_path,
        ["bbo-collector", "allmids-collector"],
        startup_wait_s=0.0,
        process_inventory=lambda _root: [
            {
                "pid": 601,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
            }
        ],
        spawner=lambda command, _root, _environment: (
            spawn_calls.append(command) or _FakeProcess(602)
        ),
        sleeper=lambda _seconds: None,
    )

    assert result["status"] == "ACTIVE"
    assert result["actifs"] == {
        "bbo-collector": 601,
        "allmids-collector": 602,
    }
    assert result["manquants"] == []
    assert result["attached_without_lease_replacement"] is True
    assert len(spawn_calls) == 1
    assert "collecter_allmids.py" in " ".join(spawn_calls[0])
    assert lease_path.read_bytes() == lease_before


def test_ensure_restarts_one_dead_requested_collector_without_stopping_survivor(
    tmp_path: Path,
) -> None:
    pids = iter((701, 702))
    start_bounded_collectors(
        tmp_path,
        ["bbo-collector", "allmids-collector"],
        duration_s=600.0,
        startup_wait_s=0.0,
        process_inventory=lambda _root: [],
        spawner=lambda _command, _root, _environment: _FakeProcess(next(pids)),
        sleeper=lambda _seconds: None,
    )
    lease_path = tmp_path / "runtime/data/economic_collection_lease.json"
    lease_before = lease_path.read_bytes()
    spawned: list[list[str]] = []

    result = ensure_bounded_collectors(
        tmp_path,
        ["bbo-collector", "allmids-collector"],
        startup_wait_s=0.0,
        process_inventory=lambda _root: [
            {
                "pid": 701,
                "ppid": 1,
                "name": "python.exe",
                "cmd": "python tools/run_bounded_collector.py --name bbo-collector",
            }
        ],
        spawner=lambda command, _root, _environment: (
            spawned.append(command) or _FakeProcess(703)
        ),
        sleeper=lambda _seconds: None,
    )

    assert result["status"] == "ACTIVE"
    assert result["actifs"] == {
        "bbo-collector": 701,
        "allmids-collector": 703,
    }
    assert len(spawned) == 1
    assert "collecter_allmids.py" in " ".join(spawned[0])
    assert lease_path.read_bytes() == lease_before


def test_lease_read_retries_transient_windows_file_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1/12/2026, 18:03:53 : a collector alive for three days stopped on
    ``COLLECTOR_LEASE_UNREADABLE`` while the machine was loaded. The writer already
    retried a transient Windows lock; the reader did not. It now retries the same codes."""
    lease_file, payload = create_lease(tmp_path, duration_s=60.0, now=100.0, token="read-retry")
    real_read_text = Path.read_text
    attempts = 0

    def flaky_read_text(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal attempts
        if self.name == lease_file.name:
            attempts += 1
            if attempts < 3:
                error = PermissionError("temporary sharing violation")
                error.winerror = 32
                raise error
        return real_read_text(self, *args, **kwargs)

    pauses: list[float] = []
    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    monkeypatch.setattr(collector_lease.time, "sleep", pauses.append)

    valid, reason, validated = validate_lease(lease_file, "read-retry", tmp_path, now=101.0)

    assert valid is True and reason == ""
    assert validated is not None and validated["lease_id"] == payload["lease_id"]
    assert attempts == 3 and len(pauses) == 2


def test_lease_read_fails_closed_after_bounded_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lease_file, _payload = create_lease(tmp_path, duration_s=60.0, now=100.0, token="still-locked")

    def locked_read_text(self: Path, *args: object, **kwargs: object) -> str:
        error = PermissionError("access denied")
        error.winerror = 5
        raise error

    pauses: list[float] = []
    monkeypatch.setattr(Path, "read_text", locked_read_text)
    monkeypatch.setattr(collector_lease.time, "sleep", pauses.append)

    assert validate_lease(lease_file, "still-locked", tmp_path, now=101.0) == (
        False, "COLLECTOR_LEASE_UNREADABLE", None)
    assert 1 <= len(pauses) <= 20 and sum(pauses) <= 1.0      # bounded : never waits more than a second


def test_lease_read_does_not_wait_for_a_missing_or_foreign_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses: list[float] = []
    monkeypatch.setattr(collector_lease.time, "sleep", pauses.append)

    # a deleted lease must stop its collectors at once : no retry
    assert validate_lease(tmp_path / "absent.json", "token", tmp_path, now=1.0) == (
        False, "COLLECTOR_LEASE_UNREADABLE", None)

    lease_file, _payload = create_lease(tmp_path, duration_s=60.0, now=100.0, token="foreign")

    def denied_read_text(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError("not a transient Windows lock")      # no winerror : not retried

    monkeypatch.setattr(Path, "read_text", denied_read_text)
    assert validate_lease(lease_file, "foreign", tmp_path, now=101.0) == (
        False, "COLLECTOR_LEASE_UNREADABLE", None)
    assert pauses == []
