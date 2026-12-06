"""Offline proof of canonical-main update + published-byte recovery entrypoints."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _module():
    spec = importlib.util.spec_from_file_location(
        "alina_complete_sync_test", ROOT / "tools" / "sync_complete_clone.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _stub_main(monkeypatch, module, root, *, dirty=False, origin=None, local_head=None):
    """Double de git. ``local_head`` : SHA de HEAD AVANT la fusion (défaut = déjà à jour).

    13/11/2026 — `synchronize_main` ne lance plus `merge --ff-only` quand HEAD vaut déjà
    `origin/main` (le dépôt suit 1 937 328 fichiers : toute commande qui touche l'index de 332 Mo
    le relit et le réécrit). Le double doit donc pouvoir représenter un HEAD EN RETARD, sinon la
    fusion n'a jamais lieu et les tests qui la vérifient ne testent plus rien.
    """
    calls = []
    etat = {"head": local_head or "b" * 40}
    current_origin = origin or (
        "https://github.com/Rapt0r06300/hyperliquid-smart-wallet-observer.git"
    )
    responses = {
        ("rev-parse", "--show-toplevel"): str(root),
        ("symbolic-ref", "--quiet", "--short", "HEAD"): "main",
        ("remote", "get-url", "origin"): current_origin,
        ("fetch", "--no-tags", "origin", "main"): "",
        ("rev-parse", "refs/remotes/origin/main"): "b" * 40,
        ("rev-parse", "HEAD"): "b" * 40,
    }

    def command(_root, *args):
        calls.append(args)
        if args not in responses:
            raise AssertionError(f"unexpected git command {args}")
        if args == ("rev-parse", "HEAD"):
            return etat["head"]
        return responses[args]

    def adopter(_root):
        # 23/11/2026 : plus de `merge --ff-only` (index entier relu, écran noir 15-30 min) ;
        # l'avance rapide passe par le moteur de POUSSER-GITHUB en mode `--adopter-seulement`.
        calls.append(("ADOPTION_SANS_BALAYAGE",))
        etat["head"] = "b" * 40

    monkeypatch.setattr(module, "_git", command)
    monkeypatch.setattr(module, "_adopter_github_main", adopter)
    # synchronize_main interroge désormais _modified_code_paths (code seul).
    monkeypatch.setattr(
        module, "_modified_code_paths",
        lambda _root: (["tools/example.py"] if dirty else []),
    )
    monkeypatch.setattr(module, "_tracked_files_changed", lambda _root: dirty)
    return calls


def test_clean_local_main_fetches_then_fast_forwards_without_reset(monkeypatch, tmp_path):
    module = _module()
    root = tmp_path.resolve()
    calls = _stub_main(monkeypatch, module, root, local_head="a" * 40)     # HEAD en retard
    assert module.synchronize_main(root) == "b" * 40
    assert calls.index(("fetch", "--no-tags", "origin", "main")) < calls.index(("ADOPTION_SANS_BALAYAGE",))
    assert not any(args[0] == "merge" for args in calls)                  # jamais l'index entier
    assert not any("reset" in args or "rebase" in args or "stash" in args for args in calls)


def test_main_deja_a_jour_ne_lance_AUCUNE_fusion(monkeypatch, tmp_path):
    """Le raccourci mesuré du 13/11 : HEAD == origin/main => on vérifie, on ne touche pas l'index.

    `rev-parse` ne lit pas l'index ; `merge --ff-only`, si. Sur ce dépôt, la fusion à vide coûtait
    des dizaines de secondes et entrait en concurrence disque avec les collecteurs. Ce test
    empêche qu'elle revienne — et vérifie que le contrôle d'identité, lui, a toujours lieu.
    """
    module = _module()
    root = tmp_path.resolve()
    calls = _stub_main(monkeypatch, module, root)                           # déjà à jour
    assert module.synchronize_main(root) == "b" * 40
    assert ("fetch", "--no-tags", "origin", "main") in calls, "on verifie toujours le distant"
    assert not any(args[0] == "merge" for args in calls)
    assert ("rev-parse", "refs/remotes/origin/main") in calls


def test_dirty_tracked_files_abort_before_fetch(monkeypatch, tmp_path):
    module = _module()
    calls = _stub_main(monkeypatch, module, tmp_path.resolve(), dirty=True)
    with pytest.raises(module.SyncError, match="local CODE files were modified"):
        module.synchronize_main(tmp_path)
    assert not any(command[0] == "fetch" for command in calls)


def test_stat_only_false_dirty_does_not_abort_before_fetch(monkeypatch, tmp_path):
    """Large Windows checkouts can report `.M` although both diffs are clean."""
    module = _module()
    root = tmp_path.resolve()
    calls = _stub_main(monkeypatch, module, root, dirty=True)
    # Le contrôle de contenu (code seul) est propre malgré un stat `.M`.
    monkeypatch.setattr(module, "_modified_code_paths", lambda _root: [])
    monkeypatch.setattr(module, "_tracked_files_changed", lambda _root: False)

    assert module.synchronize_main(root) == "b" * 40
    assert ("fetch", "--no-tags", "origin", "main") in calls


def test_foreign_origin_refused_even_when_branch_is_main(monkeypatch, tmp_path):
    module = _module()
    calls = _stub_main(
        monkeypatch, module, tmp_path.resolve(),
        origin="https://github.com/attacker/fork.git"
    )
    with pytest.raises(module.SyncError, match="origin"):
        module.synchronize_main(tmp_path)
    assert not any(command[0] == "fetch" for command in calls)


def test_skip_update_keeps_head_and_avoids_network(monkeypatch, tmp_path):
    module = _module()
    calls = _stub_main(monkeypatch, module, tmp_path.resolve(), dirty=True)
    assert module.synchronize_main(tmp_path, update=False) == "b" * 40
    assert not any(command[0] in {"fetch", "merge"} for command in calls)


def test_non_fast_forward_fails_without_altering_local_history(monkeypatch, tmp_path):
    module = _module()
    # HEAD en retard : sans cela la fusion n'est plus tentée (raccourci du 13/11) et ce test,
    # qui vérifie le refus d'une avance non rapide, ne vérifiait plus rien.
    calls = _stub_main(monkeypatch, module, tmp_path.resolve(), local_head="a" * 40)
    def refus(_root):
        raise module.SyncError("adoption de GitHub main refusee (code 2) : historique divergent")

    monkeypatch.setattr(module, "_adopter_github_main", refus)
    with pytest.raises(module.SyncError, match="refusee"):
        module.synchronize_main(tmp_path)
    assert not any("reset" in args or "rebase" in args for args in calls)


def test_restore_delegates_to_existing_engine_and_propagates_failure(monkeypatch, tmp_path):
    module = _module()
    calls = []
    monkeypatch.setenv("GH_TOKEN", "token-for-test")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=3)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert module.restore_published(tmp_path, snapshot=True) == 3
    assert len(calls) == 1
    command, kwargs = calls[0]
    assert "--replay-ready" in command
    assert "--everything" not in command
    assert "--clone-root" not in command  # Legacy LFS reuse is disabled.
    assert "--recover-verifiable" in command
    assert "--prune-unselected-cache" not in command
    assert "--materialize-available-local-snapshot" not in command
    assert "--preflight-only" not in command
    assert kwargs["cwd"] == tmp_path.resolve()
    assert kwargs["env"]["GIT_LFS_SKIP_SMUDGE"] == "1"
    assert kwargs["env"]["GH_TOKEN"] == "token-for-test"

    calls.clear()
    assert module.restore_published(tmp_path, copy_vault_only=True) == 3
    command, _kwargs = calls[0]
    assert "--copy-vault-only" in command


def test_cache_prune_only_passes_zero_byte_budget_to_existing_engine(
    monkeypatch, tmp_path,
):
    module = _module()
    monkeypatch.setenv("GH_TOKEN", "token-for-test")
    commands = []
    def fake_run(command, **_kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert module.restore_published(tmp_path, prune_only=True) == 0
    assert len(commands) == 1
    command = commands[0]
    assert "--replay-ready" in command
    assert "--prune-cache-only" in command
    assert command[command.index("--max-download-gib") + 1] == "0"
    assert "--preflight-only" not in command


def test_prune_only_does_not_claim_restoration_or_start_payload_download(
    monkeypatch, tmp_path,
):
    module = _module()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py"))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_kw: "a" * 40)
    called = []
    def fake_restore(*_a, **kwargs):
        called.append(kwargs)
        return 0
    monkeypatch.setattr(module, "restore_published", fake_restore)
    assert module.main(["--prune-cache-only", "--skip-update"]) == 0
    assert called[0]["prune_only"] is True
    assert called[0]["preflight"] is False
    assert called[0]["max_download_gib"] is None
    assert not (tmp_path / "runtime" / "recovery" / "full" / "SYNC_REPORT.json").exists()


def test_preflight_never_downloads_and_avoids_snapshot_mutation(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setenv("GH_TOKEN", "token-for-test")
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=3)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert module.restore_published(tmp_path, preflight=True) == 3
    assert len(commands) == 1
    assert "--preflight-only" in commands[0]
    assert "--prune-unselected-cache" not in commands[0]
    assert "--materialize-available-local-snapshot" not in commands[0]


def test_root_entrypoints_are_reusable_in_existing_checkout():
    windows = (ROOT / "ALINA_SYNC_COMPLETE.cmd").read_text(encoding="utf-8")
    unix = (ROOT / "ALINA_SYNC_COMPLETE.sh").read_text(encoding="utf-8")
    assert 'set "UNIFIED=%ALINA_ROOT%POUSSER-GITHUB.cmd"' in windows
    assert "DEFAULT_SAFE_ARGS=--download-safe --all-safe --unpack-safe" in windows
    assert "[ACTION MANUELLE] Lancez Certificateur Coffre Fort.cmd" in windows
    assert "seul un nouveau recu confirme la certification" in windows
    assert "Le certificateur ne sera pas demarre automatiquement." in windows
    assert "ALINA_SYNC_COMPLETE.cmd --unpack-safe" in windows
    active_lines = [line.strip().lower() for line in windows.splitlines()
                    if line.strip() and not line.strip().lower().startswith("rem")]
    assert not any(line.startswith("call ") and "certificateur" in line for line in active_lines)
    assert 'call "%UNIFIED%" --shards-only --preflight-only --skip-update' not in windows
    assert "EnableDelayedExpansion" in windows
    assert "for /f \"delims=\" %%R in (\"!RC!\")" in windows
    assert 'exec python3 -m tools.sync_complete_clone "$@"' in unix   # forme du commit 04e7b46 (imports deterministes)
    assert "GIT_LFS_SKIP_SMUDGE=1" in unix


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("options,sync_rc,manual_notice,unpack_notice", [
    ([], 0, True, False),
    (["--download-safe"], 0, True, True),
    (["--download-safe", "--unpack-safe"], 0, True, False),
    (["--preflight-only"], 0, False, False),
    # Even after a partial primary-sync failure, successful secondary data lanes may have
    # written new local files; the operator must be told to run the certifier manually.
    (["--download-safe"], 2, True, True),
])
def test_alinasync_indique_le_certificateur_manuel_sans_le_lancer(
    tmp_path, options, sync_rc, manual_notice, unpack_notice,
):
    launcher = ROOT / "ALINA_SYNC_COMPLETE.cmd"
    shutil.copy2(launcher, tmp_path / launcher.name)
    tools = tmp_path / "tools"
    tools.mkdir()
    (tmp_path / "runtime" / "logs" / "launchers").mkdir(parents=True)
    for name in ("launcher_lifecycle.cmd", "launcher_log.cmd"):
        (tools / name).write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")

    stub = """import os
import sys
from pathlib import Path
name = Path(sys.argv[0]).name
with Path(os.environ['FAKE_ALINA_CALLS']).open('a', encoding='utf-8') as calls:
    calls.write(name + '\\n')
if name == 'sync_complete_clone.py':
    raise SystemExit(int(os.environ['FAKE_ALINA_SYNC_RC']))
"""
    scripts = (
        "sync_complete_clone.py", "telecharger_fills_lanes_github.py",
        "telecharger_fills_ws_lanes_github.py", "telecharger_l2_lanes_github.py",
        "telecharger_explorer_github.py", "telecharger_lanes_certifiees_github.py",
        "reconcilier_sources.py", "enrichir_fills.py", "copy_vault_safe_bridge.py",
    )
    for name in scripts:
        (tools / name).write_text(stub, encoding="utf-8")

    calls = tmp_path / "calls.txt"
    env = {
        **os.environ,
        "HYPERSMART_PUSH_NO_PAUSE": "1",
        "FAKE_ALINA_SYNC_RC": str(sync_rc),
        "FAKE_ALINA_CALLS": str(calls),
        "PATH": os.pathsep.join((
            str(Path(sys.executable).parent),
            str(Path(os.environ["SYSTEMROOT"]) / "System32"),
            os.environ.get("PATH", ""),
        )),
    }
    result = subprocess.run(
        ["cmd", "/c", str(tmp_path / launcher.name), *options],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )

    assert result.returncode == sync_rc, result.stdout[-1200:]
    assert ("[ACTION MANUELLE]" in result.stdout) is manual_notice
    assert ("--unpack-safe avant le certificateur" in result.stdout) is unpack_notice
    called = calls.read_text(encoding="utf-8").splitlines()
    assert "sync_complete_clone.py" in called
    assert not any("certificateur" in name.lower() or "sceller_coffre_local" in name for name in called)


def test_disaster_recovery_commands_explicitly_opt_in_to_complete_safe_download():
    guide = (ROOT / "docs" / "DISASTER_RECOVERY.md").read_text(encoding="utf-8")
    required = "--download-safe --max-download-gib 256"
    assert required in guide
    assert "ALINA_SYNC_COMPLETE.cmd --download-safe --max-download-gib 256" in guide
    assert "bash ALINA_SYNC_COMPLETE.sh --download-safe --max-download-gib 256" in guide
    assert "sans argument lance la restauration SAFE complète" in guide


def test_restore_docs_define_replay_ready_decompression_without_terabyte_duplication():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "DISASTER_RECOVERY.md").read_text(encoding="utf-8")
    for text in (readme, guide):
        assert "décompresse les conteneurs ZIP" in text
        assert "`.jsonl.gz`" in text
        assert "gzip en streaming" in text
    assert "2,38 To" in readme


def test_no_argument_sync_is_preflight_only_and_does_not_download(
    monkeypatch, tmp_path,
):
    module = _module()
    monkeypatch.setattr(
        module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py")
    )
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "a" * 40)
    captured = {}

    class StopAfterDispatch(RuntimeError):
        pass

    def capture_restore(*_args, **kwargs):
        captured.update(kwargs)
        raise StopAfterDispatch

    monkeypatch.setattr(module, "restore_published", capture_restore)
    with pytest.raises(StopAfterDispatch):
        module.main([])

    assert captured["preflight"] is True
    assert captured["prune_only"] is False
    assert captured["max_download_gib"] is None


def test_explicit_safe_download_has_bounded_default_and_never_prunes(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py"))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_kw: "a" * 40)
    captured = {}

    class StopAfterDispatch(RuntimeError):
        pass

    def capture_restore(*_args, **kwargs):
        captured.update(kwargs)
        raise StopAfterDispatch

    monkeypatch.setattr(module, "restore_published", capture_restore)
    with pytest.raises(StopAfterDispatch):
        module.main(["--download-safe"])
    assert captured["preflight"] is False
    assert captured["prune_only"] is False
    assert captured["max_download_gib"] == 8


def test_successful_sync_writes_valid_sha_bound_checkpoint(monkeypatch, tmp_path):
    import tools.unpack_verified_safe as unpacker

    module = _module()
    mock_script = tmp_path / "tools" / "sync_complete_clone.py"
    monkeypatch.setattr(module, "__file__", str(mock_script))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "a" * 40)
    report_dir = tmp_path / "runtime" / "recovery" / "full"
    report_dir.mkdir(parents=True)
    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text('{"shards":[]}', encoding="utf-8")
    catalog_sha = hashlib.sha256(catalog.read_bytes()).hexdigest()
    (report_dir / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": module.REPOSITORY,
        "source_inventory_sha256": "c" * 64,
        "catalog_verification": {"source_index_sha256": catalog_sha},
        "classification": {
            "expected_usable_shards": 1,
        "usable_shards": 1,
            "expected_usable_bytes": 1,
        "usable_bytes": 1,
            "materialization_complete": True,
            "failures": [],
            "safe_shard_database": str(report_dir / "SAFE_SHARDS.sqlite3"),
            "registry_reused_shards": 7,
            "registry_recorded_shards": 3,
        },
    }), encoding="utf-8")
    def fresh_restore(*_a, **_k):
        report = report_dir / "RESTORE_REPORT.json"
        report.write_text(report.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        return 0
    monkeypatch.setattr(module, "restore_published", fresh_restore)

    mismatch_unpack_count = False

    def fake_unpack(destination, *, catalog_sha256, catalog_path):
        restore_sha = hashlib.sha256((destination / "RESTORE_REPORT.json").read_bytes()).hexdigest()
        count = 2 if mismatch_unpack_count else 1
        result = {
            "schema": "alina.safe_unpack_report.v1",
            "status": "SAFE_UNPACK_COMPLETE", "mode": "FULL_JSONL",
            "catalog_index_sha256": catalog_sha256,
            "restore_report_sha256": restore_sha,
            "selection_scope": "ALL_SAFE_REPLAYABLE",
            "unpack_scope": "ALL_SAFE_REPLAYABLE",
            "certified_shards": count,
            "unpack_scope_shards": count,
            "unpacked_shards": count,
            "streamable_shards": count,
            "physical_jsonl_available": True,
            "streamable_gzip_available": True,
            "replay_read_mode": "JSONL",
        }
        (destination / "UNPACK_REPORT.json").write_text(json.dumps(result), encoding="utf-8")
        return result

    monkeypatch.setattr(unpacker, "expand_safe_corpus", fake_unpack)
    assert module.main(["--download-safe", "--unpack-safe"]) == 0
    path = tmp_path / "runtime" / "recovery" / "full" / "SYNC_REPORT.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["git_head"] == "a" * 40
    assert result["status"] == "REPLAY_READY_COMPLETE"
    assert result["restore_exit_code"] == 0
    assert result["restore_report"] == "RESTORE_REPORT.json"
    assert result["restore_report_sha256"] == hashlib.sha256(
        (report_dir / "RESTORE_REPORT.json").read_bytes()
    ).hexdigest()
    assert result["unpack_report_sha256"] == hashlib.sha256(
        (report_dir / "UNPACK_REPORT.json").read_bytes()
    ).hexdigest()
    assert result["unpack_certified"] is True
    assert result["source_inventory_sha256"] == "c" * 64
    assert result["catalog_index_sha256"] == catalog_sha
    assert result["safe_shard_database"] == "SAFE_SHARDS.sqlite3"
    assert result["safe_replayable_shards"] == 1
    assert result["safe_backtestable_shards"] == 1
    assert result["registry_reused_shards"] == 7
    assert result["registry_recorded_shards"] == 3

    mismatch_unpack_count = True
    assert module.main(["--download-safe", "--unpack-safe"]) == 3
    rejected = json.loads(path.read_text(encoding="utf-8"))
    assert rejected["status"] == "RESTORE_INCOMPLETE"
    assert rejected["unpack_certified"] is False
    assert rejected["unpack_report"] is None
    assert "do not match the SHA-bound SAFE restore" in rejected["report_validation_error"]


def test_unpack_contract_distinguishes_seal_from_physical_jsonl():
    module = _module()

    seal_only = module._unpack_report_contract({
        "schema": "alina.safe_unpack_report.v1",
        "status": "SAFE_SEAL_CERTIFICATION_COMPLETE",
        "mode": "SEAL_ONLY",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_scope": "COPY_VAULT_ONLY",
        "certified_shards": 100,
        "unpack_scope_shards": 5,
        "unpacked_shards": 0,
        "streamable_shards": 5,
        "physical_jsonl_available": False,
        "streamable_gzip_available": True,
        "replay_read_mode": "GZIP_STREAM",
    })
    assert seal_only["unpack_certified"] is True
    assert seal_only["unpack_complete"] is False
    assert seal_only["unpack_scope_complete"] is False
    assert seal_only["unpack_unpacked_shards"] == 0
    assert seal_only["unpack_streamable_shards"] == 5
    assert seal_only["unpack_physical_jsonl_available"] is False
    assert seal_only["unpack_streamable_gzip_available"] is True
    assert seal_only["unpack_read_mode"] == "GZIP_STREAM"

    full = module._unpack_report_contract({
        "schema": "alina.safe_unpack_report.v1",
        "status": "SAFE_UNPACK_COMPLETE",
        "mode": "FULL_JSONL",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_scope": "ALL_SAFE_REPLAYABLE",
        "certified_shards": 3,
        "unpack_scope_shards": 3,
        "unpacked_shards": 3,
        "streamable_shards": 3,
        "physical_jsonl_available": True,
        "streamable_gzip_available": True,
        "replay_read_mode": "JSONL",
    })
    assert full["unpack_certified"] is True
    assert full["unpack_complete"] is True
    assert full["unpack_scope_complete"] is True
    assert full["unpack_physical_jsonl_available"] is True


def test_unpack_contract_reports_active_scope_without_claiming_full_corpus_materialization():
    contract = _module()._unpack_report_contract({
        "schema": "alina.safe_unpack_report.v1",
        "status": "SAFE_UNPACK_COMPLETE",
        "mode": "FULL_JSONL",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_scope": "COPY_VAULT_ONLY",
        "certified_shards": 1_792_577,
        "unpack_scope_shards": 15_456,
        "unpacked_shards": 15_456,
        "streamable_shards": 15_456,
        "physical_jsonl_available": True,
        "streamable_gzip_available": True,
        "replay_read_mode": "JSONL",
    })

    assert contract["unpack_certified"] is True
    assert contract["unpack_scope_complete"] is True
    assert contract["unpack_complete"] is False


def test_unpack_contract_rejects_physically_complete_flag_with_missing_shards():
    contract = _module()._unpack_report_contract({
        "status": "SAFE_UNPACK_COMPLETE",
        "mode": "FULL_JSONL",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_scope": "ALL_SAFE_REPLAYABLE",
        "certified_shards": 10,
        "unpack_scope_shards": 10,
        "unpacked_shards": 9,
        "streamable_shards": 10,
        "physical_jsonl_available": True,
        "streamable_gzip_available": True,
        "replay_read_mode": "JSONL",
    })

    assert contract["unpack_certified"] is False
    assert contract["unpack_scope_complete"] is False
    assert contract["unpack_complete"] is False


def test_unpack_contract_rejects_in_progress_report():
    module = _module()
    report = module._unpack_report_contract({
        "status": "UNPACK_IN_PROGRESS_NOT_CERTIFIED",
        "physical_jsonl_available": False,
        "streamable_gzip_available": False,
    })
    assert report["unpack_certified"] is False
    assert report["unpack_complete"] is False


def test_unpack_contract_rejects_missing_or_unknown_schema():
    module = _module()
    report = {
        "status": "SAFE_SEAL_CERTIFICATION_COMPLETE",
        "mode": "SEAL_ONLY",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "unpack_scope": "ALL_SAFE_REPLAYABLE",
        "certified_shards": 1,
        "unpack_scope_shards": 1,
        "unpacked_shards": 0,
        "streamable_shards": 1,
        "physical_jsonl_available": False,
        "streamable_gzip_available": True,
        "replay_read_mode": "GZIP_STREAM",
    }
    assert module._unpack_report_contract(report)["unpack_certified"] is False
    report["schema"] = "alina.safe_unpack_report.v0"
    assert module._unpack_report_contract(report)["unpack_certified"] is False


@pytest.mark.parametrize(
    "report",
    [
        {
            "status": "SAFE_SEAL_CERTIFICATION_COMPLETE",
            "mode": "SEAL_ONLY",
            "physical_jsonl_available": True,
            "streamable_gzip_available": True,
            "replay_read_mode": "GZIP_STREAM",
        },
        {
            "status": "SAFE_UNPACK_COMPLETE",
            "mode": "FULL_JSONL",
            "physical_jsonl_available": True,
            "streamable_gzip_available": True,
            "replay_read_mode": "GZIP_STREAM",
        },
    ],
)
def test_unpack_contract_rejects_inconsistent_certification(report):
    module = _module()
    contract = module._unpack_report_contract(report)
    assert contract["unpack_certified"] is False
    assert contract["unpack_complete"] is False


@pytest.mark.parametrize(
    "report",
    [
        {
            "status": "SAFE_UNPACK_COMPLETE",
            "physical_jsonl_available": True,
            "streamable_gzip_available": True,
            "replay_read_mode": "JSONL",
        },
        {
            "status": "SAFE_UNPACK_COMPLETE",
            "mode": "SEAL_ONLY",
            "physical_jsonl_available": True,
            "streamable_gzip_available": True,
            "replay_read_mode": "JSONL",
        },
        {
            "status": "SAFE_SEAL_CERTIFICATION_COMPLETE",
            "mode": "FULL_JSONL",
            "physical_jsonl_available": False,
            "streamable_gzip_available": True,
            "replay_read_mode": "GZIP_STREAM",
        },
    ],
)
def test_unpack_contract_requires_explicit_matching_mode(report):
    contract = _module()._unpack_report_contract(report)
    assert contract["unpack_certified"] is False
    assert contract["unpack_complete"] is False


def test_complete_status_is_rejected_without_exact_safe_materialization(tmp_path):
    module = _module()
    report = tmp_path / "RESTORE_REPORT.json"
    report.write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": module.REPOSITORY,
        "source_inventory_sha256": "d" * 64,
        "catalog_verification": {
            "source_index_sha256": "e" * 64,
            "safe_catalog_shards": 2,
        },
        "classification": {
            "expected_usable_shards": 2,
            "usable_shards": 1,
            "expected_usable_bytes": 20,
            "usable_bytes": 10,
            "materialization_complete": False,
            "failures": [],
        },
    }), encoding="utf-8")

    status, _inventory, error = module._read_restore_status(
        report, expected_catalog_sha256="e" * 64,
    )

    assert status == "RESTORE_INCOMPLETE"
    assert error == "restore report has no exact SAFE materialization parity"


def test_incomplete_restore_never_advertises_replayable_registry_rows(tmp_path):
    module = _module()
    report = tmp_path / "RESTORE_REPORT.json"
    report.write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": module.REPOSITORY,
        "source_inventory_sha256": "c" * 64,
        "catalog_verification": {
            "source_index_sha256": "a" * 64, "safe_catalog_shards": 9,
        },
        "classification": {
            "expected_usable_shards": 99,
            "usable_shards": 99,
            "expected_usable_bytes": 990,
            "usable_bytes": 990,
            "materialization_complete": False,
            "failures": [{"error": "MISSING_SHARD"}],
            "safe_shard_database": str(tmp_path / "SAFE_SHARDS.sqlite3"),
            "registry_reused_shards": 98,
        },
    }), encoding="utf-8")

    summary = module._read_safe_shard_summary(report)

    assert summary["safe_replayable_shards"] == 0
    assert summary["safe_backtestable_shards"] == 0
    assert summary["safe_shard_database"] is None


def test_safe_summary_does_not_present_generic_safe_as_l2_continuity(tmp_path):
    module = _module()
    report = tmp_path / "RESTORE_REPORT.json"
    report.write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": module.REPOSITORY,
        "source_inventory_sha256": "c" * 64,
        "catalog_verification": {
            "source_index_sha256": "a" * 64, "safe_catalog_shards": 9,
        },
        "classification": {
            "expected_usable_shards": 9, "usable_shards": 9,
            "expected_usable_bytes": 90, "usable_bytes": 90,
            "materialization_complete": True,
            "failures": [],
            "safe_shard_database": str(tmp_path / "SAFE_SHARDS.sqlite3"),
        },
    }), encoding="utf-8")

    summary = module._read_safe_shard_summary(
        report, expected_catalog_sha256="a" * 64,
    )

    assert summary["safe_replayable_shards"] == 9
    assert summary["l2_certification_status"] == "NOT_AVAILABLE"
    assert summary["l2_snapshot_backtestable_shards"] == 0
    assert summary["l2_continuous_replayable_shards"] == 0
    assert summary["l2_reanchored_segment_assets"] == 0


def test_safe_summary_rejects_restore_receipt_for_previous_catalog(tmp_path):
    module = _module()
    report = tmp_path / "RESTORE_REPORT.json"
    report.write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": module.REPOSITORY,
        "source_inventory_sha256": "c" * 64,
        "catalog_verification": {
            "source_index_sha256": "a" * 64, "safe_catalog_shards": 9,
        },
        "classification": {
            "expected_usable_shards": 9,
            "usable_shards": 9,
            "expected_usable_bytes": 90,
            "usable_bytes": 90,
            "materialization_complete": True,
            "failures": [],
        },
    }), encoding="utf-8")

    summary = module._read_safe_shard_summary(
        report, expected_catalog_sha256="b" * 64,
    )

    assert summary["safe_replayable_shards"] == 0
    assert summary["safe_backtestable_shards"] == 0
    assert summary["safe_shard_database"] is None


def test_safe_summary_requires_a_complete_canonical_restore_receipt(tmp_path):
    module = _module()
    report = tmp_path / "RESTORE_REPORT.json"
    report.write_text(json.dumps({
        "status": "RESTORE_INCOMPLETE",
        "repository": module.REPOSITORY,
        "catalog_verification": {"source_index_sha256": "a" * 64},
        "classification": {
            "expected_usable_shards": 9,
            "usable_shards": 9,
            "expected_usable_bytes": 90,
            "usable_bytes": 90,
            "materialization_complete": True,
            "failures": [],
        },
    }), encoding="utf-8")

    summary = module._read_safe_shard_summary(
        report, expected_catalog_sha256="a" * 64,
    )

    assert summary["safe_replayable_shards"] == 0
    assert summary["safe_backtestable_shards"] == 0


def test_safe_summary_reads_only_complete_catalog_bound_l2_admission(tmp_path):
    module = _module()
    digest = "a" * 64
    database = tmp_path / "SAFE_SHARDS.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE l2_certification_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO l2_certification_meta(key, value) VALUES (?, ?)",
            [
                ("run_status", "COMPLETE"),
                ("active_catalog_sha256", digest),
                ("catalog_indexed_shards", "3"),
                ("catalog_audited_shards", "3"),
                ("catalog_not_downloaded_locally", "0"),
                ("catalog_limit_applied", "false"),
                ("catalog_scope_complete", "true"),
            ],
        )
        connection.execute("""
            CREATE TABLE l2_certifications(
                dataset_id TEXT, catalog_sha256 TEXT, status TEXT,
                snapshot_backtestable INTEGER, continuous_replayable INTEGER
            )
        """)
        connection.executemany(
            "INSERT INTO l2_certifications VALUES (?, ?, ?, ?, ?)",
            [
                ("snapshot", digest, "SNAPSHOT_OBSERVATIONS_ONLY", 1, 0),
                ("continuous", digest, "CONTINUOUS_L2", 1, 1),
                ("blocked", digest, "BLOCKED", 0, 0),
            ],
        )
        connection.execute("""
            CREATE TABLE l2_reanchored_segment_assets(
                source_dataset_id TEXT, catalog_sha256 TEXT
            )
        """)
        connection.execute(
            "INSERT INTO l2_reanchored_segment_assets VALUES (?, ?)",
            ("repaired", digest),
        )
    report = tmp_path / "RESTORE_REPORT.json"
    report.write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE",
        "repository": module.REPOSITORY,
        "source_inventory_sha256": "c" * 64,
        "catalog_verification": {
            "source_index_sha256": digest, "safe_catalog_shards": 3,
        },
        "classification": {
            "expected_usable_shards": 3, "usable_shards": 3,
            "expected_usable_bytes": 30, "usable_bytes": 30,
            "materialization_complete": True,
            "failures": [], "safe_shard_database": str(database),
        },
    }), encoding="utf-8")

    summary = module._read_safe_shard_summary(
        report, expected_catalog_sha256=digest,
    )

    assert summary["l2_certification_status"] == "COMPLETE"
    assert summary["l2_snapshot_backtestable_shards"] == 2
    assert summary["l2_continuous_replayable_shards"] == 1
    assert summary["l2_blocked_shards"] == 1
    assert summary["l2_reanchored_segment_assets"] == 1
    assert summary["l2_catalog_sha256"] == digest
    assert summary["l2_indexed_shards"] == 3
    assert summary["l2_audited_shards"] == 3
    assert summary["l2_scope_complete"] is True

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE l2_certification_meta SET value='PARTIAL_LOCAL' "
            "WHERE key='run_status'"
        )
        connection.execute(
            "UPDATE l2_certification_meta SET value='2' "
            "WHERE key='catalog_audited_shards'"
        )
        connection.execute(
            "UPDATE l2_certification_meta SET value='1' "
            "WHERE key='catalog_not_downloaded_locally'"
        )
        connection.execute(
            "UPDATE l2_certification_meta SET value='false' "
            "WHERE key='catalog_scope_complete'"
        )
    partial = module._read_safe_shard_summary(
        report, expected_catalog_sha256=digest,
    )
    assert partial["l2_certification_status"] == "PARTIAL_LOCAL"
    assert partial["l2_scope_complete"] is False
    assert partial["l2_indexed_shards"] == 3
    assert partial["l2_audited_shards"] == 2
    assert partial["l2_not_downloaded_locally"] == 1
    assert partial["l2_continuous_replayable_shards"] == 0

    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE l2_certification_meta SET value='COMPLETE' "
            "WHERE key='run_status'"
        )
        connection.executemany(
            "DELETE FROM l2_certification_meta WHERE key=?",
            [
                ("catalog_indexed_shards",),
                ("catalog_audited_shards",),
                ("catalog_not_downloaded_locally",),
                ("catalog_limit_applied",),
                ("catalog_scope_complete",),
            ],
        )
    legacy = module._read_safe_shard_summary(
        report, expected_catalog_sha256=digest,
    )
    assert legacy["l2_certification_status"] == "STALE_OR_INCOMPLETE"
    assert legacy["l2_scope_complete"] is False
    assert legacy["l2_continuous_replayable_shards"] == 0


def test_github_restore_workflow_runs_real_full_worktree_clone_contract():
    workflow = (ROOT / ".github" / "workflows" /
                "alina-restore-safe-regression.yml").read_text(encoding="utf-8")
    assert "fresh-clone-contract:" in workflow
    # The hosted job must clone the ref that produced the run.  Requiring the
    # literal ``main`` branch here would make feature-branch exact-SHA runs
    # silently test a different checkout and invalidate their receipts.
    assert 'git clone --no-checkout --branch "$GITHUB_REF_NAME" --single-branch' in workflow
    assert 'git checkout -B "$GITHUB_REF_NAME" "$GITHUB_SHA"' in workflow
    assert 'test "$(git branch --show-current)" = "$GITHUB_REF_NAME"' in workflow
    assert 'git cat-file -e "${GITHUB_SHA}^{commit}"' in workflow
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in workflow
    assert "git fsck --full" in workflow
    assert "ALINA_SYNC_COMPLETE.sh --skip-update --catalog-budget" in workflow


def test_zero_restore_exit_without_complete_report_fails_closed(monkeypatch, tmp_path):
    module = _module()
    mock_script = tmp_path / "tools" / "sync_complete_clone.py"
    monkeypatch.setattr(module, "__file__", str(mock_script))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "d" * 40)
    monkeypatch.setattr(module, "restore_published", lambda *_a, **_k: 0)
    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text('{"shards":[]}', encoding="utf-8")

    assert module.main(["--download-safe"]) == 2
    checkpoint = json.loads(
        (tmp_path / "runtime" / "recovery" / "full" / "SYNC_REPORT.json")
        .read_text(encoding="utf-8")
    )
    assert checkpoint["status"] == "RESTORE_INCOMPLETE"
    assert checkpoint["restore_exit_code"] == 0


def test_failed_restore_cannot_write_successful_sync_checkpoint(monkeypatch, tmp_path):
    module = _module()
    mock_script = tmp_path / "tools" / "sync_complete_clone.py"
    monkeypatch.setattr(module, "__file__", str(mock_script))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "b" * 40)
    monkeypatch.setattr(module, "restore_published", lambda *_a, **_k: 3)
    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text('{"shards":[]}', encoding="utf-8")
    assert module.main(["--preflight-only"]) == 3
    path = tmp_path / "runtime" / "recovery" / "full" / "SYNC_REPORT.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["git_head"] == "b" * 40
    assert result["status"] == "RESTORE_INCOMPLETE"
    assert result["restore_exit_code"] == 3
    assert result["restore_report"] == "RESTORE_PREFLIGHT.json"


def test_lfs_filters_disabled_in_attributes():
    text = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert not any(
        "filter=lfs" in line and not line.lstrip().startswith("#")
        for line in text.splitlines()
    )



def test_windows_checkout_preserves_byte_exact_replay_catalog(tmp_path):
    # Git core.autocrlf=true adds a CR byte per JSON partition on Windows
    # unless checkout attributes explicitly preserve its canonical LF bytes.
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    active = {
        line.strip() for line in attributes.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert {
        "catalog/DATA_INDEX.json text eol=lf",
        "catalog/DATA_METRICS.json text eol=lf",
        "catalog/data-index-parts/*.json text eol=lf",
        "catalog/campaigns/*.json -text",
        "docs/PRE_RUN_775_SOURCE_LOSS_CLOSURE.md text eol=lf",
        "pyproject.toml text eol=lf",
        "requirements*.txt text eol=lf",
    }.issubset(active)
    # Exercise Git's actual Windows checkout conversion in an isolated fixture.
    # The real catalog is concurrently updated by collectors and may contain
    # staged/unstaged SAFE receipts; tests must never compare those live bytes
    # with the repository index or modify them.
    import subprocess

    checkout = tmp_path / "autocrlf-catalog-checkout"
    checkout.mkdir()
    (checkout / ".gitattributes").write_bytes((ROOT / ".gitattributes").read_bytes())
    fixtures = {
        "catalog/DATA_INDEX.json": b'{"fixture":"index"}\r\n',
        "catalog/DATA_METRICS.json": b'{"fixture":"metrics"}\r\n',
        "catalog/data-index-parts/part-0001.json": b'{"fixture":"partition"}\r\n',
        # Historical campaign blobs may intentionally preserve CRLF because
        # this pattern is -text; exact bytes must survive checkout as-is.
        "catalog/campaigns/market-e8-fixture-v7.json": b'{"fixture":"campaign"}\r\n',
        "docs/PRE_RUN_775_SOURCE_LOSS_CLOSURE.md": b"fixture\r\n",
        "pyproject.toml": b"[tool.fixture]\r\nvalue = true\r\n",
        "requirements-fixture.txt": b"fixture==1.0\r\n",
    }
    for relative, payload in fixtures.items():
        target = checkout / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)

    def git(*args: str) -> bytes:
        return subprocess.run(
            ["git", *args], cwd=checkout, capture_output=True, check=True,
        ).stdout

    git("init", "--quiet")
    git("config", "core.autocrlf", "true")
    git("config", "user.name", "Alina line-ending fixture")
    git("config", "user.email", "alina-line-ending@example.invalid")
    git("add", "--", ".gitattributes", *fixtures)
    git("commit", "--quiet", "-m", "byte-exact checkout fixture")

    expected = {
        relative: git("cat-file", "blob", f"HEAD:{relative}")
        for relative in fixtures
    }
    for relative in fixtures:
        (checkout / relative).unlink()
    git("checkout-index", "--force", "--", *fixtures)

    for relative, canonical_blob in expected.items():
        assert (checkout / relative).read_bytes() == canonical_blob, relative
    for relative in (
        "catalog/DATA_INDEX.json",
        "catalog/DATA_METRICS.json",
        "catalog/data-index-parts/part-0001.json",
        "docs/PRE_RUN_775_SOURCE_LOSS_CLOSURE.md",
        "pyproject.toml",
        "requirements-fixture.txt",
    ):
        assert b"\r" not in expected[relative], relative
    assert b"\r\n" in expected["catalog/campaigns/market-e8-fixture-v7.json"]


def test_git_checkout_autocrlf_true_preserves_manifest_bound_source_bytes(tmp_path):
    import subprocess

    relative = Path("docs/PRE_RUN_775_SOURCE_LOSS_CLOSURE.md")
    expected = (ROOT / relative).read_bytes()
    manifest = json.loads(
        (ROOT / "docs" / "PRE_RUN_775_CANONICAL_STATUS.json").read_text(
            encoding="utf-8"
        )
    )
    expected_sha = manifest["thematic_requirements_sha256"]
    assert hashlib.sha256(expected).hexdigest() == expected_sha

    checkout = tmp_path / "autocrlf-checkout"
    checkout.mkdir()
    (checkout / ".gitattributes").write_bytes((ROOT / ".gitattributes").read_bytes())
    target = checkout / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(expected)

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=checkout, check=True, capture_output=True)

    git("init", "--quiet")
    git("config", "core.autocrlf", "true")
    git("config", "user.name", "Copy-Vault line-ending test")
    git("config", "user.email", "copy-vault-line-endings@example.invalid")
    git("add", "--", ".gitattributes", relative.as_posix())
    git("commit", "--quiet", "-m", "canonical LF fixture")

    target.unlink()
    git("checkout", "HEAD", "--", relative.as_posix())

    restored = target.read_bytes()
    assert restored == expected
    assert hashlib.sha256(restored).hexdigest() == expected_sha


def test_recovery_contract_sparse_checkout_includes_replay_catalog_metadata():
    import yaml

    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "recovery-contract.yml").read_text(
            encoding="utf-8"
        )
    )
    checkout = next(
        step
        for step in workflow["jobs"]["verify"]["steps"]
        if step.get("uses", "").startswith("actions/checkout@")
    )
    sparse_paths = {
        line.strip()
        for line in checkout["with"]["sparse-checkout"].splitlines()
        if line.strip()
    }

    assert "catalog/campaigns" in sparse_paths


def _write_catalog_budget_fixture(tmp_path, rows):
    index = tmp_path / "catalog" / "DATA_INDEX.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"schema": "alina.index.v1", "shards": rows}), encoding="utf-8")
    metrics = index.with_name("DATA_METRICS.json")
    metrics.write_text(json.dumps({
        "schema_version": "alina.data_metrics.v4",
        "source_index_sha256": hashlib.sha256(index.read_bytes()).hexdigest(),
        "totals": {"TOTAL_SHARDS": len(rows)},
    }), encoding="utf-8")
    return index, metrics


def test_catalog_budget_deduplicates_shared_release_zip_and_preserves_quarantine(tmp_path):
    module = _module()
    asset = {
        "release_tag": "dataset-release",
        "release_container_asset": "bundle.zip",
        "release_remote_size": 300,
        "release_remote_digest": "sha256:" + "e" * 64,
    }
    rows = [
        {
            "dataset_id": "safe1", "quality_status": "SAFE", "replay_compatible": True,
            "validation_allowed": True, "asset_verified": True,
            "sha256": "a" * 64, "bytes": 20, "release_asset": "safe1.jsonl.gz",
            "venue": "okx", "family": "trades", "event_count": 5,
            "start_ts_ms": 1000, "end_ts_ms": 2000, **asset,
        },
        {
            "dataset_id": "safe2", "quality_status": "SAFE", "replay_compatible": True,
            "validation_allowed": True, "asset_verified": True,
            "sha256": "b" * 64, "bytes": 30, "release_asset": "safe2.jsonl.gz",
            "venue": "okx", "family": "l2book", "event_count": 9,
            "start_ts_ms": 1500, "end_ts_ms": 2500, **asset,
        },
        {
            "dataset_id": "repair", "quality_status": "PARTIAL",
            "replay_compatible": False, "sha256": "c" * 64, "bytes": 40,
            "venue": "okx", "family": "trades", **asset,
        },
        {
            "dataset_id": "reject", "quality_status": "REJECT",
            "replay_compatible": False, "sha256": "d" * 64, "bytes": 90,
            "venue": "gate", "family": "trades",
        },
    ]
    index, metrics = _write_catalog_budget_fixture(tmp_path, rows)
    report = module.calculate_catalog_budget(index, metrics)
    assert report["status"] == "CATALOG_ONLY_NOT_RESTORED"
    assert report["indexed_shards"] == 4
    assert report["replay_selected_shards"] == 2
    assert report["replay_selected_logical_bytes"] == 50
    assert report["replay_selected_release_assets"] == 1
    assert report["replay_selected_release_download_bytes"] == 300
    assert report["safe_by_venue_family"]["okx"] == {
        "trades": {
            "shards": 1, "logical_bytes": 20, "reported_events": 5,
            "event_count_missing_shards": 0, "first_ts_ms": 1000,
            "last_ts_ms": 2000, "time_bounds_missing_shards": 0,
        },
        "l2book": {
            "shards": 1, "logical_bytes": 30, "reported_events": 9,
            "event_count_missing_shards": 0, "first_ts_ms": 1500,
            "last_ts_ms": 2500, "time_bounds_missing_shards": 0,
        },
    }
    assert "NOT continuous" in report["safe_time_bounds_meaning"]
    assert "gate" not in report["safe_by_venue_family"]
    assert report["logical_shard_bytes_all_qualities"] == 180
    assert report["by_quality"]["PARTIAL"] == {"shards": 1, "logical_bytes": 40}
    assert report["by_quality"]["REJECT"] == {"shards": 1, "logical_bytes": 90}
    assert report["historical_release_total_bytes"] is None
    assert report["unselected_assets_proven_unrecoverable"] is False
    assert report["unselected_payloads_deleted"] is False


def test_catalog_budget_copy_vault_scope_excludes_other_safe_families(tmp_path):
    module = _module()
    rows = [
        {
            "dataset_id": "cv", "quality_status": "SAFE", "replay_compatible": True,
            "validation_allowed": True, "asset_verified": True,
            "sha256": "a" * 64, "bytes": 20, "release_asset": "cv.jsonl.gz",
            "venue": "hyperliquid", "family": "copy_vault_fills",
            "event_count": 2, "start_ts_ms": 100, "end_ts_ms": 200,
            "release_tag": "cv-release",
        },
        {
            "dataset_id": "other", "quality_status": "SAFE", "replay_compatible": True,
            "validation_allowed": True, "asset_verified": True,
            "sha256": "b" * 64, "bytes": 50, "release_asset": "other.jsonl.gz",
            "venue": "okx", "family": "trades", "event_count": 5,
            "start_ts_ms": 100, "end_ts_ms": 300,
            "release_tag": "other-release",
        },
    ]
    index, metrics = _write_catalog_budget_fixture(tmp_path, rows)

    report = module.calculate_catalog_budget(index, metrics, copy_vault_only=True)

    assert report["selection_scope"] == "COPY_VAULT_ONLY"
    assert report["selection_families"] == ["copy_vault_fills"]
    assert report["indexed_shards"] == 2
    assert report["replay_selected_shards"] == 1
    assert report["by_family"] == {"copy_vault_fills": {"shards": 1, "logical_bytes": 20}}
    assert "okx" not in report["safe_by_venue_family"]


def test_catalog_budget_rejects_stale_metrics_and_unknown_bytes(tmp_path):
    module = _module()
    rows = [{"dataset_id": "quarantine", "quality_status": "PARTIAL", "bytes": 12}]
    index, metrics = _write_catalog_budget_fixture(tmp_path, rows)
    report = module.calculate_catalog_budget(index, metrics)
    assert report["replay_selected_shards"] == 0
    assert report["safe_by_venue_family"] == {}
    index.write_text(json.dumps({"schema": "alina.index.v1", "shards": []}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="canonical DATA_METRICS does not match"):
        module.calculate_catalog_budget(index, metrics)
    rows[0]["bytes"] = None
    index, metrics = _write_catalog_budget_fixture(tmp_path, rows)
    with pytest.raises(ValueError, match="BUDGET_UNKNOWN_SHARD_SIZE"):
        module.calculate_catalog_budget(index, metrics)


def test_catalog_budget_cli_does_not_touch_git_or_network(monkeypatch, tmp_path, capsys):
    module = _module()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py"))
    monkeypatch.setattr(module, "synchronize_main",
                        lambda *_a, **_k: pytest.fail("catalog budget must not touch git"))
    monkeypatch.setattr(module, "calculate_catalog_budget",
                        lambda *_a, **_k: {"status": "CATALOG_ONLY_NOT_RESTORED"})
    assert module.main(["--catalog-budget"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "CATALOG_ONLY_NOT_RESTORED"

def test_explicit_preflight_never_downloads_market_payload(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py"))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "f" * 40)
    report_dir = tmp_path / "runtime" / "recovery" / "full"
    report_dir.mkdir(parents=True)
    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text('{"shards":[]}', encoding="utf-8")
    (report_dir / "RESTORE_PREFLIGHT.json").write_text(json.dumps({
        "status": "PREFLIGHT_READY_NOT_RESTORED",
        "repository": module.REPOSITORY,
        "source_inventory_sha256": "a" * 64,
    }), encoding="utf-8")
    calls = []
    def preview_only(*_args, **kwargs):
        calls.append(kwargs)
        return 0
    monkeypatch.setattr(module, "restore_published", preview_only)
    assert module.main(["--preflight-only"]) == 0
    assert len(calls) == 1
    assert calls[0]["preflight"] is True
    assert calls[0]["max_download_gib"] is None
    checkpoint = json.loads((report_dir / "SYNC_REPORT.json").read_text(encoding="utf-8"))
    assert checkpoint["status"] == "RESTORE_INCOMPLETE"
    assert checkpoint["market_payload_download_opt_in"] is False


def test_download_safe_forwards_hard_limit_and_rejects_invalid_limit(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setenv("GH_TOKEN", "token-for-test")
    commands = []
    def fake_run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=3)
    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert module.restore_published(tmp_path, max_download_gib=3) == 3
    assert commands[0][commands[0].index("--max-download-gib") + 1] == "3"
    assert "--replay-ready" in commands[0]
    assert "--everything" not in commands[0]
    with pytest.raises(module.SyncError, match="download cap"):
        module.restore_published(tmp_path, max_download_gib=0)

def test_all_safe_delegates_unlimited_download_to_restore_engine(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setenv("GH_TOKEN", "test-token")
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=3)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert module.restore_published(tmp_path, unlimited_download=True) == 3
    assert "--unlimited-download" in commands[0]
    assert "--max-download-gib" not in commands[0]
    assert "--replay-ready" in commands[0]


def test_all_safe_requires_explicit_download_opt_in(capsys):
    module = _module()
    assert module.main(["--all-safe"]) == 2
    assert "--all-safe requires --download-safe" in capsys.readouterr().err


def test_all_safe_rejects_conflicting_explicit_cap(capsys):
    module = _module()
    assert module.main(["--download-safe", "--all-safe", "--max-download-gib", "32"]) == 2
    assert "--all-safe conflicts with --max-download-gib" in capsys.readouterr().err
    assert module.main(["--download-safe", "--all-safe", "--max-download-gib=32"]) == 2
    assert "--all-safe conflicts with --max-download-gib" in capsys.readouterr().err


def test_sync_refuses_conflicting_preview_download_and_nonpositive_cap(capsys):
    module = _module()
    assert module.main(["--download-safe", "--preflight-only"]) == 2
    assert "choose exactly one of --download-safe, --preflight-only or --prune-cache-only" in capsys.readouterr().err
    assert module.main(["--max-download-gib", "0"]) == 2
    assert "--max-download-gib must be positive" in capsys.readouterr().err


def test_stale_success_report_cannot_certify_new_restore(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py"))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "e" * 40)
    catalog = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text('{"shards":[]}', encoding="utf-8")
    digest = hashlib.sha256(catalog.read_bytes()).hexdigest()
    report_dir = tmp_path / "runtime" / "recovery" / "full"
    report_dir.mkdir(parents=True)
    (report_dir / "RESTORE_REPORT.json").write_text(json.dumps({
        "status": "REPLAY_READY_COMPLETE", "repository": module.REPOSITORY,
        "source_inventory_sha256": "c" * 64,
        "catalog_verification": {
            "source_index_sha256": digest, "safe_catalog_shards": 0,
        },
        "classification": {
            "expected_usable_shards": 0, "usable_shards": 0,
            "expected_usable_bytes": 0, "usable_bytes": 0,
            "materialization_complete": True, "failures": [],
        },
    }), encoding="utf-8")
    monkeypatch.setattr(module, "restore_published", lambda *_a, **_k: 0)
    assert module.main(["--download-safe"]) == 2
    checkpoint = json.loads((report_dir / "SYNC_REPORT.json").read_text(encoding="utf-8"))
    assert checkpoint["status"] == "RESTORE_INCOMPLETE"
    assert checkpoint["report_validation_error"] == "restore did not refresh its report"


def test_symlinked_prior_restore_report_is_rejected(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py"))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "f" * 40)
    report_dir = tmp_path / "runtime" / "recovery" / "full"
    report_dir.mkdir(parents=True)
    target = tmp_path / "untrusted.json"
    target.write_text('{"status":"REPLAY_READY_COMPLETE"}', encoding="utf-8")
    try:
        (report_dir / "RESTORE_REPORT.json").symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable on this runner: {exc}")
    monkeypatch.setattr(module, "restore_published", lambda *_a, **_k: pytest.fail("must not restore"))
    assert module.main(["--download-safe"]) == 2
    assert target.read_text(encoding="utf-8") == '{"status":"REPLAY_READY_COMPLETE"}'


def test_directory_at_prior_report_path_fails_before_restore(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "tools" / "sync_complete_clone.py"))
    monkeypatch.setattr(module, "synchronize_main", lambda *_a, **_k: "f" * 40)
    report_dir = tmp_path / "runtime" / "recovery" / "full"
    (report_dir / "RESTORE_REPORT.json").mkdir(parents=True)
    monkeypatch.setattr(module, "restore_published", lambda *_a, **_k: pytest.fail("must not restore"))
    assert module.main(["--download-safe"]) == 2



def test_double_click_cmd_downloads_all_safe_with_verified_unpack_and_supports_preflight():
    launcher = (ROOT / "ALINA_SYNC_COMPLETE.cmd").read_text(encoding="utf-8")
    assert 'if "%~1"=="" (' in launcher
    assert "DEFAULT_SAFE_ARGS=--download-safe --all-safe --unpack-safe" in launcher
    assert 'if /i "%MODE%"=="--preflight-only" goto :run' in launcher
    assert 'call "%UNIFIED%" --shards-only --preflight-only --skip-update' not in launcher
    assert "--download-safe" in launcher
    assert "--all-safe" in launcher
    assert "--unpack-safe" in launcher
    assert "Option AlinaSync inconnue" in launcher


def test_adoption_passe_par_le_moteur_en_mode_adopter_seulement(monkeypatch, tmp_path):
    """Jamais de publication : le moteur est appelé avec `--adopter-seulement`, son refus remonte."""
    module = _module()
    vus = []

    def run(command, **kwargs):
        vus.append((command, kwargs))
        return SimpleNamespace(returncode=2)

    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(module.SyncError, match="POUSSER-GITHUB"):
        module._adopter_github_main(tmp_path)
    commande, options = vus[0]
    assert commande[1].endswith("alina_git_code_sync.py") and "--adopter-seulement" in commande
    assert options["stdin"] is module.subprocess.DEVNULL and "stdout" not in options   # progression visible

