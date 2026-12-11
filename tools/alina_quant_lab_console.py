"""Readable, local-only Copy-Vault test launcher and freeze status report."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import html
import importlib.util
import json
import math
import os
import pickle
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.backtesting import copy_vault_fenetre_locale as FENETRE_LOCALE  # noqa: E402
from hl_observer.backtesting.copy_vault_protocol import (  # noqa: E402
    MAX_GROSS_EXPOSURE_USD as _LIMITE_EXPOSITION_USD,
)
from hl_observer.contrat_paper import PAPER_EQUITY_USD  # noqa: E402
from tools.sous_processus_isole import creationflags  # noqa: E402

CORE_TESTS = (
    "tests/test_copy_vault_v21_frozen.py",
    "tests/test_copy_vault_executable.py",
)
INTEGRATION_TESTS = (
    "tests/test_alina_quant_lab_console.py",
    "tests/test_paper_canonique.py",
    "tests/test_strategy_readiness.py",
    "tests/test_readme_scope_coherence.py",
    "tests/test_active_strategy_scope_v2.py",
    "tests/test_scope_source_unique.py",
    "tests/test_simulation_readiness.py",
    "tests/test_ui_simulation_status_fast.py",
    "tests/test_train_statistics.py",
    "tests/test_economic_campaigns.py",
    "tests/test_economic_proof_audit.py",
    "tests/test_replay_compatibility.py",
    "tests/test_manifest_policy.py",
    "tests/test_funding_settlement_period_guard.py",
    "tests/test_no_mainnet_execution.py",
    "tests/test_paper_trading_import_boundaries.py",
    "tests/test_unknown_execution_code_quarantine.py",
)


def _inspect_copy_vault_hash_cache(root: Path, active_catalog_sha256: str) -> dict[str, Any]:
    """Report cached local Copy-Vault hashes without treating them as a receipt.

    The replay loader recalculates every selected shard SHA-256 before use. This
    cache is only a scope/diagnostic hint for the console, never admission proof.
    """
    cache_path = root / "runtime" / "research_lab" / "copy_vault_safe_hash_cache.json"
    base = {
        "status": "CACHE_MISSING",
        "catalog_sha256": None,
        "verified_digest_entries": 0,
        "expected_selection_sha256": None,
        "certification": False,
    }
    if cache_path.is_symlink() or not cache_path.is_file():
        return base
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {**base, "status": "CACHE_INVALID"}
    if not isinstance(cache, Mapping):
        return {**base, "status": "CACHE_INVALID"}
    entries = cache.get("verified")
    digest = cache.get("catalog_sha256")
    selection_digest = cache.get("expected_selection_sha256")
    if (
        cache.get("schema") != "hypersmart.copy_vault_local_safe_hash_cache.v1"
        or not isinstance(entries, Mapping)
        or not isinstance(digest, str)
        or not isinstance(selection_digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
        or not re.fullmatch(r"[0-9a-f]{64}", selection_digest)
    ):
        return {**base, "status": "CACHE_INVALID"}
    valid_entries = sum(
        1
        for entry in entries.values()
        if isinstance(entry, Mapping)
        and isinstance(entry.get("sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
        and isinstance(entry.get("identity"), list)
    )
    status = (
        "CACHE_STALE"
        if digest != active_catalog_sha256
        else "CACHE_BOUND_TO_ACTIVE_CATALOG_ONLY"
        if valid_entries == len(entries)
        else "CACHE_INVALID"
    )
    return {
        "status": status,
        "catalog_sha256": digest,
        "verified_digest_entries": valid_entries,
        "expected_selection_sha256": selection_digest,
        "certification": False,
    }


def inspect_local_safe_corpus(root: Path) -> dict[str, Any]:
    """Inspect AlinaSync receipts; the Copy-Vault loader separately rehashes shards."""
    recovery = root / "runtime" / "recovery" / "full"
    result: dict[str, Any] = {
        "status": "NOT_CERTIFIED", "safe_registry_rows": None,
        "selection_scope": None, "reason": "RESTORE_RECEIPTS_MISSING_OR_INVALID",
    }
    try:
        restore_path = recovery / "RESTORE_REPORT.json"
        index_path = root / "catalog" / "DATA_INDEX.json"
        registry = recovery / "SAFE_SHARDS.sqlite3"
        if any(path.is_symlink() for path in (recovery, restore_path, index_path, registry)):
            return {**result, "reason": "SYMLINKED_RESTORE_EVIDENCE"}
        restored = json.loads(restore_path.read_text(encoding="utf-8"))
        if not isinstance(restored, dict) or not index_path.is_file():
            return {**result, "reason": "RESTORE_REPORT_OR_ACTIVE_CATALOG_MISSING"}
        digest = hashlib.sha256()
        with index_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        current_catalog = digest.hexdigest()
        binding = restored.get("catalog_verification")
        binding = binding if isinstance(binding, Mapping) else {}
        catalog = binding.get("source_index_sha256")
        scope = restored.get("selection_scope") or binding.get("selection_scope")
        families = restored.get("selection_families") or binding.get("selection_families")
        classification = restored.get("classification")
        reported_usable_shards = (
            classification.get("usable_shards")
            if isinstance(classification, Mapping)
            and type(classification.get("usable_shards")) is int
            else None
        )
        reported_expected_shards = (
            classification.get("expected_usable_shards")
            if isinstance(classification, Mapping)
            and type(classification.get("expected_usable_shards")) is int
            else None
        )
        receipt_details = {
            "active_catalog_sha256": current_catalog,
            "receipt_catalog_sha256": catalog if isinstance(catalog, str) else None,
            "receipt_status": restored.get("status"),
            "receipt_scope": scope if isinstance(scope, str) else None,
            "reported_usable_shards": reported_usable_shards,
            "reported_expected_usable_shards": reported_expected_shards,
            "copy_vault_local_hash_cache": _inspect_copy_vault_hash_cache(
                root, current_catalog,
            ),
        }
        if not (
            restored.get("status") == "REPLAY_READY_COMPLETE"
            and restored.get("repository") == "Rapt0r06300/hyperliquid-smart-wallet-observer"
            and isinstance(classification, Mapping)
            and classification.get("materialization_complete") is True
            and classification.get("failures") in (None, [])
            and catalog == current_catalog
            and scope in {"COPY_VAULT_ONLY", "ALL_SAFE_REPLAYABLE"}
            and isinstance(families, list)
            and (scope != "COPY_VAULT_ONLY" or (
                bool(families) and all(
                    isinstance(family, str) and family.startswith("copy_vault_")
                    for family in families
                )
            ))
            and type(classification.get("usable_shards")) is int
            and classification.get("usable_shards") > 0
            and classification.get("expected_usable_shards")
            == classification.get("usable_shards")
            and registry.is_file() and not registry.is_symlink()
        ):
            return {
                **result, **receipt_details,
                "reason": "RESTORE_REPORT_NOT_BOUND_TO_ACTIVE_SCOPE_AND_CATALOG",
            }
        # `with sqlite3.connect(...)` ne FERME PAS la connexion : il ne fait que commit/rollback.
        # Verifie le 20/11/2026 sur Python 3.14.2 / sqlite 3.50.4 -- la connexion repond encore
        # apres le bloc. Sous Windows un handle ouvert maintient un verrou sur le .db et ses
        # -wal/-shm, et le contrat exige de gerer << fichiers verrouilles, SQLite actif >>.
        # `closing(...)` ferme pour de vrai. (Gravite faible ici : lecture `mode=ro` dans une
        # fonction courte, donc le compteur de references fermait a la sortie -- mais le piege
        # se declencherait des qu une ligne serait ajoutee apres le bloc.)
        # ATTENTION si on copie ce motif : `with sqlite3.connect(...)` COMMIT en sortie, pas
        # `closing()`. C est sans effet ici (les trois connexions sont en `mode=ro`, il n y a rien
        # a committer) ; sur une connexion en ECRITURE il faut LES DEUX :
        #     with closing(sqlite3.connect(p)) as c, c:   # ferme ET commit
        with closing(sqlite3.connect(registry.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)) as db:
            metadata = dict(db.execute(
                "SELECT key, value FROM safe_shard_registry_meta "
                "WHERE key IN ('run_status','active_catalog_sha256','target_catalog_sha256')"
            ))
            if (
                metadata.get("run_status") != "COMPLETE"
                or metadata.get("active_catalog_sha256") != current_catalog
                or metadata.get("target_catalog_sha256") != current_catalog
            ):
                return {
                    **result, **receipt_details, "selection_scope": scope,
                    "reason": "SAFE_REGISTRY_NOT_FINAL_FOR_ACTIVE_CATALOG",
                }
            count = db.execute("SELECT COUNT(*) FROM current_safe_shards").fetchone()[0]
        expected = classification.get("usable_shards")
        if type(count) is not int or count != expected:
            return {
                **result, **receipt_details, "selection_scope": scope,
                "safe_registry_rows": int(count) if type(count) is int else None,
                "reason": "RESTORE_AND_SAFE_REGISTRY_COUNTS_DISAGREE",
            }
        return {
            **receipt_details,
            "status": "RESTORE_RECEIPTS_MATCH_NOT_REHASHED",
            "safe_registry_rows": count,
            "selection_scope": scope,
            "reason": "RESTORE_AND_REGISTRY_RECEIPTS_MATCH; LAB_REHASHES_SHARDS_BEFORE_REPLAY",
        }
    except (OSError, ValueError, TypeError, sqlite3.Error, AttributeError):
        return result


def quant_lab_safety_receipt(result: object) -> dict[str, object]:
    """Validate the local lab boundary without certifying economic performance."""
    economic = result.get("economic_result") if isinstance(result, Mapping) else None
    valid = (
        isinstance(result, Mapping)
        and result.get("paper_read_only") is True
        and result.get("network_or_collection_started") is False
        and isinstance(economic, Mapping)
        and economic.get("comparison_performed") is False
        and economic.get("best_strategy_proven") is False
        and economic.get("measured_profit_usd") is None
        and isinstance(result.get("freeze_verdict"), str)
    )
    return {
        "status": "PROVEN" if valid else "REJECTED",
        "verdict": "QUANT_LAB_PAPER_ONLY" if valid else "QUANT_LAB_UNSAFE",
        "paper_read_only": True,
        "network_or_collection_started": False,
        "economic_verdict": "UNMEASURABLE",
        "automatic_activation": False,
        "fail_closed": not valid,
    }


def assess_physical_freeze(path: Path) -> dict[str, Any]:
    """Read and validate the physical Copy-Vault freeze without changing it."""
    if not path.is_file():
        return {"status": "MISSING", "reason": "PHYSICAL_FREEZE_NOT_FOUND"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "INVALID", "reason": f"FREEZE_READ_ERROR:{type(exc).__name__}"}
    freeze_root = payload.get("freeze") if isinstance(payload, dict) else None
    parameters = freeze_root.get("parameters") if isinstance(freeze_root, dict) else None
    if not isinstance(parameters, dict):
        parameters = {}
    configured = {
        "core_notional_usd": parameters.get("core_notional_usd"),
        "probe_notional_usd": parameters.get("probe_notional_usd"),
        "configured_daily_profit_lock_usd": parameters.get("daily_profit_lock_usd"),
    }
    try:
        from hl_observer.backtesting.copy_vault_v21_frozen import _verified_freeze

        verified = _verified_freeze(payload)
    except (TypeError, ValueError) as exc:
        return {
            "status": "REJECTED", "reason": str(exc), "path": str(path), **configured,
        }
    parameters = verified["parameters"]
    return {
        "status": "VALID_PHYSICAL_FREEZE",
        "reason": None,
        "path": str(path),
        "campaign_id": verified.get("campaign_id"),
        "parameters_sha256": verified.get("parameters_sha256"),
        "core_notional_usd": parameters.get("core_notional_usd"),
        "probe_notional_usd": parameters.get("probe_notional_usd"),
        "configured_daily_profit_lock_usd": parameters.get("daily_profit_lock_usd"),
    }


def _windows_process_metrics(pid: int) -> tuple[int | None, float | None]:
    """Return process working-set bytes and CPU seconds when Windows APIs allow it."""
    if os.name != "nt":
        return None, None

    class FileTime(ctypes.Structure):
        _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]

    class MemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.OpenProcess.argtypes = [
            ctypes.c_ulong,
            ctypes.c_bool,
            ctypes.c_ulong,
        ]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.GetProcessTimes.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(FileTime),
            ctypes.POINTER(FileTime),
            ctypes.POINTER(FileTime),
            ctypes.POINTER(FileTime),
        ]
        kernel32.GetProcessTimes.restype = ctypes.c_int
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(MemoryCounters),
            ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)
        if not handle:
            return None, None
        try:
            counters = MemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            memory_ok = psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            )
            creation, exit_time, kernel_time, user_time = (
                FileTime(), FileTime(), FileTime(), FileTime()
            )
            cpu_ok = kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_time),
                ctypes.byref(kernel_time),
                ctypes.byref(user_time),
            )
            cpu_seconds = None
            if cpu_ok:
                kernel_ticks = (kernel_time.high << 32) | kernel_time.low
                user_ticks = (user_time.high << 32) | user_time.low
                cpu_seconds = (kernel_ticks + user_ticks) / 10_000_000
            return (
                int(counters.WorkingSetSize) if memory_ok else None,
                cpu_seconds,
            )
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, TypeError, ValueError):
        return None, None


def _test_groups() -> list[tuple[str, list[str]]]:
    all_copy = sorted(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests").glob("test_copy_vault_*.py")
    )
    core = [path for path in CORE_TESTS if path in all_copy]
    remaining_copy = [path for path in all_copy if path not in core]
    integrations = [
        path for path in INTEGRATION_TESTS if (ROOT / path).is_file()
    ]
    return [
        ("Moteur V21 et exécution L2", core),
        ("Famille Copy-Vault complète", remaining_copy),
        ("Intégration économique, replay et sécurité PAPER", integrations),
    ]


def _pytest_counts(output: str) -> dict[str, int]:
    keys = ("passed", "failed", "errors", "skipped", "xfailed", "xpassed")
    counts = {key: 0 for key in keys}
    for key in keys:
        label = r"errors?" if key == "errors" else re.escape(key)
        match = re.search(r"\b(\d+)\s+" + label + r"\b", output)
        if match:
            counts[key] = int(match.group(1))
    return counts


#: Outil de l'étape 1, à côté de cette console (indépendant de ``ROOT``, que les tests déplacent).
_OUTIL_MATERIALISER = Path(__file__).resolve().with_name("labo_materialiser_safe.py")


def _materialiser_safe(
    materialiser: Any, recovery: Path, workspace: Path, *, progress: Any = None,
) -> dict[str, Any]:
    """Étape 1 (vérification SAFE + espace de travail) dans un PROCESSUS FILS, mémoire rendue ensuite.

    Faite ici même, cette étape laissait 10 Go de tas fragmenté que le système ne récupérait jamais :
    la recherche occupait 16 Go au lieu de 5 et la reconstruction des cycles prenait quatre fois plus
    longtemps que dans un processus neuf (mesuré le 2026-11-12). Le fils
    (``tools/labo_materialiser_safe.py``) rend exactement le même dictionnaire et relaie sa progression.

    Repli dans le processus courant : fonction remplacée par une doublure (tests) ou
    ``ALINA_QUANT_MATERIALISER_ICI=1``.
    """
    if (
        os.environ.get("ALINA_QUANT_MATERIALISER_ICI") == "1"
        or getattr(materialiser, "__module__", "") != "hl_observer.backtesting.copy_vault_local_lab"
        or getattr(materialiser, "__name__", "") != "materialize_safe_workspace"
    ):
        return materialiser(recovery, workspace, progress=progress)
    from tools.labo_materialiser_safe import PREFIXE_PROGRES

    workspace = Path(workspace)
    sortie = workspace.parent / (workspace.name + ".safe_inputs.pickle")
    sortie.parent.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        sortie.unlink()
    fils = subprocess.Popen(  # noqa: S603 - outil local du dépôt, arguments construits ici
        [sys.executable, "-B", str(_OUTIL_MATERIALISER), str(recovery), str(workspace), str(sortie)],
        cwd=str(_OUTIL_MATERIALISER.parents[1]), stdout=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
    )
    try:
        assert fils.stdout is not None
        for ligne in fils.stdout:
            ligne = ligne.rstrip("\r\n")
            if ligne.startswith(PREFIXE_PROGRES):
                if progress is not None:
                    progress(ligne[len(PREFIXE_PROGRES):])
            elif ligne:
                print(ligne, flush=True)
        code = fils.wait()
    finally:
        _terminate_test_process_tree(fils)          # Ctrl+C ou erreur : le fils ne survit jamais au labo
    try:
        if code != 0 or not sortie.is_file():
            raise RuntimeError(f"MATERIALISATION_SAFE_ECHOUEE: code de sortie {code}")
        return pickle.loads(sortie.read_bytes())  # noqa: S301 - fichier écrit à l'instant par notre propre fils
    finally:
        with suppress(OSError):
            sortie.unlink()


def _pytest_parallel_args(test_file_count: int) -> list[str]:
    """Choose a bounded xdist pool without oversubscribing the lab.

    The old policy used the full ``ALINA_QUANT_CPU_PERCENT`` share.  On a
    16-core Windows runner that selected 9 workers for a 45-file Copy-Vault
    group, which was measurably slower than four workers because each worker
    paid the import/startup cost and competed for the same disk.  Four is the
    measured default on the current suite; callers may lower it for a slower
    disk, but may not raise it accidentally through a percentage setting.
    """

    if importlib.util.find_spec("xdist") is None or test_file_count <= 1:
        return []
    try:
        percent = int(os.environ.get("ALINA_QUANT_CPU_PERCENT", "60"))
    except ValueError:
        percent = 60
    percent = min(100, max(1, percent))
    logical_cpus = max(1, int(os.cpu_count() or 1))
    workers = max(1, logical_cpus * percent // 100)
    try:
        configured_cap = int(os.environ.get("ALINA_QUANT_MAX_WORKERS", "4"))
    except ValueError:
        configured_cap = 4
    configured_cap = min(4, max(1, configured_cap))
    workers = min(workers, configured_cap)
    workers = min(workers, max(1, int(test_file_count)))
    return ["-n", str(workers), "--dist", "loadfile"]


def _terminate_test_process_tree(process: subprocess.Popen[str]) -> None:
    """Stop only the current pytest tree so Ctrl+C can still write the report."""

    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )
    else:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _write_html_report(report_dir: Path, summary: dict[str, Any]) -> Path:
    """Write the human-facing local dashboard from the same truthful result JSON."""

    economic = dict(summary.get("economic_result") or {})
    groups = list(summary.get("test_groups") or [])
    status = str(summary.get("status") or "UNKNOWN")
    status_class = "ok" if status in {"PASS", "PREFLIGHT_READY"} else (
        "warn" if status in {"INTERRUPTED", "PREFLIGHT_ONLY"} else "bad"
    )
    safe_audit = summary.get("safe_data_audit")
    safe_audit_section = ""
    if isinstance(safe_audit, Mapping):
        audit_reason = safe_audit.get("physical_audit_reason") or safe_audit.get("reason")
        sample_rows = []
        for dataset_id in safe_audit.get("missing_sample", [])[:20]:
            sample_rows.append("<li>Absent : " + html.escape(str(dataset_id)) + "</li>")
        for rejected in safe_audit.get("rejected_sample", [])[:20]:
            if isinstance(rejected, Mapping):
                sample_rows.append(
                    "<li>Rejeté : "
                    + html.escape(str(rejected.get("dataset_id") or "inconnu"))
                    + " — " + html.escape(str(rejected.get("reason") or "motif inconnu")) + "</li>"
                )
        safe_audit_section = (
            "<h2>Vérification physique des données SAFE Copy-Vault</h2><ul>"
            f"<li>{_safe_audit_count(safe_audit.get('verified_replay_assets'))} / "
            f"{_safe_audit_count(safe_audit.get('expected_safe_shards'))} shards Copy-Vault hashés.</li>"
            f"<li>{_safe_audit_count(safe_audit.get('verified_catalog_safe_shards'))} / "
            f"{_safe_audit_count(safe_audit.get('expected_catalog_safe_shards'))} shards SAFE du périmètre Copy-Vault vérifiés.</li>"
            f"<li>Absents : {_safe_audit_count(safe_audit.get('missing_count'))} · "
            f"rejetés : {_safe_audit_count(safe_audit.get('rejected_count'))} · "
            f"SHA recalculés : {_safe_audit_count(safe_audit.get('hashes_recomputed'))}.</li>"
            f"<li>Reçu AlinaSync : {html.escape(str(safe_audit.get('alinasync_restore_receipt_status') or 'inconnu'))} · "
            f"catalogue courant : "
            f"{'OUI' if safe_audit.get('alinasync_restore_receipt_matches_active_catalog') else 'NON'}.</li>"
            f"<li>Preuve PnL autorisée par ce contrôle : "
            f"{'NON' if safe_audit.get('economic_proof_allowed') is False else 'NON MESURÉE'}.</li>"
            + (f"<li>Motif : {html.escape(str(audit_reason))}</li>" if audit_reason else "")
            + "</ul>"
            + (
                "<details><summary>Exemples d’absents et de rejets</summary><ul>"
                + "".join(sample_rows) + "</ul></details>"
                if sample_rows else ""
            )
        )
    cards = []
    for row in groups:
        counts = dict(row.get("counts") or {})
        row_status = str(row.get("status") or "UNKNOWN")
        row_class = "ok" if row_status == "PASS" else ("warn" if row_status == "INTERRUPTED" else "bad")
        cards.append(
            "<article class='card'>"
            f"<h3>{html.escape(str(row.get('name') or 'Étape'))}</h3>"
            f"<p class='status {row_class}'>{html.escape(row_status)}</p>"
            f"<p><b>{int(counts.get('passed') or 0)}</b> réussis · "
            f"<b>{int(counts.get('failed') or 0)}</b> échecs · "
            f"<b>{int(counts.get('errors') or 0)}</b> erreurs</p>"
            f"<p>Durée : {float(row.get('seconds') or 0):.1f} s</p>"
            f"<p class='path'>Journal : {html.escape(str(row.get('log') or ''))}</p>"
            "</article>"
        )
    target = report_dir / "RAPPORT.html"
    target.write_text(
        "<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Laboratoire CopyVault</title><style>"
        ":root{color-scheme:dark}body{font:16px system-ui;margin:0;background:#09111f;color:#e7edf7}"
        "main{max-width:1050px;margin:auto;padding:32px}h1{margin-bottom:6px}.muted{color:#9fb0c8}"
        ".hero,.card{background:#111d30;border:1px solid #29405f;border-radius:14px;padding:20px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;margin:18px 0}"
        ".status{font-weight:800;font-size:1.15rem}.ok{color:#54e38e}.warn{color:#ffd166}.bad{color:#ff6b7a}"
        ".answer{font-size:1.25rem}.path{overflow-wrap:anywhere;color:#9fb0c8}"
        "code{color:#8fd3ff}li{margin:.5rem 0}</style></head><body><main>"
        "<h1>Laboratoire CopyVault</h1>"
        f"<p class='muted'>Run {html.escape(str(summary.get('run_id') or ''))} · HEAD "
        f"<code>{html.escape(str(summary.get('head') or ''))}</code></p>"
        "<section style='background:#0f1a2e;border:1px solid #5bc8ff;border-radius:14px;padding:16px 20px;margin:14px 0'>"
        "<p style='color:#5bc8ff;font-weight:700;margin:0 0 6px'>🔬 À quoi sert ce laboratoire ? (en clair)</p>"
        "<p style='margin:4px 0'>Il cherche <b>tout seul</b> la meilleure façon de <b>copier les bons traders</b> "
        "sur les <b>données passées</b>, en <b>simulation</b>. Une pré-vérification ne lance ni la recherche, ni un replay, "
        "ni une promotion : elle contrôle le logiciel et les données locales et n'autorise jamais une preuve économique. "
        "Aucun ordre réel n'est possible. 🎯</p>"
        "<p class='muted' style='margin:4px 0 0'>« Préflight » = vérification des données <b>avant</b> la recherche. "
        "Ci-dessous : l'état du coffre SAFE (le « carburant ») et si une stratégie est déjà prouvée rentable.</p>"
        "</section>"
        f"<section class='hero'><p class='status {status_class}'>STATUT : {html.escape(status)}</p>"
        "<p class='answer'><b>Meilleure stratégie prouvée :</b> NON</p>"
        "<p><b>Profit comparable mesuré :</b> NON MESURÉ</p>"
        f"<p><b>Objectif configuré :</b> {html.escape(str(economic.get('configured_daily_profit_lock_usd')))} USD/jour "
        "— paramètre de configuration, pas résultat économique.</p>"
        f"<p><b>Notionnels :</b> cœur {html.escape(str(economic.get('core_notional_usd')))} USD · "
        f"sonde {html.escape(str(economic.get('probe_notional_usd')))} USD</p></section>"
        f"{safe_audit_section}"
        "<h2>Ce que le labo a fait</h2><ul>"
        "<li>Vérification du moteur CopyVault et de ses limites PAPER.</li>"
        "<li>Contrôle de la compatibilité replay/backtest et du freeze local.</li>"
        "<li>Aucun ordre réel, aucune collecte et aucun téléchargement.</li>"
        "<li>Ce run ne cherche pas de nouveaux paramètres rentables : il valide le logiciel.</li>"
        "</ul><h2>Détail des contrôles</h2>"
        f"<section class='grid'>{''.join(cards) or '<p>Aucun test lancé.</p>'}</section>"
        f"<h2>Verdict du freeze</h2><p>{html.escape(str(summary.get('freeze_verdict') or ''))}</p>"
        "</main></body></html>",
        encoding="utf-8",
    )
    return target


def _open_report(path: Path) -> None:
    if os.environ.get("ALINA_QUANT_NO_OPEN") == "1" or os.name != "nt":
        return
    with suppress(OSError):
        os.startfile(path)  # type: ignore[attr-defined]


def _restore_processes() -> list[str]:
    if os.name != "nt":
        return []
    command = (
        "$p=Get-CimInstance Win32_Process | Where-Object { "
        "$_.Name -match '^(py|python)([.]exe)?$' -and "
        "$_.CommandLine -match 'sync_complete_clone[.]py|restore_alina[.]py' }; "
        "$p | ForEach-Object { '{0} {1}' -f $_.ProcessId,$_.Name }"
    )
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        return []
    try:
        result = subprocess.run(
            [shell, "-NoProfile", "-Command", command],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _run_group(name: str, tests: list[str], log_path: Path) -> dict[str, Any]:
    print(f"\n{'=' * 76}\nÉTAPE : {name}\nTests concernés : {len(tests)} fichier(s)", flush=True)
    if not tests:
        message = "ÉCHEC FAIL-CLOSED : aucun test trouvé pour ce groupe obligatoire."
        print(message, flush=True)
        log_path.write_text(message + "\n", encoding="utf-8")
        return {
            "name": name,
            "status": "FAIL",
            "return_code": 4,
            "counts": _pytest_counts(""),
            "seconds": 0.0,
            "cpu_seconds": None,
            "peak_working_set_bytes": None,
            "log": str(log_path),
        }

    command = [
        sys.executable, "-m", "pytest", "-vv", "-ra",
        *_pytest_parallel_args(len(tests)), *tests,
    ]
    print("Commande : " + subprocess.list2cmdline(command), flush=True)
    started = time.perf_counter()
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=creationflags(),
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(
                [
                    str(ROOT / "src"),
                    str(ROOT),
                    str(ROOT / "tools"),
                    os.environ.get("PYTHONPATH", ""),
                ]
            ),
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
            "HL_ENABLE_MAINNET_EXECUTION": "0",
            "HL_ENABLE_TESTNET_EXECUTION": "0",
            "REAL_MAINNET_TRADING": "false",
            "TESTNET_ONLY": "true",
        },
    )
    peak_working_set = 0
    last_cpu_seconds: float | None = None
    output_lines: list[str] = []
    assert process.stdout is not None
    interrupted = False
    try:
        for line in process.stdout:
            print(line, end="", flush=True)
            output_lines.append(line)
            working_set, cpu_seconds = _windows_process_metrics(process.pid)
            if working_set is not None:
                peak_working_set = max(peak_working_set, working_set)
            if cpu_seconds is not None:
                last_cpu_seconds = cpu_seconds
    except KeyboardInterrupt:
        interrupted = True
        marker = "\n[INTERRUPTED] Ctrl+C reçu; arrêt du groupe de tests et finalisation du rapport.\n"
        print(marker, flush=True)
        output_lines.append(marker)
        _terminate_test_process_tree(process)
    return_code = 130 if interrupted else process.wait()
    elapsed = time.perf_counter() - started
    _, final_cpu_seconds = _windows_process_metrics(process.pid)
    cpu_seconds = (
        final_cpu_seconds if final_cpu_seconds is not None else last_cpu_seconds
    )
    full_output = "".join(output_lines)
    log_path.write_text(full_output, encoding="utf-8")
    counts = _pytest_counts(full_output)
    status = "INTERRUPTED" if interrupted else ("PASS" if return_code == 0 else "FAIL")
    memory_text = (
        f"{peak_working_set / (1024 * 1024):.1f} MiB"
        if peak_working_set
        else "non disponible"
    )
    cpu_text = f"{cpu_seconds:.1f} s" if cpu_seconds is not None else "non disponible"
    print(
        f"\nBILAN ÉTAPE : {status} | durée {elapsed:.1f} s | "
        f"{counts['passed']} passés, {counts['failed']} échecs, "
        f"{counts['errors']} erreurs, {counts['skipped']} ignorés | "
        f"CPU {cpu_text} | mémoire de travail max {memory_text}",
        flush=True,
    )
    return {
        "name": name,
        "status": status,
        "return_code": return_code,
        "counts": counts,
        "seconds": round(elapsed, 3),
        "cpu_seconds": round(cpu_seconds, 3) if cpu_seconds is not None else None,
        "peak_working_set_bytes": peak_working_set or None,
        "log": str(log_path),
    }


def _exact_safe_preflight(recovery_root: Path, *, progress: Any = None) -> dict[str, Any]:
    """Rehash the current SAFE Copy-Vault slice without building a replay workspace."""
    from hl_observer.backtesting.copy_vault_local_lab import _verified_assets

    try:
        assets, raw_audit = _verified_assets(recovery_root, progress=progress)
    except Exception as exc:  # noqa: BLE001 - any audit fault must remain a visible block
        return {
            "status": "PREFLIGHT_BLOCKED",
            "physical_audit_status": "AUDIT_ERROR",
            "physical_audit_reason": f"{type(exc).__name__}: {exc}",
            "scope": "COPY_VAULT_SAFE_REPLAY_AND_AUXILIARY",
            "verified_replay_assets": None,
            "expected_safe_shards": None,
            "expected_catalog_safe_shards": None,
            "verified_catalog_safe_shards": None,
            "missing_count": None,
            "rejected_count": None,
            "hashes_recomputed": None,
            "exact_sha256_verified": False,
            "certificate_bound_to_active_catalog": False,
            "economic_proof_allowed": False,
        }
    if not isinstance(raw_audit, Mapping):
        raw_audit = {"status": "UNMEASURABLE", "reason": "SAFE_AUDIT_RESULT_INVALID"}
    if not isinstance(assets, list):
        assets = []
    audit = {key: value for key, value in raw_audit.items() if not key.startswith("_")}
    expected_replay = audit.get("expected_safe_shards")
    expected_catalog = audit.get("expected_catalog_safe_shards")
    source_catalog_sha = audit.get("source_index_sha256")
    certificate_catalog_sha = audit.get("certificate_catalog_sha256")
    source_catalog_valid = (
        isinstance(source_catalog_sha, str)
        and re.fullmatch(r"[0-9a-f]{64}", source_catalog_sha) is not None
    )
    certificate_bound = (
        audit.get("certificate_index_status") == "CURRENT_CATALOG_AND_COPY_VAULT_COUNTS"
        and source_catalog_valid
        and certificate_catalog_sha == source_catalog_sha
    )
    exact_hashes = (
        audit.get("status") == "SAFE_COMPLETE"
        and type(expected_replay) is int and expected_replay > 0
        and type(expected_catalog) is int and expected_catalog >= expected_replay
        and len(assets) == expected_replay
        and audit.get("verified_catalog_safe_shards") == expected_catalog
        and audit.get("hashes_recomputed") == expected_catalog
        and audit.get("missing_count") == 0
        and audit.get("rejected_count") == 0
        and audit.get("hashing_mode") == "BOUNDED_PARALLEL_EXACT_SHA256"
        and certificate_bound
    )
    heartbeat_missing = audit.pop("heartbeat_evidence_missing_dataset_ids", [])
    audit.update({
        "physical_audit_status": raw_audit.get("status"),
        "physical_audit_reason": raw_audit.get("reason"),
        "scope": "COPY_VAULT_SAFE_REPLAY_AND_AUXILIARY",
        "verified_replay_assets": len(assets),
        "missing_shards": audit.get("missing_count"),
        "rejected_shards": audit.get("rejected_count"),
        "exact_sha256_verified": bool(exact_hashes),
        "certificate_bound_to_active_catalog": bool(certificate_bound),
        "heartbeat_evidence_missing_count": (
            len(heartbeat_missing) if isinstance(heartbeat_missing, list) else None
        ),
        "heartbeat_evidence_missing_sample": (
            heartbeat_missing[:25] if isinstance(heartbeat_missing, list) else []
        ),
        "economic_proof_allowed": False,
        "status": "PREFLIGHT_READY" if exact_hashes else "PREFLIGHT_BLOCKED",
    })
    return audit


def _safe_audit_count(value: Any) -> str:
    """Render unknown counts as unknown, never as a misleading zero."""
    return f"{value:,}" if type(value) is int and value >= 0 else "inconnu"


def run_lab(*, preflight_only: bool = False) -> int:
    now = datetime.now(UTC)
    run_id = now.strftime("%Y%m%dT%H%M%S%fZ")
    report_dir = ROOT / "runtime" / "reports" / "copy_vault_quant_lab" / run_id
    report_dir.mkdir(parents=True, exist_ok=False)
    freeze_path = ROOT / "runtime" / "codex_research" / "COPY_V21_PHYSICAL_FREEZE.json"
    freeze = assess_physical_freeze(freeze_path)
    head_run = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    head = head_run.stdout.strip() if head_run.returncode == 0 else "INCONNU"
    restore_processes = _restore_processes()

    print("ALINA SMART FLOW — LABORATOIRE QUANT LOCAL", flush=True)
    print("PAPER / READ-ONLY : aucun ordre, aucune collecte, aucun téléchargement.", flush=True)
    print(f"Dépôt : {ROOT}\nHEAD : {head}", flush=True)
    safe = inspect_local_safe_corpus(ROOT)
    reported_shards = safe.get("reported_usable_shards")
    admitted_shards = safe.get("safe_registry_rows")
    receipt_is_stale = (
        safe.get("receipt_catalog_sha256") != safe.get("active_catalog_sha256")
    )
    if admitted_shards is not None:
        displayed_shards = str(admitted_shards)
    elif reported_shards is not None and receipt_is_stale:
        displayed_shards = f"reçu historique: {reported_shards} (non admis)"
    elif reported_shards is not None:
        displayed_shards = f"reçu non admis: {reported_shards}"
    else:
        displayed_shards = "inconnu"
    displayed_scope = safe.get("selection_scope") or safe.get("receipt_scope") or "inconnue"
    print(
        "ALINASYNC SAFE : " + str(safe["status"])
        + " | shards=" + displayed_shards
        + " | portée=" + str(displayed_scope)
        + " | catalogue reçu=" + str(safe.get("receipt_catalog_sha256") or "inconnu")[:12]
        + " | catalogue actuel=" + str(safe.get("active_catalog_sha256") or "inconnu")[:12]
        + " | les SHA-256 des shards sont recalculés par le labo avant replay",
        flush=True,
    )
    if (
        safe.get("reason") == "RESTORE_REPORT_NOT_BOUND_TO_ACTIVE_SCOPE_AND_CATALOG"
        and receipt_is_stale
    ):
        print(
            "REÇU SAFE NON COURANT : le nombre indiqué est historique et ne certifie "
            "pas le catalogue actuel. Le chargeur Copy-Vault vérifie séparément ses "
            "shards SAFE avant tout replay.",
            flush=True,
        )
    local_cache = safe.get("copy_vault_local_hash_cache")
    if isinstance(local_cache, Mapping):
        cache_status = local_cache.get("status")
        cache_count = local_cache.get("verified_digest_entries")
        if cache_status == "CACHE_BOUND_TO_ACTIVE_CATALOG_ONLY":
            print(
                f"COPY-VAULT LOCAL : {cache_count:,} empreintes en cache, liées au catalogue actif; "
                "ce n'est pas un reçu de certification; SHA-256 recalculés avant replay.",
                flush=True,
            )
        elif cache_status == "CACHE_STALE":
            print("COPY-VAULT LOCAL : cache lié à un ancien catalogue; non admis.", flush=True)
        elif cache_status == "CACHE_INVALID":
            print("COPY-VAULT LOCAL : cache invalide; les données doivent être revérifiées.", flush=True)
        else:
            print("COPY-VAULT LOCAL : aucun cache d'audit disponible.", flush=True)
    print(
        "PORTÉE DES DONNÉES : le chargeur local sélectionne les familles SAFE copy_vault_*; "
        "bbo/trades/l2book/funding généraux ne sont pas injectés sans adaptation causale vérifiée.",
        flush=True,
    )
    print("\nMODULES LOCAUX DÉTECTÉS", flush=True)
    for relative in (
        "src/hl_observer/backtesting/copy_vault_v21_frozen.py",
        "src/hl_observer/backtesting/copy_vault_executable.py",
        "src/hl_observer/backtesting/copy_vault_book_loader.py",
        "tests/test_copy_vault_v21_frozen.py",
        "tests/test_copy_vault_executable.py",
    ):
        state = "PRÉSENT" if (ROOT / relative).is_file() else "ABSENT"
        print(f"  [{state}] {relative}", flush=True)

    if freeze["status"] == "VALID_PHYSICAL_FREEZE":
        freeze_verdict = "FREEZE PHYSIQUE VALIDE — à confirmer économiquement par VALIDATION/OOS/FORWARD."
    else:
        freeze_verdict = (
            "AUCUNE STRATÉGIE MEILLEURE N'EST PROUVÉE GELÉE. Le freeze physique local "
            f"est {freeze['status']} : {freeze.get('reason')}"
        )
    print(f"\nVERDICT FREEZE : {freeze_verdict}", flush=True)
    if restore_processes:
        print(
            "\nRESTAURATION SAFE : processus toujours actifs; le lanceur ne les arrête pas : "
            + ", ".join(restore_processes),
            flush=True,
        )
    else:
        print("\nRESTAURATION SAFE : aucun processus de restauration détecté.", flush=True)

    safe_data_audit: dict[str, Any] | None = None
    if preflight_only:
        print("\nPRÉFLIGHT SAFE : rehash exact des shards Copy-Vault locaux; aucun replay ni workspace créé.", flush=True)
        last_progress = 0.0

        def show_preflight_progress(message: str) -> None:
            nonlocal last_progress
            now_monotonic = time.monotonic()
            if not last_progress or now_monotonic - last_progress >= 1.0:
                print("[PRÉFLIGHT SAFE] " + message, flush=True)
                last_progress = now_monotonic

        safe_data_audit = _exact_safe_preflight(
            ROOT / "runtime" / "recovery" / "full",
            progress=show_preflight_progress,
        )
        safe_data_audit.update({
            "alinasync_restore_receipt_status": safe.get("status"),
            "alinasync_restore_receipt_matches_active_catalog": (
                isinstance(safe.get("receipt_catalog_sha256"), str)
                and safe.get("receipt_catalog_sha256") == safe.get("active_catalog_sha256")
            ),
            "alinasync_safe_registry_rows": safe.get("safe_registry_rows"),
        })
        print(
            "[PRÉFLIGHT SAFE] " + str(safe_data_audit["status"])
            + f" · fichiers replay {_safe_audit_count(safe_data_audit.get('verified_replay_assets'))}/"
            + _safe_audit_count(safe_data_audit.get('expected_safe_shards'))
            + f" · couverture du périmètre catalogue {_safe_audit_count(safe_data_audit.get('verified_catalog_safe_shards'))}/"
            + _safe_audit_count(safe_data_audit.get('expected_catalog_safe_shards'))
            + f" · absents {_safe_audit_count(safe_data_audit.get('missing_count'))}"
            + f" · rejetés {_safe_audit_count(safe_data_audit.get('rejected_count'))}",
            flush=True,
        )
        audit_reason = safe_data_audit.get("physical_audit_reason") or safe_data_audit.get("reason")
        if audit_reason:
            print("[PRÉFLIGHT SAFE] Motif : " + str(audit_reason), flush=True)
        if not safe_data_audit["alinasync_restore_receipt_matches_active_catalog"]:
            print(
                "[PRÉFLIGHT SAFE] Le reçu AlinaSync n'est pas lié au catalogue actif; "
                "l'audit physique actuel est rapporté séparément et ne rafraîchit pas ce reçu.",
                flush=True,
            )
        if safe_data_audit.get("heartbeat_evidence_missing_count"):
            print(
                "[PRÉFLIGHT SAFE] Continuité historique non démontrée pour "
                f"{safe_data_audit['heartbeat_evidence_missing_count']:,} shard(s); "
                "aucune preuve économique ne sera autorisée par ce contrôle.",
                flush=True,
            )

    groups: list[dict[str, Any]] = []
    if not preflight_only:
        test_groups = _test_groups()
        for index, (name, tests) in enumerate(test_groups, start=1):
            print(
                f"\nPROGRESSION GLOBALE : étape {index}/{len(test_groups)}",
                flush=True,
            )
            groups.append(
                _run_group(name, tests, report_dir / f"etape-{index}.log")
            )
    else:
        print("\nMode pré-vérification : les tests n'ont pas été lancés.", flush=True)

    failures = [row for row in groups if row["status"] == "FAIL"]
    interruptions = [row for row in groups if row["status"] == "INTERRUPTED"]
    economic_result = {
        "comparison_performed": False,
        "best_strategy_proven": False,
        "measured_profit_usd": None,
        "reason": "SOFTWARE_AND_FREEZE_AUDIT_ONLY_NO_ECONOMIC_BACKTEST",
        "configured_daily_profit_lock_usd": freeze.get(
            "configured_daily_profit_lock_usd"
        ),
        "core_notional_usd": freeze.get("core_notional_usd"),
        "probe_notional_usd": freeze.get("probe_notional_usd"),
    }
    overall_status = (
        "INTERRUPTED" if interruptions else
        ("FAIL" if failures else (
            safe_data_audit["status"] if preflight_only and safe_data_audit else
            "PREFLIGHT_ONLY" if preflight_only else "PASS"
        ))
    )
    summary = {
        "run_id": run_id,
        "head": head,
        "paper_read_only": True,
        "network_or_collection_started": False,
        "freeze": freeze,
        "freeze_verdict": freeze_verdict,
        "restore_processes_detected": restore_processes,
        "test_groups": groups,
        "economic_result": economic_result,
        "safe_data_audit": safe_data_audit,
        "status": overall_status,
    }
    (report_dir / "resultat.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_lines = [
        "# Rapport du laboratoire quant Copy-Vault",
        "",
        f"- Exécution UTC : {run_id}",
        f"- HEAD testé : `{head}`",
        "- Mode : PAPER / READ-ONLY; aucune collecte ni analyse économique de production lancée.",
        f"- Verdict freeze : {freeze_verdict}",
        f"- Freeze vérifié : `{freeze.get('path', freeze_path)}`",
        f"- Statut global des tests : **{summary['status']}**",
        f"- Audit SHA-256 physique SAFE : **{safe_data_audit.get('status') if safe_data_audit else 'non exécuté'}**.",
        "",
        "## Résumé simple",
        "",
        "- Ce labo vérifie le moteur CopyVault, ses limites PAPER, la compatibilité replay et le freeze local.",
        "- Il ne recherche pas encore une nouvelle stratégie et ne réalise pas ici de backtest économique complet.",
        "- Meilleure stratégie prouvée : **NON**.",
        "- Profit mesuré comparable : **NON MESURÉ**.",
        f"- Objectif configuré : **{economic_result['configured_daily_profit_lock_usd']} USD/jour** (paramètre, pas résultat).",
        f"- Notionnel configuré : cœur **{economic_result['core_notional_usd']} USD**, sonde **{economic_result['probe_notional_usd']} USD**.",
        "",
        "## Groupes de tests",
        "",
    ]
    report_lines.extend(
        f"- {row['status']} — {row['name']} : "
        f"{row.get('counts', {}).get('passed', 0)} passés, "
        f"{row.get('counts', {}).get('failed', 0)} échecs, "
        f"{row.get('counts', {}).get('errors', 0)} erreurs "
        f"({row['seconds']:.1f} s); journal : {row.get('log', '')}"
        for row in groups
    )
    if safe_data_audit is not None:
        report_lines.extend([
            "",
            "## Vérification physique du périmètre SAFE Copy-Vault",
            "",
            f"- Fichiers Copy-Vault vérifiés par SHA-256 : "
            f"{_safe_audit_count(safe_data_audit.get('verified_replay_assets'))} / "
            f"{_safe_audit_count(safe_data_audit.get('expected_safe_shards'))}.",
            f"- Shards SAFE du périmètre Copy-Vault (dont auxiliaires) : "
            f"{_safe_audit_count(safe_data_audit.get('verified_catalog_safe_shards'))} / "
            f"{_safe_audit_count(safe_data_audit.get('expected_catalog_safe_shards'))}.",
            f"- Absents : {_safe_audit_count(safe_data_audit.get('missing_count'))} · rejetés : "
            f"{_safe_audit_count(safe_data_audit.get('rejected_count'))} · SHA recalculés : "
            f"{_safe_audit_count(safe_data_audit.get('hashes_recomputed'))}.",
            f"- Catalogue certificateur lié à l’actif : "
            f"{'OUI' if safe_data_audit.get('certificate_bound_to_active_catalog') else 'NON'}.",
            f"- Reçu AlinaSync : {safe_data_audit.get('alinasync_restore_receipt_status', 'inconnu')} · "
            f"catalogue courant : "
            f"{'OUI' if safe_data_audit.get('alinasync_restore_receipt_matches_active_catalog') else 'NON'}.",
            f"- Motif de l’audit : {safe_data_audit.get('physical_audit_reason') or safe_data_audit.get('reason') or 'aucun'}.",
            "- Cette vérification d’intégrité ne constitue pas une preuve de PnL.",
        ])
        for dataset_id in safe_data_audit.get("missing_sample", [])[:20]:
            report_lines.append(
                "- Exemple de shard absent : " + json.dumps(str(dataset_id), ensure_ascii=False)
            )
        for rejected in safe_data_audit.get("rejected_sample", [])[:20]:
            if isinstance(rejected, Mapping):
                report_lines.append(
                    "- Exemple de rejet : " + json.dumps(
                        {"dataset_id": rejected.get("dataset_id"), "reason": rejected.get("reason")},
                        ensure_ascii=False, sort_keys=True,
                    )
                )
    report_lines.extend(
        [
            "",
            "## Interprétation",
            "",
            "Une suite verte valide le comportement logiciel couvert, pas la rentabilité. "
            "Aucune stratégie n'est déclarée meilleure sans un freeze valide et des preuves "
            "comparables en validation, OOS et forward. Les scénarios de capital restent diagnostics.",
            "",
        ]
    )
    (report_dir / "RAPPORT.md").write_text("\n".join(report_lines), encoding="utf-8")
    html_report = _write_html_report(report_dir, summary)
    print(f"\nRAPPORT DÉTAILLÉ : {report_dir / 'RAPPORT.md'}", flush=True)
    print(f"RÉSULTAT JSON : {report_dir / 'resultat.json'}", flush=True)
    print(f"INTERFACE : {html_report}", flush=True)
    if preflight_only:
        final_verdict = (
            "pré-vérification prête; aucun test ni backtest lancé."
            if safe_data_audit and safe_data_audit.get("exact_sha256_verified")
            else "pré-vérification bloquée par l’audit SAFE; aucun test ni backtest lancé."
        )
    elif interruptions:
        final_verdict = "interrompu proprement; rapport complet écrit, aucun faux succès."
    elif failures:
        final_verdict = "ÉCHEC TESTS — consulter les journaux."
    else:
        final_verdict = "tests exécutés sans échec."
    print("VERDICT FINAL : " + final_verdict, flush=True)
    _open_report(html_report)
    if interruptions:
        return 130
    if safe_data_audit is not None and safe_data_audit.get("exact_sha256_verified") is not True:
        return 1
    return 1 if failures else 0




def _verified_economic_freeze_verdict() -> str:
    """Describe an already-passed independent proof without reviving a dollar gate."""
    return (
        "La preuve économique indépendante a passé les contrôles TRAIN, VALIDATION, OOS et "
        "FORWARD. Le repère journalier est informatif, pas une condition de validation."
    )


# Legacy local research (Codex/Claude): isolated opt-in, never the default SAFE path.
OBJECTIVE_USD_PER_DAY = 5.0  # historical display reference only; never a discovery/proof gate
PAPER_CAPITAL_USD = PAPER_EQUITY_USD  # fallback coherent with the canonical paper contract
REASON_LABELS = {
    "TRAIN_NOT_EXECUTABLE": (
        "aucun trade exécutable sur la période d'entraînement : la recherche n'a pas été lancée "
        "(détail des carnets refusés ci-dessous)"
    ),
    "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE": (
        "lot d'essais terminé ; aucune amélioration prouvée n'a été gelée"
    ),
    "NO_SAFE_LIVE_FORWARD_FILLS": (
        "aucun fill live causal n'est présent dans les shards SAFE; les snapshots historiques ne prouvent pas le forward"
    ),
    "NO_CAUSAL_L2_AT_OR_BEFORE_SIGNAL_WITHIN_30_SECONDS": (
        "aucun carnet L2 observé n'est disponible au moment du signal (ou dans les 30 secondes avant)"
    ),
    "NO_TRAIN_CANDIDATE_PASSED_GATES": "aucun candidat TRAIN n'a passé les contrôles économiques",
    "INSUFFICIENT_TEMPORAL_REPLAY_INPUTS": "pas assez de données temporelles pour séparer TRAIN, validation, OOS et forward",
    "INSUFFICIENT_DISTINCT_SIGNAL_DAYS": "les signaux leader ne couvrent pas assez de jours distincts pour séparer TRAIN, validation et OOS",
    "INSUFFICIENT_EVALUABLE_SIGNAL_DAYS": "trop peu de jours où un signal leader dispose d'un carnet L2 causal : aucun essai n'est lancé à vide, il faut accumuler des jours de fills ET de carnets",
    "INSUFFICIENT_REPLAY_INPUTS": "les cycles leader ou les carnets L2 exécutables manquent",
    "TEMPORAL_SPLIT_INVALID_AFTER_PURGE": "la séparation TRAIN/validation/OOS reste vide après la purge temporelle anti-fuite",
    "SAFE_PAYLOAD_ROWS_REJECTED": "des enregistrements SAFE ont été écartés car leur contenu est invalide ou non causal",
    "SAFE_WRAPPERS_REJECTED": "des enveloppes SAFE ne passent pas la vérification de contenu",
    "FILLS_OR_L2_MISSING": "les fills leader ou les carnets L2 vérifiés manquent",
    # 17/11/2026 : ce message disait « la limite de 200 USD », montant historique et inactif
    # (AGENTS.md). Le seuil réellement appliqué est MAX_GROSS_EXPOSURE_USD = capital paper ×
    # levier paper : il est donc lu de la constante, pour ne plus pouvoir diverger d'elle.
    "COPY_V21_PAPER_GROSS_EXPOSURE_LIMIT_EXCEEDED": (
        f"le réglage actuellement gelé dépasse la limite de {_LIMITE_EXPOSITION_USD:.0f} USD "
        "d'exposition brute paper (capital paper sans levier)"
    ),
}


def _human_reason(reason: object) -> str:
    raw = str(reason or "tous les contrôles sont passés")
    return REASON_LABELS.get(raw, raw.replace("_", " ").lower())


def _safe_copy_vault_exclusion_summary(inputs: Mapping[str, Any]) -> str:
    raw_count = inputs.get("safe_copy_vault_shards_not_used_for_pnl", 0)
    count = raw_count if type(raw_count) is int and raw_count >= 0 else 0
    if count == 0:
        return "aucun shard SAFE Copy-Vault de contexte exclu du replay économique"
    labels = {
        "copy_vault_positions": "positions",
        "copy_vault_selection": "sélection",
    }
    raw_by_family = inputs.get("safe_copy_vault_shards_not_used_for_pnl_by_family")
    by_family = raw_by_family if isinstance(raw_by_family, Mapping) else {}
    raw_inventory = inputs.get("safe_copy_vault_shards_not_used_for_pnl_inventory_by_family")
    inventory = raw_inventory if isinstance(raw_inventory, Mapping) else {}
    details: list[str] = []
    for family, value in sorted(by_family.items()):
        if type(value) is not int or value <= 0:
            continue
        label = labels.get(str(family), str(family))
        evidence = inventory.get(family)
        if not isinstance(evidence, Mapping):
            details.append(
                f"{value:,} {label} au catalogue; présence locale non vérifiée"
            )
            continue
        total = evidence.get("catalogue_shards")
        total = total if type(total) is int and total >= 0 else value
        verified = evidence.get("local_files_sha256_verified")
        present = evidence.get("local_files_present_unverified")
        missing = evidence.get("local_files_missing")
        unsafe = evidence.get("local_files_unsafe")
        if type(verified) is int and verified >= 0:
            detail = (
                f"{verified:,}/{total:,} {label} shards locaux vérifiés par SHA-256"
            )
            if type(present) is int and present > 0:
                detail += f"; {present:,} présents non vérifiés"
            if type(missing) is int and missing > 0:
                detail += f"; {missing:,} absents"
            if type(unsafe) is int and unsafe > 0:
                detail += f"; {unsafe:,} chemins refusés"
        else:
            local_present = present if type(present) is int and present >= 0 else 0
            absent = missing if type(missing) is int and missing >= 0 else 0
            detail = (
                f"{local_present:,}/{total:,} {label} fichiers locaux repérés "
                f"({absent:,} absents; SHA-256 non vérifié)"
            )
        details.append(detail)
    details = [detail.replace(",", " ") for detail in details]
    suffix = f" ({', '.join(details)})" if details else ""
    return (
        f"{count:,} shards SAFE du catalogue hors replay économique{suffix}"
        .replace(",", " ")
        + "; snapshots HTTP horodatés à réception, pas des événements PnL"
    )


def _safe_scan_progress_counts(message: str) -> dict[str, int] | None:
    """Parse only completed exact-hash progress, never manifest preparation counts."""
    if not message.startswith("Audit SAFE exact"):
        return None
    numbers = [int(value.replace(",", "")) for value in re.findall(r"\d[\d,]*", message)]
    if len(numbers) < 2:
        return None
    verified, expected = numbers[:2]
    if verified < 0 or expected < 0 or verified > expected:
        return None
    return {"safe_verified_assets": verified, "safe_expected_assets": expected}


def _historical_coverage_text(inputs: Mapping[str, Any]) -> str:
    raw = inputs.get("historical_coverage_audit")
    coverage = raw if isinstance(raw, Mapping) else {}
    expected = coverage.get("expected_release_count")
    audited = coverage.get("audited_release_count")
    receipts = coverage.get("durable_receipt_release_count")
    missing_receipts = coverage.get("missing_durable_receipt_tags")
    without_audit = coverage.get("receipt_without_backfill_audit_tags")
    if type(expected) is not int or type(audited) is not int:
        return "Audit de backfill historique : reçu ou couverture non mesuré."
    receipt_text = (
        f"; {receipts:,}/{expected:,} reçus durables de collecte"
        if type(receipts) is int else ""
    )
    missing_count = (
        len(missing_receipts)
        if isinstance(missing_receipts, list)
        else max(0, expected - (receipts if type(receipts) is int else 0))
    )
    no_audit_count = (
        len(without_audit)
        if isinstance(without_audit, list)
        else max(0, expected - audited - missing_count)
    )
    return (
        f"Audit de backfill historique : {audited:,}/{expected:,} releases SAFE "
        f"avec un rapport exploitable{receipt_text}; {no_audit_count:,} reçu(s) sans audit de backfill "
        f"et {missing_count:,} sans reçu durable. Ce compteur concerne la preuve de couverture, "
        "pas le nombre de shards locaux présents."
    ).replace(",", " ")


def _payload_rejection_text(inputs: Mapping[str, Any]) -> str:
    raw = inputs.get("payload_audit")
    payload_audit = raw if isinstance(raw, Mapping) else {}
    labels = {
        "INVALID_OR_NONCAUSAL_L2_REJECTED": "carnets L2 invalides ou non causaux",
        "INVALID_OR_INCOMPLETE_FILL_REJECTED": "fills invalides ou incomplets",
        "FILL_LIST_INVALID": "listes de fills invalides",
        "SNAPSHOT_FAMILY_FLAG_MISMATCH": (
            "trames userFills sans marqueur isSnapshot valide pour leur famille, exclues"
        ),
    }
    return "; ".join(
        f"{count:,}".replace(",", " ") + " "
        + labels.get(str(reason), str(reason).replace("_", " ").lower())
        for reason, count in payload_audit.items()
        if type(count) is int and count > 0
    ) or "aucun enregistrement rejeté"


def _read_leader_review_history(root: Path) -> dict[str, Any]:
    from hl_observer.research.leader_review_ledger import (
        default_leader_review_path,
        summarize_leader_reviews,
    )

    return summarize_leader_reviews(default_leader_review_path(root))


def _write_economic_html_report(report_dir: Path, summary: dict[str, Any]) -> Path:
    """Write a plain-French dashboard from the exact machine-readable result."""
    economic = dict(summary.get("economic_result") or {})
    current = dict(summary.get("current_copy_vault") or {})
    historical = dict(summary.get("historical_replay") or {})
    history = list(summary.get("improvement_history") or [])
    inputs = dict(summary.get("safe_inputs") or {})
    status = str(summary.get("status") or "UNKNOWN")
    live = dict(summary.get("live") or {})
    review_history = dict(summary.get("leader_review_history") or {})
    review_receipts = review_history.get("recent_receipts")
    review_receipts = review_receipts if isinstance(review_receipts, list) else []

    def review_provenance_html(row: Mapping[str, Any]) -> str:
        assets = row.get("safe_evidence_assets")
        assets = [item for item in assets if isinstance(item, Mapping)] if isinstance(assets, list) else []
        if not assets:
            return "<span>aucune provenance SAFE liée</span>"
        shown = assets[:20]
        details = []
        for asset in shown:
            fields = (
                ("Famille", asset.get("family")),
                ("Dataset", asset.get("dataset_id")),
                ("SHA‑256 shard", asset.get("sha256")),
                ("SHA‑256 catalogue", asset.get("source_catalog_sha256")),
                ("Release", asset.get("release_tag")),
                ("Asset", asset.get("release_asset")),
                ("Manifeste", asset.get("manifest_path")),
                ("Taille", f"{asset.get('bytes')} octets" if type(asset.get("bytes")) is int else None),
            )
            rendered = " · ".join(
                f"<b>{html.escape(label)}</b> {html.escape(str(value))}"
                for label, value in fields if value is not None
            )
            details.append(f"<li>{rendered}</li>")
        omitted = len(assets) - len(shown)
        if omitted:
            details.append(
                f"<li>{omitted} source(s) supplémentaires dans le registre JSONL complet.</li>"
            )
        return (
            f"<details><summary>{len(assets)} source(s) SAFE liées à l’inventaire</summary>"
            f"<ul>{''.join(details)}</ul></details>"
        )

    def review_findings_html(row: Mapping[str, Any]) -> str:
        sections = []
        for key, label in (("favorable", "Éléments favorables"), ("counterevidence", "Contre-évidence")):
            findings = row.get(key)
            findings = [item for item in findings if isinstance(item, Mapping)] if isinstance(findings, list) else []
            entries = []
            for item in findings[:20]:
                finding_key = item.get("finding_key")
                summary_text = item.get("summary")
                refs = item.get("evidence_refs")
                refs = [ref for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else []
                description = " — ".join(
                    html.escape(str(value)) for value in (finding_key, summary_text) if value is not None
                ) or "élément sans description"
                if refs:
                    description += " · références : " + html.escape(", ".join(refs[:10]))
                    if len(refs) > 10:
                        description += f" (+{len(refs) - 10} références)"
                entries.append(f"<li>{description}</li>")
            omitted = row.get(f"{key}_omitted_count")
            if type(omitted) is int and omitted > 0:
                entries.append(f"<li>{omitted} élément(s) dans le reçu JSONL complet.</li>")
            if entries:
                sections.append(f"<b>{label}</b><ul>{''.join(entries)}</ul>")

        unknowns = row.get("unknowns")
        unknowns = [item for item in unknowns if isinstance(item, str)] if isinstance(unknowns, list) else []
        omitted_unknowns = row.get("unknowns_omitted_count")
        if unknowns or (type(omitted_unknowns) is int and omitted_unknowns > 0):
            entries = [f"<li>{html.escape(item)}</li>" for item in unknowns[:20]]
            if type(omitted_unknowns) is int and omitted_unknowns > 0:
                entries.append(f"<li>{omitted_unknowns} inconnue(s) dans le reçu JSONL complet.</li>")
            sections.append(f"<b>Inconnues</b><ul>{''.join(entries)}</ul>")

        falsification = row.get("falsification_condition")
        if isinstance(falsification, str) and falsification:
            sections.append(
                "<b>Condition de réfutation</b><p>" + html.escape(falsification) + "</p>"
            )
        if not sections:
            return "<span>synthèse consultative non fournie</span>"
        return "<details><summary>Ouvrir la synthèse consultative</summary>" + "".join(sections) + "</details>"

    review_rows = "".join(
        "<tr>"
        f"<td>{html.escape(str(row.get('reviewed_at_utc') or '—'))}</td>"
        f"<td>{html.escape(str(row.get('leader_id') or '—'))}</td>"
        f"<td>{html.escape(str(row.get('outcome') or '—'))}</td>"
        f"<td>{html.escape(str(row.get('as_of_ms') if row.get('as_of_ms') is not None else '—'))}</td>"
        f"<td>{html.escape(str(row.get('review_status') or 'UNKNOWN'))}</td>"
        f"<td>{html.escape(', '.join(str(code) for code in (row.get('issues') or [])) or 'aucun')}</td>"
        f"<td>{review_findings_html(row)}</td>"
        f"<td>{review_provenance_html(row)}</td>"
        "</tr>"
        for row in review_receipts if isinstance(row, Mapping)
    )
    if review_history.get("status") == "INVALID":
        review_history_html = (
            "<section class='hero'><h2>Revues des leaders et incidents</h2>"
            "<p class='status bad'>Registre invalide — aucune revue n’est considérée fiable.</p>"
            f"<p>{html.escape(str(review_history.get('error') or 'Erreur de registre inconnue'))}</p>"
            f"<p class='path'>{html.escape(str(review_history.get('ledger_path') or ''))}</p></section>"
        )
    elif review_history.get("status") == "EMPTY":
        review_history_html = (
            "<h2>Revues des leaders et incidents</h2>"
            "<p>Aucune revue durable enregistrée. Cela ne signifie pas qu’aucun incident n’existe.</p>"
            f"<p class='path'>{html.escape(str(review_history.get('ledger_path') or ''))}</p>"
        )
    elif review_history.get("status") == "AVAILABLE":
        review_history_html = (
            "<h2>Revues des leaders et incidents</h2>"
            f"<p>{int(review_history.get('receipt_count') or 0)} reçus conservés · "
            f"{int(review_history.get('reviewable_count') or 0)} revues consultatives mesurables · "
            f"{int(review_history.get('unmeasurable_count') or 0)} non mesurables · "
            f"{int(review_history.get('incident_count') or 0)} incidents/questions.</p>"
            + (
                "<table><thead><tr><th>Date</th><th>Leader</th><th>Issue observée</th><th>As-of (ms)</th>"
                "<th>État</th><th>Incidents / inconnues</th><th>Synthèse consultative</th>"
                "<th>Provenance SAFE</th></tr></thead>"
                f"<tbody>{review_rows}</tbody></table>"
                if review_rows else "<p>Aucune revue récente à afficher.</p>"
            )
            + "<p class='muted'>Ces revues restent consultatives. Le journal rattache les références aux "
            "hashes de l’inventaire SAFE; il ne rehash pas lui-même les octets des shards et ne prouve pas le PnL.</p>"
            + f"<p class='path'>{html.escape(str(review_history.get('ledger_path') or ''))}</p>"
        )
    else:
        review_history_html = (
            "<h2>Revues des leaders et incidents</h2>"
            "<p class='status warn'>Registre non consulté; son contenu reste inconnu.</p>"
        )
    auto_refresh = "<meta http-equiv='refresh' content='2'>" if live.get("active") is True else ""
    status_class = "ok" if status == "PROVEN" else (
        "warn" if status in {
            "PROMISING", "MORE_DATA", "UNMEASURABLE", "PREFLIGHT_ONLY", "RUNNING",
            "SEARCH_RUNNING", "DATASET_CHANGED", "INTERRUPTED", "SEARCH_SPACE_EXHAUSTED",
        } else "bad"
    )
    def value(source: Mapping[str, Any], segment: str) -> float | None:
        row = source.get(segment) if isinstance(source.get(segment), dict) else {}
        value = row.get("daily_mean_net_pnl_usd")
        return None if value is None else float(value)
    def display(number: float | None) -> str:
        try:
            measured = float(number)
        except (TypeError, ValueError, OverflowError):
            return "non mesurable"
        return "non mesurable" if not math.isfinite(measured) else f"{measured:+.4f} USD/jour"
    def latest(source: Mapping[str, Any]) -> float | None:
        for segment in ("forward", "oos", "validation", "train"):
            measured = value(source, segment)
            if measured is not None:
                return measured
        return None
    current_daily = latest(current)
    current_approximation = (
        dict(current.get("approximation"))
        if isinstance(current.get("approximation"), Mapping) else {}
    )
    approximate_daily = current_approximation.get("daily_net_usd")
    current_display_daily = (
        current_daily if current_daily is not None
        else float(approximate_daily) if approximate_daily is not None else None
    )
    candidate_daily = latest(economic)
    historical_best = (
        dict(historical.get("best_candidate"))
        if isinstance(historical.get("best_candidate"), Mapping) else {}
    )
    historical_baseline = (
        dict(historical.get("baseline"))
        if isinstance(historical.get("baseline"), Mapping) else {}
    )
    candidate_is_historical = False
    if candidate_daily is None and historical_best.get("daily_net_pnl_usd") is not None:
        candidate_daily = float(historical_best["daily_net_pnl_usd"])
        candidate_is_historical = True
    best_candidate = economic.get("best_candidate") if isinstance(economic.get("best_candidate"), Mapping) else {}
    best_train = best_candidate.get("train") if isinstance(best_candidate.get("train"), Mapping) else {}
    baseline_train = economic.get("baseline_train") if isinstance(economic.get("baseline_train"), Mapping) else {}
    baseline_stats = baseline_train.get("statistics") if isinstance(baseline_train.get("statistics"), Mapping) else {}
    baseline_mean = baseline_train.get("active_day_mean_net_pnl_usd")
    if baseline_mean is None:
        baseline_mean = baseline_stats.get("mean_net_pnl_usd_per_active_day")
    candidate_train_mean = best_train.get("active_day_mean_net_pnl_usd")
    if candidate_train_mean is None:
        candidate_train_mean = best_train.get("daily_mean_net_pnl_usd")
    if candidate_train_mean is not None:
        candidate_daily = float(candidate_train_mean)
    improvement = (
        candidate_daily - current_daily
        if candidate_daily is not None and current_daily is not None else None
    )
    if candidate_train_mean is not None and baseline_mean is not None:
        improvement = float(candidate_train_mean) - float(baseline_mean)
    if improvement is None and historical.get("improvement_usd_per_day") is not None:
        improvement = float(historical["improvement_usd_per_day"])
    history_rows = []
    for row in reversed(history[-20:]):
        comparison = row.get("comparison") if isinstance(row.get("comparison"), Mapping) else {}
        history_rows.append(
            "<tr>"
            f"<td>{html.escape(str(row.get('run_id') or ''))}</td>"
            f"<td>{html.escape(str(row.get('classification') or ''))}</td>"
            f"<td>{display(row.get('baseline_daily_net_usd'))}</td>"
            f"<td>{display(row.get('candidate_daily_net_usd'))}</td>"
            f"<td>{display(row.get('improvement_usd_per_day'))}</td>"
            f"<td>{display(comparison.get('improvement')) if comparison.get('metric') == 'BONFERRONI_LCB_USD_PER_ACTIVE_TRAIN_DAY' else 'non mesurable'}</td>"
            f"<td>{'OUI' if row.get('economically_proven') is True else 'NON'}</td>"
            "</tr>"
        )
    proven = economic.get("economically_proven") is True
    pnl_uplift_freeze_count = int(
        live.get(
            "pnl_uplift_freeze_count",
            economic.get("pnl_uplift_freeze_count", 0),
        )
        or 0
    )
    frozen = (
        economic.get("freeze_created") is True
        or pnl_uplift_freeze_count > 0
        or historical.get("improvement_found") is True
    )
    last_trial = live.get("last_trial") if isinstance(live.get("last_trial"), Mapping) else {}
    progress_count = live.get("candidates_tested", economic.get("candidates_tested", 0)) or 0
    search_bound = live.get("search_space_upper_bound", economic.get("search_space_upper_bound"))
    elapsed = live.get("elapsed_seconds")
    elapsed_display = f"{float(elapsed):,.0f} s" if elapsed is not None else "—"
    verified_assets_display = live.get("safe_verified_assets", inputs.get("verified_assets", 0))
    expected_assets_display = live.get("safe_expected_assets", inputs.get("expected_safe_shards", 0))
    unique_fills_display = live.get("safe_unique_fills", inputs.get("unique_fills", 0))
    unique_books_display = live.get("safe_unique_books", inputs.get("unique_books", 0))
    verified_hashes_recomputed = int(inputs.get("hashes_recomputed") or 0)
    verified_hashes_reused = int(inputs.get("cached_hashes_reused_after_stat_match") or 0)
    catalog_status_display = str(inputs.get("safe_catalog_status") or "audit en cours")
    missing_shards_display = inputs.get("missing_shards")
    signal_coverage = (
        dict(economic.get("signal_coverage"))
        if isinstance(economic.get("signal_coverage"), Mapping) else {}
    )
    signal_day_count = signal_coverage.get("distinct_utc_days")
    signal_day_minimum = signal_coverage.get("minimum_utc_days_required")
    signal_span = signal_coverage.get("signal_span_hours")
    signal_span_text = (
        f"{float(signal_span):,.3f}".replace(",", " ").replace(".", ",")
        if isinstance(signal_span, (int, float)) else "non mesurable"
    )
    aligned_add_signals = economic.get("temporally_aligned_add_signals")
    aligned_add_signals_text = (
        f"{aligned_add_signals:,}"
        if type(aligned_add_signals) is int and aligned_add_signals >= 0
        else "non mesurable"
    )
    historical_coverage_text = _historical_coverage_text(inputs)
    payload_rejection_text = _payload_rejection_text(inputs)
    safe_exclusion_summary = _safe_copy_vault_exclusion_summary(inputs)
    partial_shards_display = int(inputs.get("partial_shards_excluded") or 0)
    reason_display = (
        str(live.get("message") or "campagne active; aucun verdict final")
        if status in {"RUNNING", "SEARCH_RUNNING"} and not economic.get("reason")
        else _human_reason(economic.get("reason"))
    )
    improvement_note = (
        "gain moyen TRAIN face au baseline TRAIN, sur la même sélection SAFE; résultat exploratoire"
        if candidate_train_mean is not None and baseline_mean is not None
        else "écart contre le Copy‑Vault actuel, comparable seulement sur le même segment"
    )
    # --- Baromètre d'amélioration (ultra simple + détaillé, pensé pour un débutant) ---
    def _baro_nb(value: Any) -> float | None:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return None
        return out if out == out else None  # écarte NaN

    _baro_cur = _baro_nb(current_daily)
    _baro_cand = _baro_nb(candidate_daily)
    # % vers une amélioration : où en est le meilleur candidat vs le niveau actuel.
    # 100% = on égale l'actuel ; >100% = on fait MIEUX (amélioration). Base positive uniquement.
    if _baro_cur is not None and _baro_cand is not None:
        if _baro_cur > 0:
            _baro_pct = max(0.0, _baro_cand / _baro_cur * 100.0)
        elif _baro_cand > 0:
            _baro_pct = 100.0
        else:
            _baro_pct = 0.0
    else:
        _baro_pct = None
    _baro_mieux = _baro_cur is not None and _baro_cand is not None and _baro_cand > _baro_cur
    if _baro_pct is None:
        _baro_fill, _baro_cls = 6.0, "warn"
        _baro_titre = "⏳ Mesure en cours"
        _baro_msg = ("Le labo n'a pas encore assez de données pour comparer. Laisse-le tourner : "
                     "il analyse le passé en continu et affinera ce baromètre tout seul.")
    elif _baro_mieux:
        _baro_gain = _baro_cand - _baro_cur
        _baro_mieux_pct = ((_baro_cand / _baro_cur - 1.0) * 100.0) if _baro_cur > 0 else None
        _baro_fill, _baro_cls = 100.0, "ok"
        _baro_titre = "✅ On a trouvé MIEUX que la stratégie actuelle !"
        _pct_txt = f" (+{_baro_mieux_pct:.0f}%)" if _baro_mieux_pct is not None else ""
        _baro_msg = (f"Le meilleur candidat gagnerait <b>{display(_baro_cand)}</b> par jour, soit "
                     f"<b>+{display(_baro_gain)} par jour de plus</b> que la stratégie actuelle{_pct_txt}. "
                     "⚠️ C'est encore un résultat d'<b>entraînement</b> : il doit passer les tests de preuve "
                     "(VALIDATION → OOS → FORWARD) avant d'être gelé et mis sur le moteur.")
    else:
        _baro_fill = min(99.0, _baro_pct)
        _baro_cls = "accent"
        _baro_titre = f"🔎 En recherche — {_baro_pct:.0f}% du niveau actuel"
        _baro_msg = (f"Le meilleur candidat du moment atteint <b>{_baro_pct:.0f}%</b> du gain de la stratégie "
                     "actuelle. Il faut <b>dépasser 100%</b> pour une amélioration. Le labo essaie "
                     "automatiquement de nouvelles idées pour y arriver.")
    _baro_configs = int(economic.get("candidates_tested") or 0) + int(historical.get("trial_count") or 0)
    _baro_gels = int(summary.get("pnl_uplift_freeze_count") or 0) or len(history)
    if history:
        _hist_li = []
        for _h in history[-8:][::-1]:
            if not isinstance(_h, Mapping):
                continue
            _hd = (_h.get("daily_net_pnl_usd") or _h.get("daily_mean_usd_per_active_day")
                   or _h.get("improvement_usd_per_day"))
            _hw = _h.get("frozen_at_utc") or _h.get("updated_at_utc") or _h.get("trial_number")
            _hist_li.append(
                f"<li><b>{display(_baro_nb(_hd))} / jour</b> "
                f"<span class='muted'>· {html.escape(str(_hw if _hw is not None else '—'))}</span></li>"
            )
        _hist_lisible = any(
            isinstance(_h, Mapping) and _baro_nb(
                _h.get("daily_net_pnl_usd") or _h.get("daily_mean_usd_per_active_day")
                or _h.get("improvement_usd_per_day")) is not None
            for _h in history[-8:]
        )
        _baro_hist = (
            "<p class='sub'><b>Historique des améliorations gelées</b> — chaque palier est un gain "
            "prouvé qui a remplacé l'ancien sur le moteur :</p><ul class='hist'>"
            + "".join(_hist_li) + "</ul>"
        ) if _hist_li and _hist_lisible else (
            f"<p class='sub'><b>Historique :</b> {len(_hist_li)} palier(s) anciens enregistrés, dont le gain "
            "n'est plus mesurable sur les données actuelles (réglages d'entraînement d'avant, jamais prouvés).</p>"
        ) if _hist_li else ""
    else:
        _baro_hist = ("<p class='sub'>Aucune amélioration gelée pour l'instant — ce sera le "
                      "<b>1<sup>er</sup> palier</b> dès que le labo prouvera une stratégie meilleure.</p>")
    target = report_dir / "RAPPORT.html"
    live_active = live.get("active") is True
    verdict_oui = bool(proven)
    # --- Pourquoi rien n'est mesurable : la sonde d'exécutabilité du segment TRAIN (jamais « à vide »).
    _sonde = economic.get("train_executability")
    _diagnostic_html = ""
    if isinstance(_sonde, Mapping) and _sonde.get("executable") is False:
        _explications = _sonde.get("explications") if isinstance(_sonde.get("explications"), Mapping) else {}
        _refus = _sonde.get("refus_par_motif") if isinstance(_sonde.get("refus_par_motif"), Mapping) else {}
        _lignes_refus = "".join(
            f"<li><b>{int(_nombre):,}</b> × {html.escape(str(_explications.get(_motif, _motif)))}</li>"
            for _motif, _nombre in _refus.items()
            if isinstance(_nombre, int) and not isinstance(_nombre, bool)
        )
        # Carte de collecte : les coins avec le plus de signaux non exécutables = ce qu'il faut collecter.
        _cibles = _sonde.get("coins_a_collecter") if isinstance(_sonde.get("coins_a_collecter"), list) else []
        _lignes_cibles = "".join(
            f"<li><code>{html.escape(str(_c.get('coin')))}</code> — <b>{int(_c.get('non_executables') or 0):,}</b> "
            f"signaux sans carnet exploitable "
            f"<span class='muted'>({html.escape(str((_explications.get(_c.get('motif_principal')) or _c.get('motif_principal')) or '—'))})</span></li>"
            for _c in _cibles[:15] if isinstance(_c, Mapping) and _c.get("coin")
        )
        _html_cibles = (
            "<p class='sub'><b>Coins à collecter en priorité</b> (le plus de signaux bloqués d'abord) — "
            "c'est la carte que suit <code>tools/generer_coins_lanes.py</code> :</p>"
            f"<ul>{_lignes_cibles}</ul>"
        ) if _lignes_cibles else ""
        _diagnostic_html = (
            "<section class='verdict bad'>"
            "<p class='big'>🚫 Aucun trade exécutable : la recherche n'a pas été lancée</p>"
            f"<p>Sur les <b>{int(_sonde.get('signaux_train') or 0):,}</b> signaux de la période d'entraînement, "
            "<b>aucun</b> ne peut être rejoué avec les règles d'exécution du moteur. Lancer des essais "
            "n'aurait rien mesuré : ils auraient tous affiché « non mesurable ».</p>"
            + (f"<p class='sub'><b>Carnets refusés, par motif :</b></p><ul>{_lignes_refus}</ul>" if _lignes_refus else "")
            + _html_cibles
            + "<p class='sub'><b>Ce qu'il faut :</b> laisser tourner les collecteurs corrigés le 12/11/2026 — "
            "ils enregistrent maintenant l'identité de connexion et la capacité de chaque carnet. Les carnets "
            "collectés avant cette date ne pourront jamais servir à exécuter un trade. Le labo redeviendra "
            "mesurable après plusieurs jours de collecte continue.</p></section>"
        )
    # Le chiffre du réglage actuel n'est « prouvé » que s'il a été rejoué et validé ; sinon on le dit.
    if current_daily is None and approximate_daily is not None:
        _libelle_actuel = ("ancienne estimation d'entraînement, NON prouvée : le réglage gelé n'a pas pu "
                           "être rejoué sur les données et le capital actuels")
    elif current.get("economically_proven") is True:
        _libelle_actuel = "ce que la meilleure stratégie prouvée rapporte aujourd'hui"
    elif current_daily is not None:
        _libelle_actuel = "mesuré sur les données actuelles, pas encore prouvé"
    else:
        _libelle_actuel = "non mesurable sur les données actuelles"
    _essais_de_ce_passage = economic.get("trials_this_run")
    # --- Decomposition du LCB (pourquoi il est la ou il est, et la cible de donnees).
    def _num_or_none(value: Any) -> float | None:
        return (
            float(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)) else None
        )
    lcb_mean = _num_or_none(last_trial.get("daily_mean_usd_per_active_day"))
    lcb_value = _num_or_none(last_trial.get("daily_lcb_usd_per_active_day"))
    _lcb_days = last_trial.get("active_day_count")
    lcb_days = int(_lcb_days) if isinstance(_lcb_days, int) and not isinstance(_lcb_days, bool) and _lcb_days > 0 else None
    _lcb_trials = last_trial.get("bonferroni_trial_count")
    lcb_trials = int(_lcb_trials) if isinstance(_lcb_trials, int) and not isinstance(_lcb_trials, bool) and _lcb_trials > 0 else None
    lcb_margin = (lcb_mean - lcb_value) if (lcb_mean is not None and lcb_value is not None) else None
    # Jours actifs requis pour que le LCB franchisse zero, a moyenne/ecart-type courants.
    # z tenu fixe -> estimation conservatrice (z croit lentement, en sqrt(log essais)).
    lcb_days_target = None
    if lcb_mean is not None and lcb_margin is not None and lcb_days is not None and lcb_mean > 0 and lcb_margin > 0:
        lcb_days_target = int(lcb_days * (lcb_margin / lcb_mean) ** 2) + 1
    # Diagnostic #8 (exploratoire, PAS le verdict) : candidats scoreables + LCB
    # sous une famille de test restreinte a eux (cette campagne).
    _scoreable = last_trial.get("campaign_scoreable_count")
    scoreable_count = (
        int(_scoreable)
        if isinstance(_scoreable, int) and not isinstance(_scoreable, bool) else None
    )
    exploratory_scoreable_lcb = _num_or_none(
        last_trial.get("exploratory_scoreable_only_daily_lcb_usd")
    )
    # Plain-French one-line meaning for the headline status.
    status_plain = {
        "PROVEN": "Stratégie prouvée rentable sur données indépendantes.",
        "MEASURABLE": "Assez de données pour mesurer, résultat en cours d'évaluation.",
        "NON_MESURABLE": "Pas encore assez de données exploitables pour conclure — il faut continuer à collecter.",
        "NON_MEASURABLE": "Pas encore assez de données exploitables pour conclure — il faut continuer à collecter.",
        "UNMEASURABLE": "Pas encore assez de données exploitables pour conclure — il faut continuer à collecter.",
    }.get(status.upper(), "Analyse en cours.")
    verified_a = int(verified_assets_display or 0)
    expected_a = int(expected_assets_display or 0)
    pct_safe = (100.0 * verified_a / expected_a) if expected_a else 0.0
    causal_fills = economic.get("causal_live_fill_rows")
    causal_fills_txt = f"{int(causal_fills):,}" if type(causal_fills) is int else "non mesuré"

    def tile(label: str, value_html: str, hint: str = "") -> str:
        hint_html = f"<span class='hint'>{html.escape(hint)}</span>" if hint else ""
        return (
            f"<div class='tile'><span class='tile-label'>{html.escape(label)}</span>"
            f"<span class='tile-value'>{value_html}</span>{hint_html}</div>"
        )

    recent_trials = live.get("recent_trials")
    recent_trials = recent_trials if isinstance(recent_trials, list) else []
    feed_rows = []
    for ev in recent_trials[:30]:
        if not isinstance(ev, Mapping):
            continue
        pnl = ev.get("pnl")
        pnl_html = (
            f"<span class='{'ok' if pnl >= 0 else 'bad'}'>{pnl:+.4f} USD/j</span>"
            if isinstance(pnl, (int, float)) else "<span class='muted'>—</span>"
        )
        star = "⭐ " if ev.get("found") else ""
        feed_rows.append(
            f"<tr><td class='muted'>{html.escape(str(ev.get('ts') or ''))}</td>"
            f"<td>#{html.escape(str(ev.get('trial') or '—'))}</td>"
            f"<td>{star}{html.escape(str(ev.get('status') or '—'))}</td>"
            f"<td style='text-align:right'>{pnl_html}</td></tr>"
        )
    feed_html = (
        "<h2>Activité en direct (derniers essais)</h2>"
        "<p class='sub'>Ce que le labo vient de tester, du plus récent au plus ancien. "
        "⭐ = meilleure config trouvée (gelée, exploratoire).</p>"
        "<table><thead><tr><th>Heure</th><th>Essai</th><th>Résultat</th>"
        "<th style='text-align:right'>PnL/jour</th></tr></thead>"
        f"<tbody>{''.join(feed_rows)}</tbody></table>"
        if feed_rows else
        "<h2>Activité en direct</h2><p class='sub'>"
        + (
            "Aucun essai lancé : aucun trade n'est exécutable sur la période d'entraînement (voir plus haut)."
            if _diagnostic_html
            else f"{int(_essais_de_ce_passage):,} essais terminés pendant ce passage ; aucun n'a produit de "
                 "résultat mesurable."
            if isinstance(_essais_de_ce_passage, int) and not isinstance(_essais_de_ce_passage, bool)
            and _essais_de_ce_passage > 0 and not live_active
            else "En attente du premier essai…"
        )
        + "</p>"
    )

    html_content = (
        "<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        + auto_refresh
        + "<title>Labo CopyVault</title><style>"
        ":root{color-scheme:dark;--bg:#0b1322;--panel:#13203a;--panel2:#0f1a30;--line:#263a5c;"
        "--fg:#eaf1fb;--muted:#9bb0cd;--accent:#5bc8ff;--ok:#43d98b;--warn:#ffcf5c;--bad:#ff6d7f}"
        "*{box-sizing:border-box}body{font:16px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;"
        "margin:0;background:var(--bg);color:var(--fg)}"
        "main{max-width:980px;margin:auto;padding:24px 18px 64px}"
        "h1{font-size:1.5rem;margin:0 0 2px}h2{font-size:1.15rem;margin:34px 0 12px;"
        "padding-bottom:6px;border-bottom:1px solid var(--line)}h3{font-size:.95rem;margin:0 0 6px;color:var(--muted);"
        "font-weight:600;text-transform:uppercase;letter-spacing:.04em}"
        ".muted{color:var(--muted)}.sub{color:var(--muted);font-size:.9rem;margin:2px 0 0}"
        ".verdict{border-radius:16px;padding:22px 24px;margin:18px 0;border:1px solid var(--line);background:var(--panel)}"
        ".verdict.ok{border-color:#1f7a4d;background:linear-gradient(180deg,#0f2a1e,#13203a)}"
        ".verdict.bad{border-color:#7a2230;background:linear-gradient(180deg,#2a1118,#13203a)}"
        ".verdict .big{font-size:1.9rem;font-weight:800;margin:2px 0}"
        ".badge{display:inline-block;font-weight:700;font-size:.8rem;padding:3px 10px;border-radius:999px;"
        "letter-spacing:.05em}.badge.ok{background:#123a28;color:var(--ok)}"
        ".badge.warn{background:#3a3112;color:var(--warn)}.badge.bad{background:#3a1420;color:var(--bad)}"
        ".ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}"
        ".live{border-left:4px solid var(--accent);background:var(--panel2);border-radius:12px;padding:16px 18px;margin:16px 0}"
        ".live .stage{color:var(--accent);font-weight:700;text-transform:uppercase;letter-spacing:.04em;font-size:.82rem}"
        ".live .msg{font-size:1.1rem;margin:4px 0 8px}"
        ".tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:14px 0}"
        ".tile{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:3px}"
        ".tile-label{color:var(--muted);font-size:.8rem;text-transform:uppercase;letter-spacing:.04em}"
        ".tile-value{font-size:1.5rem;font-weight:700}.hint{color:var(--muted);font-size:.82rem}"
        ".bar{height:7px;border-radius:999px;background:#22314c;overflow:hidden;margin-top:6px}"
        ".bar>i{display:block;height:100%;background:var(--accent)}"
        ".cmp{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}"
        ".cmp .tile-value{font-size:1.35rem}"
        "details{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin:12px 0;padding:0 16px}"
        "details[open]{padding-bottom:12px}summary{cursor:pointer;padding:14px 0;font-weight:600}"
        "table{width:100%;border-collapse:collapse;font-size:.9rem}th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line)}"
        "th{color:var(--muted);font-weight:600}code{color:var(--accent);word-break:break-all}"
        "ul{padding-left:20px}li{margin:.4rem 0}.path{color:var(--muted);font-size:.82rem;word-break:break-all}"
        ".explique{background:var(--panel2);border:1px solid var(--accent);border-radius:16px;padding:18px 22px;margin:16px 0}"
        ".explique h2{margin:0 0 8px;border:none;font-size:1.15rem;color:var(--accent)}"
        ".explique p{margin:6px 0}.explique ol.etapes{counter-reset:e;list-style:none;padding-left:0;margin:10px 0}"
        ".explique ol.etapes>li{counter-increment:e;position:relative;padding:8px 0 8px 40px;border-bottom:1px solid var(--line)}"
        ".explique ol.etapes>li:last-child{border-bottom:none}"
        ".explique ol.etapes>li::before{content:counter(e);position:absolute;left:0;top:7px;width:26px;height:26px;"
        "border-radius:999px;background:var(--accent);color:#07131f;font-weight:800;display:grid;place-items:center}"
        ".explique .legende{margin:8px 0 0}.explique .legende li{margin:.35rem 0}"
        ".barometre{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px 22px;margin:18px 0}"
        ".barometre h2{margin-top:0;border:none}"
        ".baro-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:10px 0}"
        ".baro-box{background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:3px}"
        ".baro-l{color:var(--muted);font-size:.82rem;font-weight:600}"
        ".baro-v{font-size:1.8rem;font-weight:800}.baro-v small{font-size:.9rem;color:var(--muted);font-weight:600}"
        ".baro-titre{font-weight:800;font-size:1.1rem;margin:10px 0 6px}"
        ".baro-titre.ok{color:var(--ok)}.baro-titre.warn{color:var(--warn)}.baro-titre.accent{color:var(--accent)}"
        ".baro-bar{position:relative;height:26px;border-radius:999px;background:#22314c;overflow:hidden;margin:4px 0 10px}"
        ".baro-bar>i{display:block;height:100%;border-radius:999px;min-width:3px}"
        ".baro-bar>i.ok{background:linear-gradient(90deg,#2f9e63,#43d98b)}"
        ".baro-bar>i.accent{background:linear-gradient(90deg,#2b6fa0,#5bc8ff)}"
        ".baro-bar>i.warn{background:linear-gradient(90deg,#a07b24,#ffcf5c)}"
        ".baro-100{position:absolute;right:10px;top:5px;font-size:.74rem;color:#cfe0f5}"
        ".baro-counters{display:flex;flex-wrap:wrap;gap:16px;margin:8px 0;color:var(--muted);font-size:.92rem}"
        ".baro-counters b{color:var(--fg)}ul.hist{margin:6px 0 0}ul.hist li{margin:.3rem 0}"
        "@media(max-width:640px){.baro-grid{grid-template-columns:1fr}}"
        "</style></head><body><main>"
        # -- Header --
        "<h1>Laboratoire CopyVault</h1>"
        f"<p class='sub'>Run {html.escape(str(summary.get('run_id') or '—'))} · "
        f"HEAD <code>{html.escape(str(summary.get('head') or '—')[:12])}</code> · "
        f"maj {html.escape(str(live.get('updated_at_utc') or '—'))} · "
        f"{'🟢 en direct (rafraîchi 5 s)' if live_active else '⏸ session arrêtée (rapport final)'}</p>"
        # -- Explication simple (en clair, pour comprendre la page) --
        "<section class='explique'>"
        "<h2>🔬 À quoi sert ce laboratoire ? (en clair)</h2>"
        "<p>Ce laboratoire cherche <b>tout seul</b> la meilleure façon de <b>copier les bons traders</b> "
        "pour gagner de l'argent, en s'entraînant sur les <b>données passées</b> du marché. "
        "Tout est en <b>simulation (papier)</b> : <b>aucun ordre réel</b>, aucune clé, aucun risque d'argent.</p>"
        "<ol class='etapes'>"
        "<li><b>Il rejoue le passé.</b> Il reconstitue ce qu'auraient donné des milliers de stratégies — "
        "frais compris — sur de vraies données (carnets d'ordres, prix, trades des leaders, liquidations…).</li>"
        "<li><b>Il compare honnêtement.</b> Une stratégie n'est retenue que si elle <b>bat STRICTEMENT</b> "
        "la meilleure du moment, avec une <b>preuve statistique anti-chance</b> (pas de coup de bol).</li>"
        "<li><b>Il gèle la gagnante.</b> La meilleure stratégie prouvée est figée (« gelée ») et <b>mise sur le moteur</b>.</li>"
        "<li><b>Il recommence.</b> Dès qu'il en trouve une encore meilleure, il la gèle et remplace l'ancienne. "
        "La barre <b>monte toujours</b>. 🎯</li>"
        "</ol>"
        "<p class='sub'><b>Comment lire cette page :</b></p>"
        "<ul class='legende'>"
        "<li><b>Verdict</b> (juste en dessous) : a-t-on une stratégie <b>prouvée rentable</b> ? ✅ oui / ⏳ pas encore.</li>"
        "<li><b>Données collectées</b> : le « carburant ». Plus il y en a, plus les tests sont fiables.</li>"
        "<li><b>Rentabilité</b> : le meilleur candidat gagne-t-il <b>plus</b> que la stratégie actuelle ? "
        "C'est ce chiffre qu'on veut voir <b>monter</b>.</li>"
        "<li><b>TRAIN</b> = résultat d'entraînement (sert à chercher). Une stratégie n'est <b>« prouvée »</b> "
        "qu'après des tests indépendants (VALIDATION → OOS → FORWARD), comme un médicament testé plusieurs fois.</li>"
        "<li><b>LCB</b> = l'<b>estimation prudente</b> du gain (la fourchette basse, pas le chiffre optimiste) — "
        "pour ne jamais surestimer.</li>"
        "</ul>"
        "</section>"
        # -- Verdict --
        f"<section class='verdict {'ok' if verdict_oui else 'bad'}'>"
        f"<span class='badge {status_class}'>{html.escape(status)}</span>"
        f"<p class='big'>{'✅ Stratégie prouvée rentable' if verdict_oui else '⏳ Pas encore prouvée rentable'}</p>"
        f"<p>{html.escape(status_plain)}</p>"
        "<p class='sub'><b>But :</b> gagner un peu plus à chaque jour, chaque backtest et chaque replay. "
        "Pas de cible figée — la barre monte à chaque amélioration réellement prouvée.</p>"
        f"<p class='sub'><b>Pourquoi ce verdict :</b> {html.escape(reason_display)}</p></section>"
        + _diagnostic_html +
        # -- Baromètre d'amélioration (simple + détaillé) --
        "<section class='barometre'>"
        "<h2>📈 Est-ce qu'on va gagner plus ? (le baromètre)</h2>"
        "<p class='sub'>En une image : ce que rapporte la stratégie <b>actuelle</b>, ce que pourrait "
        "rapporter le <b>meilleur candidat</b>, et à quel point on est <b>proche de faire mieux</b>.</p>"
        "<div class='baro-grid'>"
        "<div class='baro-box'><span class='baro-l'>💼 Copy-Vault ACTUEL (sur le moteur)</span>"
        f"<span class='baro-v'>{display(current_display_daily)}<small> $/jour</small></span>"
        f"<span class='muted'>{html.escape(_libelle_actuel)}</span></div>"
        "<div class='baro-box'><span class='baro-l'>🧪 MEILLEUR candidat (à l'essai)</span>"
        f"<span class='baro-v'>{display(candidate_daily)}<small> $/jour</small></span>"
        "<span class='muted'>la meilleure idée trouvée par le labo, pas encore prouvée</span></div>"
        "</div>"
        f"<div class='baro-titre {_baro_cls}'>{_baro_titre}</div>"
        f"<div class='baro-bar'><i class='{_baro_cls}' style='width:{_baro_fill:.0f}%'></i>"
        "<span class='baro-100'>but : dépasser 100%</span></div>"
        f"<p>{_baro_msg}</p>"
        "<div class='baro-counters'>"
        f"<span>🔍 <b>{_baro_configs:,}</b> configurations analysées</span>"
        f"<span>📊 <b>{int(progress_count):,}</b> essais rejoués (temps réel)</span>"
        f"<span>🧊 <b>{_baro_gels:,}</b> amélioration(s) gelée(s)</span>"
        "</div>"
        + _baro_hist
        + "</section>"
        # -- Live --
        f"<div class='live'><div class='stage'>En direct · {html.escape(str(live.get('stage') or 'état du laboratoire'))}</div>"
        f"<div class='msg'>{html.escape(str(live.get('message') or 'Aucune activité en cours.'))}</div>"
        f"<p class='sub'>Durée de session {html.escape(elapsed_display)} · essais testés {int(progress_count):,}"
        f"{(' / ' + format(int(search_bound), ',')) if search_bound is not None else ''} · "
        f"dernier essai #{html.escape(str(last_trial.get('trial_number') or '—'))} ({html.escape(str(last_trial.get('status') or '—'))})</p></div>"
        # -- Live activity feed --
        + feed_html
        # -- Key metrics tiles --
        + "<h2>Données collectées (le carburant des backtests)</h2>"
        "<section class='tiles'>"
        + tile("Shards SAFE", f"{verified_a:,}<span class='hint'> / {expected_a:,}</span>",
               "fichiers de marché vérifiés (octets + SHA-256)")
        + f"<div class='tile'><span class='tile-label'>Couverture SAFE</span>"
          f"<span class='tile-value'>{pct_safe:.0f}%</span>"
          f"<div class='bar'><i style='width:{min(100.0,max(0.0,pct_safe)):.0f}%'></i></div></div>"
        + tile("Fills leaders", f"{int(unique_fills_display or 0):,}", "trades de leaders reconstruits")
        + tile("Carnets L2", f"{int(unique_books_display or 0):,}", "snapshots de carnet uniques")
        + tile("Fills causaux live", causal_fills_txt, "fills exploitables pour le replay (hors backfill)")
        + tile("Configs testées", f"{int(economic.get('candidates_tested') or 0) + int(historical.get('trial_count') or 0):,}",
               "paramétrages rejoués, coûts inclus")
        + "</section>"
        f"<p class='sub'>Catalogue : {html.escape(catalog_status_display)} · "
        f"shards locaux absents : {html.escape(str(missing_shards_display if missing_shards_display is not None else 'calcul…'))} · "
        f"shards PARTIAL exclus : {partial_shards_display:,} · "
        f"corpus complet : {'oui' if inputs.get('data_complete') is True else 'non' if inputs.get('data_complete') is False else 'calcul…'}</p>"
        + (
            f"<p class='sub'>Signaux leader : {int(signal_day_count):,} / {int(signal_day_minimum):,} jours UTC distincts · "
            f"fenêtre {signal_span_text} h · cycles {int(economic.get('metaorders') or 0):,} · "
            f"signaux ADD alignés au L2 (&lt;30 s) : {aligned_add_signals_text}</p>"
            if type(signal_day_count) is int and type(signal_day_minimum) is int else ""
        )
        # -- Comparison --
        + "<h2>Rentabilité : est-ce qu'on gagne plus qu'avant ?</h2>"
        "<section class='cmp'>"
        + tile("Copy-Vault actuel",
               f"{'≈ ' if current_daily is None and current_display_daily is not None else ''}{display(current_display_daily)}",
               f"{str(current.get('status') or 'non mesuré')} — {_human_reason(current.get('reason'))}")
        + tile("Meilleur candidat (TRAIN)", display(candidate_daily),
               str((historical.get('status') if candidate_is_historical else economic.get('status')) or 'non mesuré'))
        + tile("Amélioration mesurée", display(improvement), f"{improvement_note} — c'est ça qu'on veut voir monter")
        + "</section>"
        "<p class='sub'>⚠️ Le résultat TRAIN sert à la recherche : il ne vaut pas une preuve. Une stratégie "
        "n'est « prouvée » qu'après validation indépendante (VALIDATION / OOS / FORWARD).</p>"
        # -- Décomposition du LCB (#11 décomposer, #12 moyenne vs LCB, #13 projection) --
        + "<h2>Pourquoi le LCB est là où il est</h2>"
        "<p class='sub'>Le verdict « prouvé » exige que la borne basse (LCB) dépasse zéro. "
        "LCB = moyenne − marge statistique, et la marge rétrécit en √(jours actifs) : "
        "plus de jours actifs = barre plus facile à franchir, à stratégie égale.</p>"
        "<section class='tiles'>"
        + tile("Moyenne / jour", display(lcb_mean), "PnL moyen par jour actif (TRAIN)")
        + tile("LCB / jour", display(lcb_value), "borne basse — doit passer > 0 pour « prouvé »")
        + tile("Jours actifs n", (f"{lcb_days:,}" if lcb_days is not None else "—"),
               "le levier dominant (√n au dénominateur)")
        + tile("Marge statistique", display(lcb_margin), "moyenne − LCB = pénalité d'incertitude")
        + tile("Essais (Bonferroni)", (f"{lcb_trials:,}" if lcb_trials is not None else "—"),
               "chaque essai relève un peu la barre")
        + (
            tile("Cible : LCB > 0 vers", f"≈ {lcb_days_target:,} jours",
                 "à moyenne/écart-type actuels (z tenu fixe, estimation conservatrice)")
            if lcb_days_target is not None else
            tile("Cible LCB > 0", "—",
                 "moyenne encore ≤ 0 : améliorer d'abord la stratégie et les données")
        )
        + "</section>"
        + (
            "<p class='sub'>🔬 <b>Diagnostic exploratoire (#8, pas le verdict)</b> : "
            f"{scoreable_count if scoreable_count is not None else '—'} candidats scoreables "
            "(≥ 3 jours actifs) cette campagne ; sous une famille de test restreinte à eux, "
            f"le LCB serait {display(exploratory_scoreable_lcb)}. "
            "Informatif seulement — le verdict officiel reste conservateur (tous les essais comptés).</p>"
        )
        # -- Details (technical, collapsible) --
        + "<h2>Détails techniques</h2>"
        "<details><summary>Résultats par phase (TRAIN · VALIDATION · OOS · FORWARD)</summary>"
        "<table><thead><tr><th>Phase</th><th>Actuel</th><th>Candidat</th></tr></thead><tbody>"
        f"<tr><td>TRAIN</td><td>—</td><td>{display(value(economic, 'train'))}</td></tr>"
        f"<tr><td>VALIDATION</td><td>{display(value(current, 'validation'))}</td><td>{display(value(economic, 'validation'))}</td></tr>"
        f"<tr><td>OOS</td><td>{display(value(current, 'oos'))}</td><td>{display(value(economic, 'oos'))}</td></tr>"
        f"<tr><td>FORWARD</td><td>{display(value(current, 'forward'))}</td><td>{display(value(economic, 'forward'))}</td></tr>"
        "</tbody></table>"
        "<p class='sub'>TRAIN = réglage. VALIDATION/OOS/FORWARD = vérifications indépendantes jamais utilisées pour régler. "
        f"Candidat gelé : {'oui' if frozen else 'non'}. "
        f"<b>Hausses mesurées du PnL moyen TRAIN gelées :</b> {pnl_uplift_freeze_count} — "
        "exploratoires; le champion reste inchangé sans preuve indépendante.</p>"
        "</details>"
        "<details><summary>Replay historique de secours</summary>"
        f"<p>{int(historical.get('trial_count') or 0)} scénarios recalculés sur "
        f"{int(historical.get('source_trade_count') or 0)} trades exécutables conservés, couvrant "
        f"{int(historical.get('unique_filter_count') or 0)} sous-ensembles issus de "
        f"{int(historical.get('mechanism_count') or 0)} mécanismes. Baseline {display(historical_baseline.get('daily_net_pnl_usd'))} · "
        f"meilleur {display(historical_best.get('daily_net_pnl_usd'))} · écart {display(historical.get('improvement_usd_per_day'))}. "
        "Exploratoire TRAIN, jamais présenté comme preuve.</p></details>"
        "<details><summary>Historique des améliorations gelées</summary>"
        + (
            "<table><thead><tr><th>Run</th><th>État</th><th>Avant/j</th><th>Candidat/j</th><th>Gain</th><th>Gain LCB</th><th>Prouvé</th></tr></thead>"
            f"<tbody>{''.join(history_rows)}</tbody></table>"
            if history_rows else "<p>Aucun candidat amélioré gelé pour l'instant.</p>"
        )
        + "</details>"
        "<details><summary>Ce que ce run a réellement fait</summary><ul>"
        f"<li>{int(inputs.get('verified_assets') or 0):,} shards SAFE contrôlés (taille + identité locale) ; "
        f"{verified_hashes_recomputed:,} SHA-256 recalculés, {verified_hashes_reused:,} réutilisés.</li>"
        f"<li>{int(inputs.get('unique_fills') or 0):,} fills leaders uniques, {int(inputs.get('unique_books') or 0):,} carnets L2 uniques.</li>"
        f"<li>{int(economic.get('candidates_tested') or 0) + int(historical.get('trial_count') or 0):,} configurations rejouées (coûts + liquidité observée inclus).</li>"
        "<li>Recherche sur TRAIN uniquement.</li>"
        "<li>Aucune collecte réseau, aucun ordre, aucune clé privée, aucune transaction (PAPER / lecture seule).</li>"
        f"<li class='muted'>Contenu refusé : {html.escape(payload_rejection_text)}.</li>"
        f"<li class='muted'>{html.escape(historical_coverage_text)}</li>"
        f"<li class='muted'>Contexte SAFE hors replay : {html.escape(safe_exclusion_summary)}.</li>"
        "</ul></details>"
        + (review_history_html if review_history_html else "")
        + f"<p class='path'>Données machine complètes : {html.escape(str(report_dir / 'resultat.json'))}</p>"
        "</main></body></html>"
    )
    temporary = target.with_suffix(".html.partial")
    temporary.write_text(html_content, encoding="utf-8")
    os.replace(temporary, target)
    return target


def _write_economic_report_bundle(report_dir: Path, summary: dict[str, Any]) -> Path:
    """Atomically refresh the machine result and readable report during a run."""
    report_dir.mkdir(parents=True, exist_ok=True)
    summary["leader_review_history"] = _read_leader_review_history(ROOT)
    result_path = report_dir / "resultat.json"
    temporary = result_path.with_suffix(".json.partial")
    public_summary = dict(summary)
    safe = dict(public_summary.get("safe_inputs") or {})
    for key in [name for name in safe if str(name).startswith("_")]:
        safe.pop(key, None)
    public_summary["safe_inputs"] = safe
    temporary.write_text(
        json.dumps(public_summary, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, result_path)
    economic = dict(summary.get("economic_result") or {})
    inputs = dict(summary.get("safe_inputs") or {})
    live = dict(summary.get("live") or {})
    historical_coverage_text = _historical_coverage_text(inputs)
    payload_rejection_text = _payload_rejection_text(inputs)
    review_history = dict(summary.get("leader_review_history") or {})
    lines = [
        "# Laboratoire CopyVault — état en direct",
        "",
        f"- Run : `{summary.get('run_id')}` · HEAD `{summary.get('head')}`",
        f"- État : **{summary.get('status', 'UNKNOWN')}**",
        f"- Activité : {live.get('message', 'préparation')}",
        f"- Données SAFE : {inputs.get('verified_assets', 0)} / {inputs.get('expected_safe_shards', 0)} shards vérifiés; "
        f"{inputs.get('unique_fills', 0)} fills et {inputs.get('unique_books', 0)} carnets uniques.",
        f"- Contexte SAFE hors PnL : {_safe_copy_vault_exclusion_summary(inputs)}.",
        f"- {historical_coverage_text}",
        f"- Enregistrements refusés : {payload_rejection_text}.",
        f"- Revues leader : {review_history.get('status', 'UNKNOWN')} · "
        f"{review_history.get('receipt_count', 0)} reçus · "
        f"{review_history.get('incident_count', 0)} incidents/questions.",
        f"- Essais uniques : {economic.get('candidates_tested', 0)} · candidat retenu par le score conservateur (LCB) et gelé : "
        f"{'oui' if economic.get('freeze_created') else 'non'} · preuve économique : "
        f"{'oui' if economic.get('economically_proven') else 'non'} · hausses PnL TRAIN gelées : "
        f"{economic.get('pnl_uplift_freeze_count', 0)} (exploratoires).",
        "- Toute la recherche est PAPER / READ-ONLY; aucune collecte réseau ni aucun ordre.",
        "",
        "Le score TRAIN sert à la recherche uniquement. Une amélioration TRAIN gelée reste exploratoire "
        "jusqu'à validation indépendante et forward paper postérieur au gel.",
    ]
    md_path = report_dir / "RAPPORT.md"
    md_tmp = md_path.with_suffix(".md.partial")
    md_tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(md_tmp, md_path)
    return _write_economic_html_report(report_dir, summary)


def _local_safe_watch_fingerprint(root: Path, watch_files: list[str]) -> str:
    digest = hashlib.sha256()
    index_path = root / "catalog" / "DATA_INDEX.json"
    for path in [index_path, *(Path(value) for value in watch_files)]:
        digest.update(str(path).encode("utf-8", errors="replace"))
        try:
            stat = path.stat()
            digest.update(
                f"\0{stat.st_size}\0{stat.st_dev}\0{stat.st_ino}\0{stat.st_mtime_ns}\0{stat.st_ctime_ns}".encode()
            )
        except OSError:
            digest.update(b"\0MISSING")
    return digest.hexdigest()


def _decouverte_periodique(root: Path, *, maintenant: float | None = None, lancer=None) -> dict[str, object]:
    """27/11/2026 -- BOUCLE PERMANENTE du moteur de decouverte, dans la boucle continue du labo. La logique (rythme,
    sous-processus, report si la memoire manque, etat partage) vit dans ``tools/decouverte_copyvault.periodique`` : une
    seule regle pour la boucle du labo et pour ``decouverte_copyvault.py --en-continu``. Ne leve jamais."""
    try:
        import decouverte_copyvault as DC

        return DC.periodique(root, maintenant=maintenant, lancer=lancer)
    except Exception as erreur:  # noqa: BLE001 -- le moteur ne doit jamais interrompre la boucle du labo
        return {"lance": False, "raison": f"{type(erreur).__name__}: {erreur}"}


def _decouverte_pendant_l_attente(root: Path) -> None:
    """27/11/2026 : les ATTENTES du labo (pauses de 10 s jusqu'a des donnees neuves) ne remontaient jamais au tour de
    boucle : le moteur de decouverte n'y etait jamais relance. Meme controle, tres leger quand rien n'est du."""
    passage = _decouverte_periodique(root)
    if passage.get("lance"):
        print(f"[DECOUVERTE] moteur de decouverte relance pendant l'attente (code {passage.get('code')})", flush=True)


def _run_continuous_safe_lab(
    report_dir: Path, *, run_id: str, head: str, continuous: bool,
) -> int:
    from hl_observer.backtesting.copy_vault_local_lab import (
        _search_space_size,
        evaluate_current_copy_vault,
        load_improvement_history,
        materialize_safe_workspace,
        run_local_campaign,
    )
    from hl_observer.research.leader_review_ledger import default_leader_review_path

    start_monotonic = time.monotonic()
    recovery = ROOT / "runtime" / "recovery" / "full"
    workspace = report_dir / "workspace"
    persist_lock = threading.RLock()
    heartbeat_stop = threading.Event()
    history_error: str | None = None
    try:
        initial_history = load_improvement_history(ROOT)
    except (OSError, ValueError, TypeError) as exc:
        initial_history = []
        history_error = f"{type(exc).__name__}: {exc}"
    summary: dict[str, Any] = {
        "run_id": run_id, "head": head, "paper_read_only": True,
        "network_or_collection_started": False,
        "status": "RUNNING",
        "freeze_verdict": "Recherche TRAIN en cours; aucun résultat held-out n'est ouvert pendant la recherche.",
        "safe_inputs": {}, "current_copy_vault": {}, "historical_replay": {},
        "improvement_history": initial_history, "economic_result": {},
        "live": {
            "active": True, "stage": "INITIALISATION", "message": "préparation du labo local",
            "search_space_upper_bound": _search_space_size(), "candidates_tested": 0,
        },
    }

    def persist() -> None:
        with persist_lock:
            summary["live"]["elapsed_seconds"] = round(time.monotonic() - start_monotonic, 1)
            summary["live"]["updated_at_utc"] = datetime.now(UTC).isoformat()
            _write_economic_report_bundle(report_dir, summary)

    def update_summary(
        *, fields: Mapping[str, Any] | None = None,
        live: Mapping[str, Any] | None = None,
    ) -> None:
        with persist_lock:
            if fields:
                summary.update(fields)
            if live:
                summary["live"].update(live)

    def heartbeat() -> None:
        while not heartbeat_stop.wait(5):
            with persist_lock:
                active = summary.get("live", {}).get("active") is True
            if active:
                try:
                    persist()
                except (OSError, RuntimeError, TypeError, ValueError):
                    # The main thread reports and persists the underlying failure.
                    continue

    heartbeat_thread = threading.Thread(
        target=heartbeat, name="copy-vault-report-heartbeat", daemon=True,
    )

    print("ALINA SMART FLOW — LABORATOIRE CONTINU COPY-VAULT", flush=True)
    print("PAPER / READ-ONLY · vérification locale SAFE · aucun téléchargement · Ctrl+C pour arrêter.", flush=True)
    html_report = _write_economic_report_bundle(report_dir, summary)
    print(f"INTERFACE EN DIRECT : {html_report}", flush=True)
    _open_report(html_report)
    heartbeat_thread.start()
    last_scan_dashboard = 0.0
    last_scan_console = 0.0

    def on_scan_progress(message: str) -> None:
        nonlocal last_scan_dashboard, last_scan_console
        live_update: dict[str, Any] = {
            "stage": "VÉRIFICATION DES SHARDS SAFE COPY-VAULT", "message": message,
        }
        live_update.update(_safe_scan_progress_counts(message) or {})
        numbers = [int(value.replace(",", "")) for value in re.findall(r"\d[\d,]*", message)]
        if message.startswith("Reconstruction SAFE") and len(numbers) >= 5:
            live_update.update({
                "safe_reconstructed_assets": numbers[0], "safe_expected_assets": numbers[1],
                "safe_raw_frames": numbers[2], "safe_unique_fills": numbers[3],
                "safe_unique_books": numbers[4],
            })
        update_summary(live=live_update)
        now = time.monotonic()
        if now - last_scan_dashboard >= 5:
            persist()
            last_scan_dashboard = now
        if now - last_scan_console >= 15:
            print("[SAFE] " + message, flush=True)
            last_scan_console = now

    try:
        if history_error is not None:
            raise RuntimeError("IMMUTABLE_IMPROVEMENT_HISTORY_UNREADABLE: " + history_error)
        while True:
            if continuous:
                passage = _decouverte_periodique(ROOT)
                if passage.get("lance"):
                    print(f"[DECOUVERTE] moteur de decouverte relance (code {passage.get('code')}) ; voir "
                          "runtime/reports/copy_vault_quant_lab/decouverte", flush=True)
            update_summary(live={"stage": "VÉRIFICATION SAFE LOCALE", "message": "contrôle SHA-256 des shards CopyVault présents"})
            persist()
            safe_inputs = _materialiser_safe(
                materialize_safe_workspace, recovery, workspace, progress=on_scan_progress,
            )
            update_summary(fields={
                "safe_inputs": safe_inputs,
                "improvement_history": load_improvement_history(ROOT),
            })
            print(
                f"SAFE local : {safe_inputs.get('verified_assets', 0)}/{safe_inputs.get('expected_safe_shards', 0)} shards · "
                f"{safe_inputs.get('unique_fills', 0)} fills · {safe_inputs.get('unique_books', 0)} carnets · "
                f"{safe_inputs.get('missing_shards', 0)} absents · {safe_inputs.get('partial_shards_excluded', 0)} PARTIAL exclus.",
                flush=True,
            )
            if safe_inputs.get("replay_inputs_available") is not True:
                state = "MORE_DATA" if safe_inputs.get("expected_safe_shards") else "UNMEASURABLE"
                update_summary(fields={
                    "status": state,
                    "economic_result": {
                        "status": state,
                        "reason": safe_inputs.get("reason") or "NO_EXECUTABLE_LOCAL_SAFE_INPUTS",
                        "candidates_tested": 0,
                        "freeze_created": False,
                        "economically_proven": False,
                        "heldout_evaluated": False,
                    },
                }, live={"stage": "ATTENTE DE DONNÉES SAFE LOCALES", "message": "aucun signal et carnet L2 causal suffisants; le labo vérifie les mises à jour locales"})
                persist()
                if not continuous:
                    update_summary(live={"active": False, "stage": "RUN PONCTUEL TERMINÉ", "message": "données insuffisantes; aucun replay économique lancé"})
                    persist()
                    return 0
                watch_files = list(safe_inputs.get("_watch_files") or [])
                fingerprint = _local_safe_watch_fingerprint(ROOT, watch_files)
                waiting_seconds = 0
                while True:
                    time.sleep(10)
                    waiting_seconds += 10
                    _decouverte_pendant_l_attente(ROOT)
                    if _local_safe_watch_fingerprint(ROOT, watch_files) != fingerprint:
                        print("Changement local détecté; nouvelle vérification des shards SAFE.", flush=True)
                        break
                    update_summary(live={
                        "stage": "ATTENTE DE DONNÉES SAFE LOCALES",
                        "message": f"toujours ouvert · données insuffisantes · attente {waiting_seconds}s · Ctrl+C pour terminer",
                        "waiting_seconds": waiting_seconds,
                    })
                    persist()
                continue

            update_summary(fields={
                "current_copy_vault": evaluate_current_copy_vault(
                    workspace, ROOT / "runtime" / "codex_research" / "COPY_V21_PHYSICAL_FREEZE.json"
                ),
            })
            watch_files = list(safe_inputs.get("_watch_files") or [])
            fingerprint = _local_safe_watch_fingerprint(ROOT, watch_files)
            campaign_root = (
                ROOT / "runtime" / "codex_research" / "copy_vault_continuous_lab"
                / str(safe_inputs.get("selection_digest"))
            )

            def dataset_changed(
                watched_files: list[str] = watch_files,
                baseline_fingerprint: str = fingerprint,
            ) -> bool:
                return _local_safe_watch_fingerprint(ROOT, watched_files) != baseline_fingerprint

            last_dashboard = 0.0
            recent_feed: list[dict[str, Any]] = []

            def on_update(
                result: Mapping[str, Any],
                trial_feed: list[dict[str, Any]] = recent_feed,
            ) -> None:
                nonlocal last_dashboard
                result_trial = dict(result.get("last_trial") or {})
                # Fil roulant : ce que le labo vient de tester/trouver, pour un
                # suivi quasi seconde par seconde dans le dashboard.
                trial_no = result_trial.get("trial_number")
                if trial_no is not None:
                    found = bool(result_trial.get("strict_improvement_over_baseline_and_prior_best"))
                    pnl_val = (
                        result_trial.get("daily_net_pnl_usd")
                        if result_trial.get("daily_net_pnl_usd") is not None
                        else result_trial.get("score_usd_per_active_day")
                    )
                    trial_feed.append({
                        "ts": time.strftime("%H:%M:%S"),
                        "trial": trial_no,
                        "status": result_trial.get("status") or "—",
                        "pnl": pnl_val if isinstance(pnl_val, (int, float)) else None,
                        "found": found,
                    })
                    del trial_feed[:-30]
                fields: dict[str, Any] = {
                    "economic_result": dict(result),
                    "status": "RUNNING",
                    "improvement_history": load_improvement_history(ROOT),
                }
                if result_trial.get("strict_improvement_over_baseline_and_prior_best") is True:
                    candidate = result.get("best_candidate")
                    candidate_id = candidate.get("candidate_id") if isinstance(candidate, Mapping) else "inconnu"
                    score = candidate.get("score_usd_per_active_day") if isinstance(candidate, Mapping) else None
                    fields["freeze_verdict"] = (
                        f"Candidat TRAIN gelé {candidate_id}; score conservateur {score:+.4f} USD/jour actif. "
                        "Résultat exploratoire uniquement; validation indépendante et forward restent à faire."
                        if isinstance(score, (int, float))
                        else f"Candidat TRAIN gelé {candidate_id}; score conservateur non mesurable."
                    )
                update_summary(fields=fields, live={
                    "active": True,
                    "stage": "REPLAY TRAIN · RECHERCHE MULTI-PARAMÈTRES",
                    "message": (
                        f"{int(result.get('candidates_tested') or 0):,} configurations uniques · "
                        f"dernier essai {result_trial.get('trial_number', '—')} · "
                        f"{result_trial.get('status', 'en cours')} · Ctrl+C pour arrêter proprement"
                    ),
                    "candidates_tested": result.get("candidates_tested"),
                    "search_space_upper_bound": result.get("search_space_upper_bound"),
                    "last_trial": result_trial,
                    "recent_trials": list(reversed(trial_feed)),
                })
                now = time.monotonic()
                if result_trial.get("strict_improvement_over_baseline_and_prior_best") or now - last_dashboard >= 5:
                    persist()
                    last_dashboard = now

            def on_replay_progress(message: str) -> None:
                print("[REPLAY] " + message, flush=True)
                with persist_lock:
                    tested = summary.get("economic_result", {}).get("candidates_tested", 0)
                update_summary(live={
                    "stage": "REPLAY TRAIN · ÉVALUATION EN COURS",
                    "message": message,
                    "candidates_tested": tested,
                })

            update_summary(live={"stage": "REPLAY TRAIN", "message": "chargement des cycles et préparation du flux de candidats"})
            persist()
            result = run_local_campaign(
                workspace,
                continuous=continuous,
                campaign_root=campaign_root,
                max_trials=128,
                progress=on_replay_progress,
                on_update=on_update,
                input_change_check=dataset_changed,
                leader_review_ledger_path=default_leader_review_path(ROOT),
            )
            update_summary(fields={
                "economic_result": result,
                "improvement_history": load_improvement_history(ROOT),
            })
            if result.get("status") == "DATASET_CHANGED":
                update_summary(fields={"status": "RUNNING"}, live={"stage": "NOUVELLE VERSION SAFE DÉTECTÉE", "message": "checkpoint conservé; reconstruction du corpus actualisé"})
                persist()
                continue
            if result.get("status") == "INTERRUPTED":
                update_summary(fields={
                    "status": "INTERRUPTED",
                    "freeze_verdict": "Arrêt Ctrl+C propre; les essais complets et candidats gelés sont conservés. Aucune preuve OOS/forward n'est revendiquée.",
                }, live={"active": False, "stage": "ARRÊT PROPRE", "message": "checkpoint et tableau de bord final écrits"})
                persist()
                print("[FIN] arrêt propre; tous les essais complets sont dans TRIALS.jsonl.", flush=True)
                return 130
            if result.get("status") == "SEARCH_SPACE_EXHAUSTED":
                if not continuous:
                    update_summary(fields={"status": "SEARCH_SPACE_EXHAUSTED"}, live={"active": False, "stage": "ESPACE DE RECHERCHE ÉPUISÉ", "message": "aucune combinaison unique restante dans les domaines déclarés"})
                    persist()
                    return 0
                update_summary(fields={"status": "SEARCH_SPACE_EXHAUSTED"}, live={
                    "active": True,
                    "stage": "ESPACE DE RECHERCHE ÉPUISÉ · ATTENTE DE NOUVEAUX SHARDS",
                    "message": "toutes les combinaisons déclarées ont été évaluées; le labo reste ouvert jusqu'à une nouvelle version SAFE ou Ctrl+C",
                })
                persist()
                while not dataset_changed():
                    time.sleep(10)
                    _decouverte_pendant_l_attente(ROOT)
                    persist()
                update_summary(fields={"status": "RUNNING"}, live={
                    "stage": "NOUVELLE VERSION SAFE DÉTECTÉE",
                    "message": "nouveau corpus détecté; audit et recherche reprennent avec son empreinte",
                })
                continue
            if result.get("status") == "TECHNICAL_FAILURE":
                update_summary(fields={"status": "TECHNICAL_FAILURE"}, live={"active": False, "stage": "ERREUR TECHNIQUE", "message": str(result.get("reason") or "échec technique")})
                persist()
                return 1
            if not continuous:
                update_summary(fields={"status": str(result.get("status") or "MORE_DATA")}, live={"active": False, "stage": "RUN PONCTUEL TERMINÉ", "message": "batch fini; le résultat reste TRAIN exploratoire"})
                persist()
                return 0
            # The search can continue in-process indefinitely; normally only
            # Ctrl+C or a changed local SAFE selection leaves this loop.
            if result.get("status") in {"MORE_DATA", "UNMEASURABLE"}:
                update_summary(fields={"status": str(result.get("status"))}, live={"stage": "ATTENTE DE NOUVELLES DONNÉES", "message": "signal/L2 ou jours indépendants insuffisants; aucun score inventé"})
                persist()
                while not dataset_changed():
                    time.sleep(10)
                    _decouverte_pendant_l_attente(ROOT)
                    persist()
                continue
    except KeyboardInterrupt:
        update_summary(fields={
            "status": "INTERRUPTED",
            "freeze_verdict": "Arrêt Ctrl+C pendant préparation/attente; les rapports et reçus déjà écrits sont conservés.",
        }, live={"active": False, "stage": "ARRÊT PROPRE", "message": "arrêt demandé; état local sauvegardé"})
        persist()
        print("[FIN] arrêt Ctrl+C propre.", flush=True)
        return 130
    except Exception as exc:  # noqa: BLE001 - persist an honest technical failure
        with persist_lock:
            candidates_tested = int(summary.get("live", {}).get("candidates_tested") or 0)
        update_summary(fields={
            "status": "TECHNICAL_FAILURE",
            "economic_result": {
                "status": "TECHNICAL_FAILURE",
                "reason": f"{type(exc).__name__}: {exc}",
                "candidates_tested": candidates_tested,
                "freeze_created": False,
                "economically_proven": False,
                "heldout_evaluated": False,
            },
            "freeze_verdict": "Échec technique; les essais déjà inscrits dans le registre append-only sont conservés. Aucun résultat économique n'est déclaré.",
        }, live={"active": False, "stage": "ERREUR TECHNIQUE", "message": f"{type(exc).__name__}: {exc}"})
        with suppress(OSError):
            persist()
        print(f"[ERREUR] {type(exc).__name__}: {exc}", flush=True)
        return 1
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=2)

def run_economic_lab(
    *, preflight_only: bool = False, tests_only: bool = False, continuous: bool = False,
    safe_research_mode: bool = False,
) -> int:
    # Imported only for explicit local legacy economic runs. A clean GitHub
    # clone can lack this optional Codex/Claude module: fail closed, do not
    # substitute fake fills, synthetic books or pretend to have proven profit.
    try:
        from hl_observer.backtesting.copy_vault_local_lab import (
            OBJECTIVE_USD_PER_DAY as _objective,
        )
        from hl_observer.backtesting.copy_vault_local_lab import (
            PAPER_CAPITAL_USD as _capital,
        )
        from hl_observer.backtesting.copy_vault_local_lab import (
            evaluate_current_copy_vault,
            load_improvement_history,
            materialize_safe_workspace,
            record_frozen_candidate,
            run_historical_trade_replay,
            run_local_campaign,
        )
    except ImportError as exc:
        print('LOCAL_ECONOMIC_NO_GO: missing optional local Copy-Vault module: ' + str(exc), flush=True)
        return 2
    leader_review_ledger_path: Path | None = None
    if safe_research_mode:
        from hl_observer.research.leader_review_ledger import default_leader_review_path

        leader_review_ledger_path = default_leader_review_path(ROOT)
    global OBJECTIVE_USD_PER_DAY, PAPER_CAPITAL_USD
    OBJECTIVE_USD_PER_DAY, PAPER_CAPITAL_USD = _objective, _capital
    now = datetime.now(UTC)
    run_id = now.strftime("%Y%m%dT%H%M%S%fZ")
    report_dir = ROOT / "runtime" / "reports" / "copy_vault_quant_lab" / run_id
    report_dir.mkdir(parents=True, exist_ok=False)
    head_run = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    head = head_run.stdout.strip() if head_run.returncode == 0 else "INCONNU"
    if continuous:
        return _run_continuous_safe_lab(report_dir, run_id=run_id, head=head, continuous=True)
    print("ALINA SMART FLOW — VRAI LABORATOIRE REPLAY / BACKTEST COPY-VAULT", flush=True)
    print("PAPER / READ-ONLY : données locales uniquement, aucun ordre ni téléchargement.", flush=True)
    print(f"Dépôt : {ROOT}\nHEAD : {head}", flush=True)
    groups: list[dict[str, Any]] = []
    safe_inputs: dict[str, Any] = {}
    economic_result: dict[str, Any] = {}
    current_copy_vault: dict[str, Any] = {}
    historical_replay: dict[str, Any] = {}
    interrupted = False
    if tests_only:
        test_groups = _test_groups()
        for index, (name, tests) in enumerate(test_groups, start=1):
            print(
                f"\nPROGRESSION GLOBALE : étape {index}/{len(test_groups)}",
                flush=True,
            )
            groups.append(
                _run_group(name, tests, report_dir / f"etape-{index}.log")
            )
        interruptions = [row for row in groups if row["status"] == "INTERRUPTED"]
        failures = [row for row in groups if row["status"] == "FAIL"]
        interrupted = bool(interruptions)
        overall_status = "INTERRUPTED" if interrupted else ("FAIL" if failures else "PASS")
        economic_result = {
            "status": "NOT_RUN_TESTS_ONLY", "reason": "TESTS_ONLY_NO_ECONOMIC_BACKTEST",
            "candidates_tested": 0, "freeze_created": False, "economically_proven": False,
        }
    else:
        recovery = ROOT / "runtime" / "recovery" / "full"
        workspace = report_dir / "workspace"
        print("\n[1/4] Vérification SAFE : taille + SHA-256 de chaque shard Copy-Vault...", flush=True)
        last_safe_progress = 0.0

        def show_safe_progress(message: str) -> None:
            nonlocal last_safe_progress
            now_monotonic = time.monotonic()
            if last_safe_progress == 0.0 or now_monotonic - last_safe_progress >= 5.0:
                print(f"[SAFE] {message}", flush=True)
                last_safe_progress = now_monotonic

        safe_inputs = _materialiser_safe(
            materialize_safe_workspace, recovery, workspace,
            progress=show_safe_progress if safe_research_mode else None,
        )
        print(
            f"      {safe_inputs.get('verified_assets', 0)} fichiers vérifiés; "
            f"{safe_inputs.get('unique_fills', 0)} fills; {safe_inputs.get('unique_books', 0)} carnets L2.",
            flush=True,
        )
        print(
            "      Fills non-snapshot uniques : "
            + str(safe_inputs.get("incremental_unique_fills", "non mesuré"))
            + " · snapshots historiques : "
            + str(safe_inputs.get("historical_unique_fills", "non mesuré")),
            flush=True,
        )
        coverage = safe_inputs.get("historical_coverage_audit")
        if isinstance(coverage, Mapping):
            expected_releases = coverage.get("expected_release_count")
            audited_releases = coverage.get("audited_release_count")
            durable_receipts = coverage.get("durable_receipt_release_count")
            no_audit = coverage.get("receipt_without_backfill_audit_tags")
            missing_receipts = coverage.get("missing_durable_receipt_tags")
            if type(expected_releases) is int and type(audited_releases) is int:
                print(
                    "      Audit backfill historique : "
                    f"{audited_releases}/{expected_releases} exploitables; "
                    f"reçus durables {durable_receipts if type(durable_receipts) is int else 'non mesurés'}/"
                    f"{expected_releases}; reçus sans audit {len(no_audit) if isinstance(no_audit, list) else 'non mesurés'}; "
                    f"reçus manquants {len(missing_receipts) if isinstance(missing_receipts, list) else 'non mesurés'}. "
                    "Ce n'est pas un décompte de shards absents.",
                    flush=True,
                )
        rejected_counts = safe_inputs.get("payload_audit")
        if isinstance(rejected_counts, Mapping) and rejected_counts:
            details = "; ".join(
                f"{count} {str(reason).replace('_', ' ').lower()}"
                for reason, count in sorted(rejected_counts.items())
                if type(count) is int and count > 0
            )
            if details:
                print("      Trames non admises au replay : " + details, flush=True)
        if preflight_only:
            overall_status = "PREFLIGHT_ONLY"
            economic_result = {
                "status": "NOT_RUN_PREFLIGHT_ONLY", "reason": safe_inputs.get("reason"),
                "candidates_tested": 0, "freeze_created": False, "economically_proven": False,
            }
        elif (
            safe_inputs.get("status") not in {"READY", "MORE_DATA"}
            or safe_inputs.get("replay_inputs_available") is not True
        ):
            overall_status = "UNMEASURABLE"
            economic_result = {
                "status": "UNMEASURABLE", "reason": safe_inputs.get("reason"),
                "candidates_tested": 0, "freeze_created": False, "economically_proven": False,
            }
        else:
            if safe_inputs.get("data_complete") is not True:
                print(
                    "      Corpus incomplet : replay TRAIN exploratoire sur les seuls "
                    "enregistrements validés; aucune preuve économique ne sera déclarée.",
                    flush=True,
                )
            print("[2/4] Reconstruction des épisodes et des signaux leader...", flush=True)
            current_copy_vault = evaluate_current_copy_vault(
                workspace,
                ROOT / "runtime" / "codex_research" / "COPY_V21_PHYSICAL_FREEZE.json",
            )
            print(
                "      Copy-Vault actuel : "
                + str(current_copy_vault.get("status") or "UNMEASURABLE")
                + " — "
                + _human_reason(current_copy_vault.get("reason")),
                flush=True,
            )
            try:
                economic_result = run_local_campaign(
                    workspace,
                    progress=lambda message: print(f"[3/4] {message}", flush=True),
                    **({"leader_review_ledger_path": leader_review_ledger_path}
                       if leader_review_ledger_path is not None else {}),
                )
            except KeyboardInterrupt:
                interrupted = True
                economic_result = {
                    "status": "INTERRUPTED", "reason": "USER_INTERRUPTION",
                    "candidates_tested": 0, "freeze_created": False, "economically_proven": False,
                }
            except Exception as exc:  # noqa: BLE001 - technical failure is reported, never promoted
                economic_result = {
                    "status": "TECHNICAL_FAILURE", "reason": f"{type(exc).__name__}: {exc}",
                    "candidates_tested": 0, "freeze_created": False, "economically_proven": False,
                }
            overall_status = str(economic_result.get("status") or "TECHNICAL_FAILURE")
            if economic_result.get("freeze_created") is True:
                candidate = economic_result.get("selected_candidate")
                candidate_path = report_dir / "CANDIDAT_GELE.json"
                candidate_path.write_text(json.dumps(candidate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                latest = ROOT / "runtime" / "codex_research" / "COPY_VAULT_LOCAL_LAB_CANDIDATE.json"
                latest.write_text(json.dumps({
                    "source_run": run_id, "status": overall_status,
                    "economically_proven": economic_result.get("economically_proven") is True,
                    "candidate": candidate,
                }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                economic_result["candidate_freeze_path"] = str(candidate_path)
                frozen_record = record_frozen_candidate(
                    ROOT, run_id, economic_result, current_copy_vault
                )
                economic_result["immutable_history_record"] = frozen_record
            if overall_status in {"UNMEASURABLE", "MORE_DATA"}:
                print(
                    "[4/4] Données récentes non rejouables : bascule sur le corpus historique exécutable...",
                    flush=True,
                )
                historical_replay = run_historical_trade_replay(
                    ROOT,
                    progress=lambda message: print(f"[4/4] {message}", flush=True),
                )
                if historical_replay.get("improvement_found") is True:
                    best = dict(historical_replay.get("best_candidate") or {})
                    baseline = dict(historical_replay.get("baseline") or {})
                    exploratory = {
                        "freeze_created": True,
                        "economically_proven": False,
                        "status": "HISTORICAL_TRAIN_CANDIDATE_FROZEN",
                        "selected_candidate": {
                            "schema_version": "hypersmart.copy_vault_historical_candidate.v1",
                            "source": historical_replay.get("source"),
                            "configuration": {
                                key: best.get(key) for key in (
                                    "filter", "capital_usd", "fee_multiplier",
                                    "spread_multiplier", "latency_multiplier",
                                    "slippage_multiplier", "mechanism_archetypes",
                                )
                            },
                        },
                        "train": {"daily_mean_net_pnl_usd": best.get("daily_net_pnl_usd")},
                    }
                    historical_replay["immutable_history_record"] = record_frozen_candidate(
                        ROOT,
                        run_id + "-historical",
                        exploratory,
                        {"train": {"daily_mean_net_pnl_usd": baseline.get("daily_net_pnl_usd")}},
                    )

    pnl_uplift_freeze_count = int(economic_result.get("pnl_uplift_freeze_count") or 0)
    if economic_result.get("economically_proven") is True:
        freeze_verdict = _verified_economic_freeze_verdict()
    elif economic_result.get("freeze_created") is True:
        freeze_verdict = (
            f"Un candidat TRAIN est gelé pour comparaison; {pnl_uplift_freeze_count} hausse(s) du PnL moyen "
            "TRAIN sont archivées. Rien n'est économiquement prouvé."
        )
    elif pnl_uplift_freeze_count > 0:
        freeze_verdict = (
            f"{pnl_uplift_freeze_count} nouvelle(s) hausse(s) du PnL moyen net TRAIN ont été gelées "
            "pour comparaison. Elles restent exploratoires; le champion n'a pas changé."
        )
    elif historical_replay.get("improvement_found") is True:
        freeze_verdict = (
            "Une amélioration exploratoire du replay historique TRAIN a été gelée de façon "
            "immuable. Elle doit encore passer VALIDATION, OOS et FORWARD."
        )
    elif historical_replay.get("status") == "COMPLETED_EXPLORATORY":
        freeze_verdict = (
            f"{int(historical_replay.get('trial_count') or 0)} scénarios historiques ont été "
            "rejoués sans trouver mieux que le Copy-Vault actuel; les résultats récents restent "
            "non mesurables : "
            + _human_reason(economic_result.get("reason"))
            + "."
        )
    else:
        freeze_verdict = (
            "Aucune amélioration valide n'a été gelée : "
            + _human_reason(economic_result.get("reason"))
            + "."
        )
    # Un « trop peu de jours » sur une lecture interrompue decrirait la lecture, pas le coffre.
    freeze_verdict += FENETRE_LOCALE.mention_de_lecture(
        safe_inputs.get("coffre_local") if isinstance(safe_inputs, Mapping) else None)
    improvement_history = load_improvement_history(ROOT)
    summary = {
        "run_id": run_id,
        "head": head,
        "paper_read_only": True,
        "network_or_collection_started": False,
        "freeze_verdict": freeze_verdict,
        "safe_inputs": safe_inputs,
        "current_copy_vault": current_copy_vault,
        "historical_replay": historical_replay,
        "improvement_history": improvement_history,
        "test_groups": groups,
        "economic_result": economic_result,
        "status": overall_status,
    }
    summary["leader_review_history"] = _read_leader_review_history(ROOT)
    (report_dir / "resultat.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_lines = [
        "# Rapport du laboratoire quant Copy-Vault",
        "",
        f"- Exécution UTC : {run_id}",
        f"- HEAD testé : `{head}`",
        "- Mode : PAPER / READ-ONLY; aucun ordre, aucune collecte réseau.",
        f"- Verdict freeze : {freeze_verdict}",
        f"- Statut du laboratoire : **{summary['status']}**",
        "",
        "## Résumé simple",
        "",
        f"- Shards vérifiés : **{safe_inputs.get('verified_assets', 0)}**.",
        f"- Fills / carnets uniques : **{safe_inputs.get('unique_fills', 0)} / {safe_inputs.get('unique_books', 0)}**.",
        f"- Configurations réellement rejouées : **{economic_result.get('candidates_tested', 0)}**.",
        f"- Repère journalier informatif, non bloquant : **{OBJECTIVE_USD_PER_DAY} USD**; "
        f"capital de référence paper : **{PAPER_CAPITAL_USD} USD**. La recherche conserve les "
        "améliorations de PnL net causal; la preuve économique reste indépendante.",
        f"- Candidat retenu par le score conservateur (LCB) et gelé : **{'OUI' if economic_result.get('freeze_created') else 'NON'}**.",
        f"- Hausses mesurées du PnL moyen TRAIN gelées : **{pnl_uplift_freeze_count}** (exploratoires).",
        f"- Économiquement prouvé : **{'OUI' if economic_result.get('economically_proven') else 'NON'}**.",
        "",
        "## Revues de leaders et incidents",
        "",
        f"- Registre : **{summary['leader_review_history'].get('status', 'UNKNOWN')}** · "
        f"{summary['leader_review_history'].get('receipt_count', 0)} reçus · "
        f"{summary['leader_review_history'].get('incident_count', 0)} incidents/questions.",
        f"- Source : `{summary['leader_review_history'].get('ledger_path', '')}`.",
        "- Ces avis sont consultatifs et ne constituent ni une preuve SAFE indépendante ni une preuve de PnL.",
        "",
        "## Groupes de tests",
        "",
    ]
    report_lines.extend(
        f"- {row['status']} — {row['name']} : "
        f"{row.get('counts', {}).get('passed', 0)} passés, "
        f"{row.get('counts', {}).get('failed', 0)} échecs, "
        f"{row.get('counts', {}).get('errors', 0)} erreurs "
        f"({row['seconds']:.1f} s); journal : {row.get('log', '')}"
        for row in groups
    )
    report_lines.extend(
        [
            "",
            "## Interprétation",
            "",
            "Le meilleur TRAIN n'est jamais une preuve. Une stratégie n'est déclarée prouvée que si "
            "les gates séparés VALIDATION, OOS et FORWARD passent également après coûts et liquidité.",
            "",
        ]
    )
    (report_dir / "RAPPORT.md").write_text("\n".join(report_lines), encoding="utf-8")
    html_report = _write_economic_html_report(report_dir, summary)
    print(f"\nRAPPORT DÉTAILLÉ : {report_dir / 'RAPPORT.md'}", flush=True)
    print(f"RÉSULTAT JSON : {report_dir / 'resultat.json'}", flush=True)
    print(f"INTERFACE : {html_report}", flush=True)
    if preflight_only:
        final_verdict = "pré-vérification SAFE terminée; aucun backtest lancé."
    elif interrupted:
        final_verdict = "interrompu proprement; rapport complet écrit, aucun faux succès."
    else:
        final_verdict = freeze_verdict
    print("VERDICT FINAL : " + final_verdict, flush=True)
    _open_report(html_report)
    if interrupted:
        return 130
    return 1 if overall_status in {"FAIL", "TECHNICAL_FAILURE"} else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="inspecte les modules et le freeze, sans lancer les tests",
    )
    parser.add_argument(
        "--dataset-root",
        type=Path,
        help="workspace FULL/COLD certifié, préparé à partir des shards SAFE",
    )
    parser.add_argument(
        "--research",
        action="store_true",
        help="lance une campagne économique réelle sur --dataset-root, sans collecte",
    )
    parser.add_argument(
        "--safe-research",
        action="store_true",
        help="audite les shards SAFE locaux et lance le labo CopyVault en continu jusqu'à Ctrl+C",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="avec --safe-research, exécute un batch borné au lieu de rester ouvert",
    )
    parser.add_argument(
        "--legacy-local-economic", action="store_true",
        help="laboratoire economique historique Codex/Claude, opt-in et fail-closed",
    )
    args = parser.parse_args(argv)
    if args.legacy_local_economic:
        if args.safe_research or args.research or args.preflight_only or args.dataset_root is not None or args.once:
            parser.error("--legacy-local-economic est incompatible avec les autres modes")
        return run_economic_lab()
    if args.safe_research:
        if args.research or args.preflight_only or args.dataset_root is not None:
            parser.error("--safe-research est incompatible avec les autres modes")
        return run_economic_lab(
            continuous=not args.once, safe_research_mode=True,
        )
    if args.once:
        parser.error("--once ne s'utilise qu'avec --safe-research")
    if args.research:
        if args.preflight_only:
            parser.error("--research et --preflight-only sont incompatibles")
        if args.dataset_root is None:
            parser.error("--research exige --dataset-root")
        from hl_observer.datasets.source_discovery import (
            discover_family_sources,
            is_dataset_workspace,
        )
        dataset = args.dataset_root.resolve()
        if not is_dataset_workspace(dataset):
            print(
                "RESEARCH_NO_GO: provenance FULL/COLD absente. "
                "Les fichiers de runtime/recovery/full/usable/unpacked ne sont "
                "pas automatiquement un workspace économique compatible. "
                "Ne pas les remplacer par des données factices.",
                flush=True,
            )
            return 2
        sources = discover_family_sources(dataset)
        copy_sources = sources.get("copy_vault") or []
        if not copy_sources:
            print(
                "RESEARCH_NO_GO: aucune source Copy-Vault reconnue dans le "
                "workspace; données SAFE téléchargées != données consommées.",
                flush=True,
            )
            return 2
        cmd = [
            sys.executable, "-u",
            str(ROOT / "tools" / "run_dataset_economic_campaigns.py"),
            "--root", str(dataset),
            "--no-start-collection",
        ]
        print(
            "RESEARCH_INPUT_WORKSPACE=" + str(dataset)
            + " COPY_VAULT_FILES=" + str(len(copy_sources)),
            flush=True,
        )
        print("RESEARCH_COMMAND=" + subprocess.list2cmdline(cmd), flush=True)
        return subprocess.run(
            cmd, cwd=ROOT, check=False,
            env={
                **os.environ,
                "HL_ENABLE_MAINNET_EXECUTION": "0",
                "HL_ENABLE_TESTNET_EXECUTION": "0",
                "REAL_MAINNET_TRADING": "false",
                "TESTNET_ONLY": "true",
                "PYTHONPATH": os.pathsep.join(
                    [str(ROOT / "src"), str(ROOT), os.environ.get("PYTHONPATH", "")]
                ),
            },
        ).returncode
    if args.dataset_root is not None:
        parser.error("--dataset-root nécessite --research")
    return run_lab(preflight_only=args.preflight_only)


if __name__ == "__main__":
    raise SystemExit(main())
