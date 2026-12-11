from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import tools.alina_quant_lab_console as lab
from hl_observer.backtesting.copy_vault_protocol import MAX_GROSS_EXPOSURE_USD
from hl_observer.backtesting.copy_vault_v21_frozen import PROTOCOL, _verified_freeze
from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.simulation.economic_freeze_registry import parameter_hash
from tools.alina_quant_lab_console import (
    _pytest_counts,
    _run_group,
    _test_groups,
    _verified_economic_freeze_verdict,
    assess_physical_freeze,
)

ROOT = Path(__file__).resolve().parents[1]


def test_verified_freeze_verdict_does_not_reintroduce_a_daily_dollar_gate() -> None:
    verdict = _verified_economic_freeze_verdict()
    assert "TRAIN, VALIDATION, OOS et FORWARD" in verdict
    assert "informatif, pas une condition" in verdict
    assert "5 USD" not in verdict


def test_quant_lab_initial_capital_follows_the_paper_contract() -> None:
    assert lab.PAPER_CAPITAL_USD == PAPER_EQUITY_USD == 100.0


def _sample_physical_freeze() -> dict:
    """Synthetic, hash-bound paper freeze: no dependence on ignored runtime files."""
    params = {
        "protocol": PROTOCOL,
        "training_selection_eligible": True,
        "paper_read_only": True,
        "real_execution": False,
        "minimum_leader_fill_notional_usd": 100.0,
        "signed_depth_imbalance_minimum": 0.0,
        "core_notional_usd": MAX_GROSS_EXPOSURE_USD * 0.6,
        "probe_notional_usd": MAX_GROSS_EXPOSURE_USD * 0.3,
        "daily_profit_lock_usd": 4.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
        "horizon_ms": 3_600_000,
        "vault_daily_limit": 1,
        "coin_daily_limit": 1,
        "max_open_positions": 10,
        "bonferroni_trial_count": 432,
        "bounds": {
            "train_start_ms": 100,
            "train_end_ms": 900,
            "validation_start_ms": 1_000,
            "validation_end_ms": 2_000,
            "oos_start_ms": 3_000,
            "oos_end_ms": 4_000,
        },
    }
    return {"freeze": {
        "schema_version": "hypersmart.economic_parameter_freeze.v1",
        "campaign_id": "offline-ci-fixture",
        "family": "copy_vault",
        "frozen_at_ms": 5_000,
        "selected_before_final_evaluation": True,
        "parameters": params,
        "parameters_sha256": parameter_hash(params),
        "dataset_provenance": {},
    }}


def test_lab_rejects_over_limit_freeze_without_modifying_it(tmp_path: Path) -> None:
    payload = _sample_physical_freeze()
    params = payload["freeze"]["parameters"]
    params["core_notional_usd"] = MAX_GROSS_EXPOSURE_USD + 0.01
    payload["freeze"]["parameters_sha256"] = parameter_hash(params)
    source = tmp_path / "physical-freeze.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    before = source.read_bytes()

    result = assess_physical_freeze(source)

    assert result["status"] == "REJECTED"
    assert result["reason"] == "COPY_V21_PAPER_GROSS_EXPOSURE_LIMIT_EXCEEDED"
    assert source.read_bytes() == before


def test_lab_recognizes_a_valid_physical_freeze_without_promoting_it(
    tmp_path: Path,
) -> None:
    payload = _sample_physical_freeze()
    params = payload["freeze"]["parameters"]
    params["core_notional_usd"] = MAX_GROSS_EXPOSURE_USD * 0.8
    payload["freeze"]["parameters_sha256"] = parameter_hash(params)
    target = tmp_path / "freeze.json"
    target.write_text(json.dumps(payload), encoding="utf-8")

    result = assess_physical_freeze(target)

    assert _verified_freeze(payload)["parameters"]["core_notional_usd"] == (
        MAX_GROSS_EXPOSURE_USD * 0.8)
    assert result["status"] == "VALID_PHYSICAL_FREEZE"
    assert result["core_notional_usd"] == MAX_GROSS_EXPOSURE_USD * 0.8


def test_lab_extracts_independent_pytest_summary_counts() -> None:
    counts = _pytest_counts("= 7 passed, 2 failed, 1 skipped in 3.2s =")

    assert counts["passed"] == 7
    assert counts["failed"] == 2
    assert counts["skipped"] == 1
    assert counts["errors"] == 0


def test_lab_counts_a_single_collection_error() -> None:
    counts = _pytest_counts("1 error, 3 passed in 1.2s")

    assert counts["errors"] == 1
    assert counts["passed"] == 3


def test_dashboard_compares_current_copy_vault_with_challenger(tmp_path: Path) -> None:
    summary = {
        "run_id": "comparison", "head": "abc", "status": "PROMISING",
        "safe_inputs": {"verified_assets": 2, "unique_fills": 3, "unique_books": 4},
        "current_copy_vault": {
            "status": "MEASURED", "validation": {"daily_mean_net_pnl_usd": 1.25},
        },
        "economic_result": {
            "status": "PROMISING", "reason": "heldout pending", "candidates_tested": 12,
            "freeze_created": True, "economically_proven": False,
            "validation": {"daily_mean_net_pnl_usd": 2.75},
        },
        "freeze_verdict": "candidat seulement",
    }

    dashboard = lab._write_economic_html_report(tmp_path, summary).read_text(encoding="utf-8")

    assert "Copy‑Vault actuel" in dashboard
    assert "+1.2500 USD/jour" in dashboard
    assert "+2.7500 USD/jour" in dashboard
    assert "+1.5000 USD/jour" in dashboard
    assert "Amélioration mesurée" in dashboard


def test_dashboard_explains_missing_signal_days_and_safe_payload_rejections(
    tmp_path: Path,
) -> None:
    summary = {
        "run_id": "coverage-blocker", "head": "abc", "status": "MORE_DATA",
        "safe_inputs": {
            "verified_assets": 14_647,
            "expected_safe_shards": 14_647,
            "copy_vault_safe_catalog_shards": 14_847,
            "safe_copy_vault_shards_not_used_for_pnl": 200,
            "safe_copy_vault_shards_not_used_for_pnl_by_family": {
                "copy_vault_positions": 100,
                "copy_vault_selection": 100,
            },
            "safe_copy_vault_shards_not_used_for_pnl_inventory_by_family": {
                "copy_vault_positions": {
                    "catalogue_shards": 100,
                    "local_files_present_unverified": 2,
                    "local_files_sha256_verified": 96,
                    "local_files_missing": 2,
                    "local_files_unsafe": 0,
                },
                "copy_vault_selection": {
                    "catalogue_shards": 100,
                    "local_files_present_unverified": 0,
                    "local_files_sha256_verified": 100,
                    "local_files_missing": 0,
                    "local_files_unsafe": 0,
                },
            },
            "missing_shards": 0,
            "partial_shards_excluded": 10,
            "safe_catalog_status": "SAFE_COMPLETE",
            "data_complete": False,
            "payload_audit": {"INVALID_OR_NONCAUSAL_L2_REJECTED": 2_319},
        },
        "economic_result": {
            "status": "MORE_DATA",
            "reason": "INSUFFICIENT_DISTINCT_SIGNAL_DAYS",
            "candidates_tested": 0,
            "signal_coverage": {
                "distinct_utc_days": 2,
                "minimum_utc_days_required": 6,
                "signal_start_ms": 1_790_867_233_651,
                "signal_end_ms": 1_790_965_255_148,
                "signal_span_hours": 27.228,
            },
        },
    }

    dashboard = lab._write_economic_html_report(tmp_path, summary).read_text(encoding="utf-8")

    assert "2 / 6 jours UTC distincts" in dashboard
    assert "27,228 h" in dashboard or "27.228 h" in dashboard
    assert "2 319" in dashboard or "2,319" in dashboard
    assert "shards PARTIAL exclus : 10" in dashboard
    assert "200 shards SAFE du catalogue hors replay économique" in dashboard
    assert "100 positions" in dashboard and "100 sélection" in dashboard
    assert "96/100 positions shards locaux vérifiés par SHA-256" in dashboard
    assert "2 présents non vérifiés" in dashboard
    assert "2 absents" in dashboard
    assert "100/100 sélection shards locaux vérifiés par SHA-256" in dashboard


def test_live_safe_progress_counts_only_completed_hashes() -> None:
    assert lab._safe_scan_progress_counts("Préparation SAFE · manifestes 256/15 456") is None
    assert lab._safe_scan_progress_counts(
        "Audit SAFE exact · 15,256/15,456 shards vérifiés par SHA-256"
    ) == {"safe_verified_assets": 15_256, "safe_expected_assets": 15_456}


def test_dashboard_separates_missing_backfill_audit_from_missing_shards(tmp_path: Path) -> None:
    summary = {
        "run_id": "backfill-audit", "head": "abc", "status": "MORE_DATA",
        "safe_inputs": {
            "verified_assets": 15_256, "expected_safe_shards": 15_256,
            "missing_shards": 0, "unique_fills": 14_285, "unique_books": 50_170,
            "incremental_unique_fills": 0, "historical_unique_fills": 14_285,
            "payload_audit": {"SNAPSHOT_FAMILY_FLAG_MISMATCH": 35},
            "historical_coverage_audit": {
                "expected_release_count": 66, "audited_release_count": 0,
                "durable_receipt_release_count": 66,
                "missing_durable_receipt_tags": [],
                "receipt_without_backfill_audit_tags": [f"tag-{i}" for i in range(66)],
            },
        },
        "economic_result": {"status": "MORE_DATA", "reason": "NO_SAFE_LIVE_FORWARD_FILLS"},
    }

    dashboard = lab._write_economic_html_report(tmp_path, summary).read_text(encoding="utf-8")

    assert "Audit de backfill historique : 0/66" in dashboard
    assert "66/66 reçus durables de collecte" in dashboard
    assert "66 reçu(s) sans audit de backfill et 0 sans reçu durable" in dashboard
    assert "pas le nombre de shards locaux présents" in dashboard
    assert "35 trames userFills sans marqueur isSnapshot valide" in dashboard
    assert "shards locaux absents : 0" in dashboard


def test_economic_report_surfaces_a_corrupt_leader_review_ledger_fail_closed(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    ledger = tmp_path / "runtime" / "reports" / "copy_vault" / "leader_reviews.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("{not-json}\n", encoding="utf-8")
    report_dir = tmp_path / "reports" / "run-1"
    summary = {
        "run_id": "run-1",
        "head": "a" * 40,
        "status": "UNMEASURABLE",
        "safe_inputs": {},
        "economic_result": {},
        "current_copy_vault": {},
        "historical_replay": {},
        "improvement_history": [],
        "live": {},
        "freeze_verdict": "preuve insuffisante",
    }

    html_path = lab._write_economic_report_bundle(report_dir, summary)

    saved = json.loads((report_dir / "resultat.json").read_text(encoding="utf-8"))
    dashboard = html_path.read_text(encoding="utf-8")
    assert saved["leader_review_history"]["status"] == "INVALID"
    assert saved["leader_review_history"]["error"].startswith("LEDGER_JSON_INVALID")
    assert "Registre invalide" in dashboard
    assert "LEDGER_JSON_INVALID" in dashboard




def test_economic_report_exposes_safe_leader_review_provenance(tmp_path: Path) -> None:
    summary = {
        "run_id": "leader-provenance",
        "head": "b" * 40,
        "status": "MORE_DATA",
        "safe_inputs": {},
        "economic_result": {},
        "current_copy_vault": {},
        "historical_replay": {},
        "improvement_history": [],
        "live": {},
        "leader_review_history": {
            "status": "AVAILABLE",
            "receipt_count": 1,
            "reviewable_count": 1,
            "unmeasurable_count": 0,
            "incident_count": 0,
            "recent_receipts": [
                {
                    "reviewed_at_utc": "2026-10-28T09:00:00Z",
                    "leader_id": "leader-1",
                    "outcome": "RETAINED",
                    "as_of_ms": 1_900_000,
                    "review_status": "CONSULTATIVE_REVIEWABLE",
                    "issues": [],
                    "favorable": [
                        {
                            "finding_key": "post_fill_markout",
                            "summary": "Résultat favorable <preuve>",
                            "evidence_refs": ["safe:fill-1"],
                        }
                    ],
                    "counterevidence": [
                        {"finding_key": "drawdown", "summary": "Risque élevé", "evidence_refs": []}
                    ],
                    "unknowns": ["Capacité long terme non mesurée"],
                    "falsification_condition": "Rétrograder si le markout OOS devient négatif.",
                    "safe_evidence_assets": [
                        {
                            "family": "copy_vault_fills",
                            "dataset_id": "dataset-1",
                            "sha256": "a" * 64,
                            "source_catalog_sha256": "c" * 64,
                            "release_tag": "release-1",
                            "release_asset": "fills.jsonl",
                            "manifest_path": "manifests/<fills>.json",
                            "bytes": 128,
                        }
                    ],
                }
            ],
        },
        "freeze_verdict": "preuves limitées",
    }

    dashboard = lab._write_economic_html_report(tmp_path, summary).read_text(encoding="utf-8")

    assert "Provenance SAFE" in dashboard
    assert "dataset-1" in dashboard
    assert "copy_vault_fills" in dashboard
    assert "a" * 64 in dashboard
    assert "c" * 64 in dashboard
    assert "release-1" in dashboard
    assert "manifests/&lt;fills&gt;.json" in dashboard
    assert "manifests/<fills>.json" not in dashboard
    assert "Synthèse consultative" in dashboard
    assert "post_fill_markout" in dashboard
    assert "Résultat favorable &lt;preuve&gt;" in dashboard
    assert "drawdown" in dashboard
    assert "Capacité long terme non mesurée" in dashboard
    assert "Condition de réfutation" in dashboard
    assert "Rétrograder si le markout OOS devient négatif." in dashboard


def test_lab_fails_closed_when_a_required_test_group_is_empty(tmp_path: Path) -> None:
    result = _run_group("groupe obligatoire", [], tmp_path / "missing.log")

    assert result["status"] == "FAIL"
    assert result["return_code"] != 0


def test_lab_covers_copy_vault_scope_paper_and_readiness_boundaries() -> None:
    groups = _test_groups()
    selected = {path for _name, paths in groups for path in paths}

    assert {
        "tests/test_paper_canonique.py",
        "tests/test_strategy_readiness.py",
        "tests/test_readme_scope_coherence.py",
    } <= selected
    assert all(paths for _name, paths in groups)
    assert sum(len(paths) for _name, paths in groups) == len(selected)


def test_lab_uses_at_most_60_percent_of_logical_cpus(monkeypatch) -> None:
    monkeypatch.setenv("ALINA_QUANT_CPU_PERCENT", "60")
    monkeypatch.setattr(lab.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(
        lab.importlib.util,
        "find_spec",
        lambda name: object() if name == "xdist" else None,
    )

    assert lab._pytest_parallel_args(20) == ["-n", "4", "--dist", "loadfile"]


def test_lab_defaults_to_at_most_60_percent_of_logical_cpus(monkeypatch) -> None:
    monkeypatch.delenv("ALINA_QUANT_CPU_PERCENT", raising=False)
    monkeypatch.setattr(lab.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(
        lab.importlib.util,
        "find_spec",
        lambda name: object() if name == "xdist" else None,
    )

    assert lab._pytest_parallel_args(20) == ["-n", "4", "--dist", "loadfile"]


def test_lab_parallel_pool_cap_remains_bounded_when_configured_too_high(monkeypatch) -> None:
    monkeypatch.setenv("ALINA_QUANT_CPU_PERCENT", "100")
    monkeypatch.setenv("ALINA_QUANT_MAX_WORKERS", "99")
    monkeypatch.setattr(lab.os, "cpu_count", lambda: 64)
    monkeypatch.setattr(
        lab.importlib.util,
        "find_spec",
        lambda name: object() if name == "xdist" else None,
    )

    assert lab._pytest_parallel_args(20) == ["-n", "4", "--dist", "loadfile"]

def test_lab_falls_back_to_serial_when_xdist_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(lab.importlib.util, "find_spec", lambda _name: None)

    assert lab._pytest_parallel_args(20) == []


def test_copy_vault_lab_launcher_checks_complete_test_runtime() -> None:
    launcher = (ROOT / "LANCER_LAB_QUANT_COPY_VAULT.cmd").read_text(
        encoding="utf-8"
    )

    assert "tools\\python\\python.exe" in launcher
    assert "import pytest, typer" in launcher
    assert 'set "ALINA_QUANT_CPU_PERCENT=60"' in launcher
    assert 'set "ALINA_QUANT_MAX_WORKERS=4"' in launcher
    assert '"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% -c' in launcher


def test_preflight_requires_exact_safe_shard_hashes(tmp_path: Path, monkeypatch, capsys) -> None:
    from hl_observer.backtesting import copy_vault_local_lab as local_lab

    monkeypatch.setenv("ALINA_QUANT_NO_OPEN", "1")
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    monkeypatch.setattr(lab, "_restore_processes", lambda: [])
    monkeypatch.setattr(lab, "assess_physical_freeze", lambda _path: {
        "status": "MISSING", "reason": "fixture",
    })
    monkeypatch.setattr(lab, "inspect_local_safe_corpus", lambda _root: {
        "status": "RESTORE_RECEIPTS_MATCH_NOT_REHASHED",
        "reported_usable_shards": 1,
        "safe_registry_rows": 1,
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "receipt_catalog_sha256": "b" * 64,
        "active_catalog_sha256": "a" * 64,
        "reason": "RESTORE_REPORT_NOT_BOUND_TO_ACTIVE_SCOPE_AND_CATALOG",
    })
    audit_calls = []

    def partial_audit(recovery_root, *, progress=None):
        audit_calls.append(Path(recovery_root))
        return [], {
            "status": "SAFE_PARTIAL",
            "reason": "LOCAL_SAFE_SHARDS_MISSING_OR_REJECTED",
            "expected_safe_shards": 1,
            "expected_catalog_safe_shards": 1,
            "verified_catalog_safe_shards": 0,
            "missing_count": 1,
            "missing_sample": ["cv-missing-1"],
            "rejected_count": 0,
            "certificate_index_status": "CURRENT_CATALOG_AND_COPY_VAULT_COUNTS",
        }

    monkeypatch.setattr(local_lab, "_verified_assets", partial_audit)

    assert lab.run_lab(preflight_only=True) == 1
    assert audit_calls == [tmp_path / "runtime" / "recovery" / "full"]
    reports = list((tmp_path / "runtime" / "reports" / "copy_vault_quant_lab").glob("*"))
    result = json.loads((reports[0] / "resultat.json").read_text(encoding="utf-8"))
    assert result["status"] == "PREFLIGHT_BLOCKED"
    assert result["safe_data_audit"]["missing_shards"] == 1
    assert result["safe_data_audit"]["verified_catalog_safe_shards"] == 0
    output = capsys.readouterr().out
    assert "NON COURANT" in output
    assert "Motif : LOCAL_SAFE_SHARDS_MISSING_OR_REJECTED" in output
    report = (reports[0] / "RAPPORT.md").read_text(encoding="utf-8")
    assert '"cv-missing-1"' in report


def test_preflight_reports_exact_safe_hashes_without_claiming_profit(
    tmp_path: Path, monkeypatch,
) -> None:
    from hl_observer.backtesting import copy_vault_local_lab as local_lab

    monkeypatch.setenv("ALINA_QUANT_NO_OPEN", "1")
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    monkeypatch.setattr(lab, "_restore_processes", lambda: [])
    monkeypatch.setattr(lab, "assess_physical_freeze", lambda _path: {
        "status": "MISSING", "reason": "fixture",
    })
    monkeypatch.setattr(lab, "inspect_local_safe_corpus", lambda _root: {
        "status": "RESTORE_RECEIPTS_MATCH_NOT_REHASHED",
        "reported_usable_shards": 1,
        "safe_registry_rows": 1,
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "receipt_catalog_sha256": "a" * 64,
        "active_catalog_sha256": "a" * 64,
        "reason": "RESTORE_AND_REGISTRY_RECEIPTS_MATCH; LAB_REHASHES_SHARDS_BEFORE_REPLAY",
    })
    monkeypatch.setattr(local_lab, "_verified_assets", lambda _root, *, progress=None: ([
        (tmp_path / "shard.gz", {"dataset_id": "cv-1"}),
    ], {
        "status": "SAFE_COMPLETE",
        "reason": None,
        "source_index_sha256": "a" * 64,
        "certificate_index_status": "CURRENT_CATALOG_AND_COPY_VAULT_COUNTS",
        "certificate_catalog_sha256": "a" * 64,
        "expected_safe_shards": 1,
        "expected_catalog_safe_shards": 1,
        "verified_catalog_safe_shards": 1,
        "missing_count": 0,
        "rejected_count": 0,
        "hashes_recomputed": 1,
        "hashing_mode": "BOUNDED_PARALLEL_EXACT_SHA256",
        "heartbeat_evidence_missing_dataset_ids": [],
    }))

    assert lab.run_lab(preflight_only=True) == 0
    reports = list((tmp_path / "runtime" / "reports" / "copy_vault_quant_lab").glob("*"))
    result = json.loads((reports[0] / "resultat.json").read_text(encoding="utf-8"))
    assert result["status"] == "PREFLIGHT_READY"
    assert result["safe_data_audit"]["exact_sha256_verified"] is True
    assert result["safe_data_audit"]["economic_proof_allowed"] is False
    assert result["safe_data_audit"]["alinasync_restore_receipt_matches_active_catalog"] is True


def test_preflight_fails_closed_when_exact_safe_audit_throws(tmp_path: Path, monkeypatch) -> None:
    from hl_observer.backtesting import copy_vault_local_lab as local_lab

    def broken_audit(_root, *, progress=None):
        raise OSError("fixture audit read failure")

    monkeypatch.setattr(local_lab, "_verified_assets", broken_audit)
    result = lab._exact_safe_preflight(tmp_path / "runtime" / "recovery" / "full")

    assert result["status"] == "PREFLIGHT_BLOCKED"
    assert result["physical_audit_status"] == "AUDIT_ERROR"
    assert result["exact_sha256_verified"] is False
    assert result["economic_proof_allowed"] is False
    assert lab._safe_audit_count(result.get("missing_count")) == "inconnu"


def test_lab_writes_complete_reports_when_a_group_is_interrupted(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setenv("ALINA_QUANT_NO_OPEN", "1")
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    monkeypatch.setattr(lab, "_restore_processes", lambda: [])
    monkeypatch.setattr(lab, "_test_groups", lambda: [("interrupted", ["test_x.py"])])
    monkeypatch.setattr(
        lab,
        "_run_group",
        lambda *_args, **_kwargs: {
            "name": "interrupted",
            "status": "INTERRUPTED",
            "return_code": 130,
            "counts": lab._pytest_counts(""),
            "seconds": 1.0,
            "cpu_seconds": 0.1,
            "peak_working_set_bytes": 1,
            "log": "interrupted.log",
        },
    )

    assert lab.run_lab() == 130
    reports = list((tmp_path / "runtime" / "reports" / "copy_vault_quant_lab").glob("*"))
    assert len(reports) == 1
    result = json.loads((reports[0] / "resultat.json").read_text(encoding="utf-8"))
    assert result["status"] == "INTERRUPTED"
    assert "**INTERRUPTED**" in (reports[0] / "RAPPORT.md").read_text(encoding="utf-8")
    dashboard = (reports[0] / "RAPPORT.html").read_text(encoding="utf-8")
    assert "Laboratoire CopyVault" in dashboard
    assert "INTERRUPTED" in dashboard
    assert "Meilleure stratégie prouvée" in dashboard


def test_research_mode_refuses_missing_provenance(tmp_path: Path, capsys) -> None:
    from tools.alina_quant_lab_console import main

    assert main(["--research", "--dataset-root", str(tmp_path)]) == 2
    assert "RESEARCH_NO_GO" in capsys.readouterr().out


def test_research_mode_refuses_workspace_without_copy_data(tmp_path: Path, capsys) -> None:
    from tools.alina_quant_lab_console import main

    provenance = tmp_path / "runtime" / "reports" / "datasets" / "SELECTION_PROVENANCE.json"
    provenance.parent.mkdir(parents=True)
    provenance.write_text("{}", encoding="utf-8")
    assert main(["--research", "--dataset-root", str(tmp_path)]) == 2
    assert "aucune source Copy-Vault" in capsys.readouterr().out


def test_research_mode_runs_existing_dataset_campaign(monkeypatch, tmp_path: Path) -> None:
    from tools import alina_quant_lab_console as lab

    provenance = tmp_path / "runtime" / "reports" / "datasets" / "SELECTION_PROVENANCE.json"
    provenance.parent.mkdir(parents=True)
    provenance.write_text("{}", encoding="utf-8")
    source = tmp_path / "runtime" / "data" / "vault_fills.jsonl"
    source.parent.mkdir(parents=True)
    source.write_text('{"coin": "BTC"}\\n', encoding="utf-8")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return type("Finished", (), {"returncode": 0})()

    monkeypatch.setattr(lab.subprocess, "run", fake_run)
    assert lab.main(["--research", "--dataset-root", str(tmp_path)]) == 0
    assert calls
    cmd, kwargs = calls[0]
    assert "--no-start-collection" in cmd
    assert "--root" in cmd
    assert str(tmp_path) in cmd
    assert kwargs["env"]["HL_ENABLE_MAINNET_EXECUTION"] == "0"
    assert kwargs["env"]["HL_ENABLE_TESTNET_EXECUTION"] == "0"

def test_safe_inspection_does_not_promote_unverified_shards(tmp_path: Path) -> None:
    from tools.alina_quant_lab_console import inspect_local_safe_corpus

    result = inspect_local_safe_corpus(tmp_path)
    assert result["status"] == "NOT_CERTIFIED"
    assert result["safe_registry_rows"] is None


def _write_restore_registry(
    root: Path, *, run_status: str = "COMPLETE", scope: str = "COPY_VAULT_ONLY",
) -> str:
    recovery = root / "runtime" / "recovery" / "full"
    recovery.mkdir(parents=True)
    catalog_path = root / "catalog" / "DATA_INDEX.json"
    catalog_path.parent.mkdir(parents=True)
    catalog_path.write_text('{"schema":"fixture"}\n', encoding="utf-8")
    catalog = hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    families = ["copy_vault_fills", "copy_vault_l2"]
    db = sqlite3.connect(recovery / "SAFE_SHARDS.sqlite3")
    db.execute("CREATE TABLE safe_shard_registry_meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany(
        "INSERT INTO safe_shard_registry_meta VALUES (?, ?)",
        [
            ("run_status", run_status),
            ("active_catalog_sha256", catalog),
            ("target_catalog_sha256", catalog),
        ],
    )
    db.execute("CREATE TABLE current_safe_shards (dataset_id TEXT)")
    db.executemany("INSERT INTO current_safe_shards VALUES (?)", [("fill",), ("book",)])
    db.commit()
    db.close()
    (recovery / "RESTORE_REPORT.json").write_text(json.dumps({
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "status": "REPLAY_READY_COMPLETE",
        "selection_scope": scope,
        "selection_families": families,
        "catalog_verification": {
            "source_index_sha256": catalog,
            "selection_scope": scope,
            "selection_families": families,
        },
        "classification": {
            "materialization_complete": True,
            "expected_usable_shards": 2,
            "usable_shards": 2,
            "failures": [],
        },
    }), encoding="utf-8")
    return catalog


def test_safe_inspection_accepts_compressed_restore_without_unpack_report(tmp_path: Path) -> None:
    from tools.alina_quant_lab_console import inspect_local_safe_corpus

    _write_restore_registry(tmp_path)

    result = inspect_local_safe_corpus(tmp_path)

    assert not (tmp_path / "runtime/recovery/full/UNPACK_REPORT.json").exists()
    assert result["status"] == "RESTORE_RECEIPTS_MATCH_NOT_REHASHED"
    assert result["safe_registry_rows"] == 2
    assert result["selection_scope"] == "COPY_VAULT_ONLY"
    assert "LAB_REHASHES_SHARDS_BEFORE_REPLAY" in result["reason"]


def test_safe_inspection_explains_stale_restore_receipt(tmp_path: Path) -> None:
    from tools.alina_quant_lab_console import inspect_local_safe_corpus

    receipt_catalog = _write_restore_registry(tmp_path)
    catalog_path = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog_path.write_text('{"schema":"updated-fixture"}\n', encoding="utf-8")

    result = inspect_local_safe_corpus(tmp_path)

    assert result["status"] == "NOT_CERTIFIED"
    assert result["reason"] == "RESTORE_REPORT_NOT_BOUND_TO_ACTIVE_SCOPE_AND_CATALOG"
    assert result["reported_usable_shards"] == 2
    assert result["reported_expected_usable_shards"] == 2
    assert result["receipt_catalog_sha256"] == receipt_catalog
    assert result["active_catalog_sha256"] != receipt_catalog
    assert result["receipt_scope"] == "COPY_VAULT_ONLY"


def test_safe_inspection_separates_current_local_cache_from_stale_global_receipt(
    tmp_path: Path,
) -> None:
    from tools.alina_quant_lab_console import inspect_local_safe_corpus

    current_catalog = _write_restore_registry(tmp_path)
    recovery = tmp_path / "runtime" / "recovery" / "full"
    report_path = recovery / "RESTORE_REPORT.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["catalog_verification"]["source_index_sha256"] = "a" * 64
    report_path.write_text(json.dumps(report), encoding="utf-8")

    cache_path = tmp_path / "runtime" / "research_lab" / "copy_vault_safe_hash_cache.json"
    cache_path.parent.mkdir(parents=True)
    cache_path.write_text(json.dumps({
        "schema": "hypersmart.copy_vault_local_safe_hash_cache.v1",
        "catalog_sha256": current_catalog,
        "expected_selection_sha256": "b" * 64,
        "verified": {
            "fill-1": {"identity": [12, 34], "sha256": "c" * 64},
            "book-1": {"identity": [56, 78], "sha256": "d" * 64},
        },
    }), encoding="utf-8")

    result = inspect_local_safe_corpus(tmp_path)

    assert result["status"] == "NOT_CERTIFIED"
    cache = result["copy_vault_local_hash_cache"]
    assert cache["status"] == "CACHE_BOUND_TO_ACTIVE_CATALOG_ONLY"
    assert cache["verified_digest_entries"] == 2
    assert cache["certification"] is False


def test_safe_inspection_rejects_registry_while_restore_is_in_progress(tmp_path: Path) -> None:
    from tools.alina_quant_lab_console import inspect_local_safe_corpus

    _write_restore_registry(tmp_path, run_status="IN_PROGRESS")

    result = inspect_local_safe_corpus(tmp_path)

    assert result["status"] == "NOT_CERTIFIED"
    assert result["reason"] == "SAFE_REGISTRY_NOT_FINAL_FOR_ACTIVE_CATALOG"


def test_safe_research_builds_workspace_then_runs_existing_campaign(
    monkeypatch, tmp_path: Path,
) -> None:
    from hl_observer.backtesting import copy_vault_local_lab as local_lab
    from tools import alina_quant_lab_console as lab

    calls = []
    materializations = []
    progress_messages = []
    campaign_calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return type("Done", (), {"returncode": 0, "stdout": "a" * 40 + "\n"})()

    def fake_materialize(recovery, workspace, *, progress=None):
        materializations.append((recovery, workspace))
        if progress is not None:
            progress("test de progression SAFE")
            progress_messages.append("callback configuré")
        return {
            "status": "UNMEASURABLE", "reason": "NO_SAFE_TEST_FIXTURE",
            "verified_assets": 0, "expected_safe_shards": 0,
            "unique_fills": 0, "unique_books": 0,
        }

    def fake_campaign(workspace, **kwargs):
        campaign_calls.append((workspace, kwargs))
        return {
            "status": "UNMEASURABLE", "reason": "NO_SAFE_TEST_FIXTURE",
            "candidates_tested": 0, "freeze_created": False,
            "economically_proven": False,
        }

    monkeypatch.setattr(lab, "ROOT", tmp_path)
    monkeypatch.setattr(lab, "_open_report", lambda _path: None)
    monkeypatch.setattr(lab.subprocess, "run", fake_run)
    monkeypatch.setattr(local_lab, "materialize_safe_workspace", fake_materialize)
    monkeypatch.setattr(local_lab, "run_local_campaign", fake_campaign)
    monkeypatch.setattr(
        local_lab,
        "run_historical_trade_replay",
        lambda *_args, **_kwargs: {"status": "UNMEASURABLE", "trial_count": 0},
    )
    monkeypatch.setattr(local_lab, "load_improvement_history", lambda _root: [])

    assert lab.main(["--safe-research", "--once"]) == 0
    assert len(calls) == 1
    assert calls[0][0] == ["git", "rev-parse", "HEAD"]
    assert len(materializations) == 1
    assert progress_messages == ["callback configuré"]
    recovery, workspace = materializations[0]
    assert recovery == tmp_path / "runtime" / "recovery" / "full"
    assert workspace.name == "workspace"
    assert workspace.parent.parent.name == "copy_vault_quant_lab"
    assert json.loads((workspace.parent / "resultat.json").read_text(encoding="utf-8"))[
        "network_or_collection_started"
    ] is False


def test_safe_research_replays_valid_rows_when_corpus_is_incomplete(
    monkeypatch, tmp_path: Path,
) -> None:
    from hl_observer.backtesting import copy_vault_local_lab as local_lab
    from tools import alina_quant_lab_console as console

    campaign_calls = []
    historical_calls = []

    monkeypatch.setattr(console, "ROOT", tmp_path)
    monkeypatch.setattr(console, "_open_report", lambda _path: None)
    monkeypatch.setattr(
        console.subprocess, "run",
        lambda *_args, **_kwargs: type("Done", (), {
            "returncode": 0, "stdout": "a" * 40 + "\n",
        })(),
    )
    monkeypatch.setattr(
        local_lab, "materialize_safe_workspace",
        lambda *_args, **_kwargs: {
            "status": "MORE_DATA", "reason": "SAFE_PAYLOAD_ROWS_REJECTED",
            "replay_inputs_available": True, "data_complete": False,
            "verified_assets": 12, "expected_safe_shards": 12,
            "unique_fills": 8, "unique_books": 40,
            "missing_shards": 0, "partial_shards_excluded": 0,
            "payload_rejected_records": 2,
        },
    )
    monkeypatch.setattr(
        local_lab, "evaluate_current_copy_vault",
        lambda *_args, **_kwargs: {"status": "UNMEASURABLE", "reason": "INCOMPLETE"},
    )

    def run_campaign(workspace, **kwargs):
        campaign_calls.append((workspace, kwargs))
        return {
            "status": "MORE_DATA", "reason": "NO_SAFE_LIVE_FORWARD_FILLS",
            "candidates_tested": 0, "freeze_created": False,
            "economically_proven": False, "data_complete": False,
        }

    def run_historical(*_args, **_kwargs):
        historical_calls.append(True)
        return {
            "status": "COMPLETED_EXPLORATORY", "trial_count": 99,
            "improvement_found": False,
        }

    monkeypatch.setattr(local_lab, "run_local_campaign", run_campaign)
    monkeypatch.setattr(local_lab, "run_historical_trade_replay", run_historical)
    monkeypatch.setattr(local_lab, "load_improvement_history", lambda _root: [])

    assert console.main(["--safe-research", "--once"]) == 0

    assert len(campaign_calls) == 1
    assert campaign_calls[0][1]["leader_review_ledger_path"] == (
        tmp_path / "runtime" / "reports" / "copy_vault" / "leader_reviews.jsonl"
    )
    assert len(historical_calls) == 1
    report = json.loads(next(
        (tmp_path / "runtime/reports/copy_vault_quant_lab").glob("*/resultat.json")
    ).read_text(encoding="utf-8"))
    assert report["status"] == "MORE_DATA"
    assert report["safe_inputs"]["data_complete"] is False
    assert report["economic_result"]["economically_proven"] is False
    assert "aucun fill live causal" in report["freeze_verdict"]


def test_legacy_economic_dispatch_keeps_safe_research_separate(monkeypatch) -> None:
    monkeypatch.setattr(lab, "run_economic_lab", lambda **_kw: 47)
    assert lab.main(["--legacy-local-economic"]) == 47


def test_legacy_economic_missing_optional_module_is_no_go(monkeypatch) -> None:
    import builtins
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "hl_observer.backtesting.copy_vault_local_lab":
            raise ImportError("optional module deliberately absent in clean clone")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    assert lab.run_economic_lab() == 2


def test_launcher_default_is_autonomous_and_keeps_safe_and_legacy_modes() -> None:
    """11/12/2026 (Florent : un seul labo à la racine) : le double-clic lance le pilote autonome ; le moteur en continu
    reste disponible par son nom (`safe`), comme `once` et le mode local historique."""
    source = (ROOT / "LANCER_LAB_QUANT_COPY_VAULT.cmd").read_text(encoding="utf-8")
    assert 'if not defined ALINA_LAB_MODE set "ALINA_LAB_MODE=autonome"' in source
    assert '"%ALINA_LAB_MODE%"=="safe"' in source
    assert "--safe-research" in source
    assert '"%ALINA_LAB_MODE%"=="once"' in source
    assert "--safe-research --once" in source
    assert "autonome (defaut, il gere tout seul) / safe (moteur en continu) / once (un passage)" in source
    assert '--legacy-local-economic' in source
    assert '"--tests-only"' not in source

def test_live_report_bundle_includes_safe_coverage_and_payload_rejections(tmp_path: Path) -> None:
    summary = {
        "run_id": "run-test",
        "head": "a" * 40,
        "status": "UNMEASURABLE",
        "economic_result": {
            "status": "UNMEASURABLE", "candidates_tested": 3,
            "freeze_created": False, "pnl_uplift_freeze_count": 2,
        },
        "safe_inputs": {
            "verified_assets": 0,
            "expected_safe_shards": 2,
            "unique_fills": 0,
            "unique_books": 0,
            "payload_audit": {"INVALID_OR_NONCAUSAL_L2_REJECTED": 2},
            "historical_coverage_audit": {
                "expected_release_count": 3,
                "audited_release_count": 2,
                "durable_receipt_release_count": 3,
                "missing_durable_receipt_tags": [],
                "receipt_without_backfill_audit_tags": ["release-3"],
            },
        },
    }

    html_path = lab._write_economic_report_bundle(tmp_path, summary)

    markdown = (tmp_path / "RAPPORT.md").read_text(encoding="utf-8")
    assert "Audit de backfill historique" in markdown
    assert "carnets L2 invalides ou non causaux" in markdown
    assert "hausses PnL TRAIN gelées : 2 (exploratoires)" in markdown
    assert html_path.is_file()
    dashboard = html_path.read_text(encoding="utf-8")
    assert "Hausses mesurées du PnL moyen TRAIN gelées :</b> 2" in dashboard
    assert "exploratoires; le champion reste inchangé sans preuve indépendante" in dashboard


def test_l_etape_1_tourne_dans_un_processus_fils_et_rend_le_meme_resultat(tmp_path, monkeypatch):
    """Mémoire : l'étape qui charge tout le corpus doit rendre sa mémoire avant la recherche."""
    import pytest

    from hl_observer.backtesting import copy_vault_local_lab as local_lab

    # une doublure (tests) reste exécutée sur place, avec les mêmes arguments
    appels = []

    def doublure(recovery, workspace, *, progress=None):
        appels.append((recovery, workspace, progress))
        return {"doublure": True}

    assert lab._materialiser_safe(doublure, tmp_path / "r", tmp_path / "w", progress=None) == {"doublure": True}
    assert appels == [(tmp_path / "r", tmp_path / "w", None)]

    # la vraie fonction part dans un fils : progression relayée, résultat aux types intacts, fichier nettoyé
    outil = tmp_path / "outil_fils.py"
    outil.write_text(
        "import pickle, sys\n"
        "from pathlib import Path\n"
        "print('PROGRES\tétape · 1/2', flush=True)\n"
        "print('ligne ordinaire', flush=True)\n"
        "print('PROGRES\tétape · 2/2', flush=True)\n"
        "if 'echec' in sys.argv[2]:\n"
        "    sys.exit(3)\n"
        "Path(sys.argv[3]).write_bytes(pickle.dumps({'recovery': sys.argv[1], 'jours': {20727: 5}, 'paire': (1, 2)}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(lab, "_OUTIL_MATERIALISER", outil)
    monkeypatch.delenv("ALINA_QUANT_MATERIALISER_ICI", raising=False)
    messages: list[str] = []
    resultat = lab._materialiser_safe(
        local_lab.materialize_safe_workspace, tmp_path / "recovery", tmp_path / "rapport" / "workspace",
        progress=messages.append,
    )
    assert resultat == {"recovery": str(tmp_path / "recovery"), "jours": {20727: 5}, "paire": (1, 2)}
    assert messages == ["étape · 1/2", "étape · 2/2"]
    assert not list((tmp_path / "rapport").glob("*.pickle")) if (tmp_path / "rapport").exists() else True

    # un fils qui échoue n'est jamais pris pour un résultat
    with pytest.raises(RuntimeError, match="MATERIALISATION_SAFE_ECHOUEE"):
        lab._materialiser_safe(local_lab.materialize_safe_workspace, tmp_path / "recovery", tmp_path / "echec" / "w")

    # repli explicite : la vraie fonction sur place
    monkeypatch.setenv("ALINA_QUANT_MATERIALISER_ICI", "1")
    monkeypatch.setattr(local_lab, "materialize_safe_workspace", doublure)
    assert lab._materialiser_safe(local_lab.materialize_safe_workspace, tmp_path / "r", tmp_path / "w") == {"doublure": True}


def test_le_rapport_dit_pourquoi_rien_n_est_mesurable_et_ne_pretend_rien_de_prouve(tmp_path):
    """Cas réel du 2026-11-12 : « non mesurable » partout, « meilleure stratégie prouvée +3,30 USD/jour »
    affiché pour une vieille estimation d'entraînement, « En attente du premier essai » après 128 essais."""
    sonde = {
        "executable": False, "raison": "TRAIN_NOT_EXECUTABLE", "signaux_train": 2607,
        "refus_par_motif": {"L2_CONNECTION_IDENTITY_INCOMPLETE": 259, "STALE_OR_MISSING_EXIT_BOOK": 235},
        "explications": {
            "L2_CONNECTION_IDENTITY_INCOMPLETE": "carnets collectés sans identité de connexion",
            "STALE_OR_MISSING_EXIT_BOOK": "aucun carnet au moment de la sortie",
        },
        "coins_a_collecter": [
            {"coin": "xyz:XYZ100", "non_executables": 812, "motif_principal": "STALE_OR_MISSING_EXIT_BOOK"},
            {"coin": "BTC", "non_executables": 140, "motif_principal": "L2_CONNECTION_IDENTITY_INCOMPLETE"},
        ],
    }
    summary = {
        "run_id": "essai", "status": "MORE_DATA", "head": "abc",
        "economic_result": {"status": "MORE_DATA", "reason": "TRAIN_NOT_EXECUTABLE", "train_executability": sonde,
                            "candidates_tested": 0},
        "current_copy_vault": {"status": "APPROXIMATE_TRAIN_PROXY", "approximation": {"daily_net_usd": 3.3038}},
        "improvement_history": [{"trial_number": 1}, {"trial_number": 2}],
    }
    page = lab._write_economic_html_report(tmp_path, summary).read_text(encoding="utf-8")
    assert "Aucun trade exécutable : la recherche n'a pas été lancée" in page
    assert "<b>2,607</b> signaux" in page and "<b>259</b> × carnets collectés sans identité de connexion" in page
    assert "<b>235</b> × aucun carnet au moment de la sortie" in page
    assert "aucun trade exécutable sur la période d" in page                         # raison en clair
    # la carte de collecte par coin est affichée (ce que les collecteurs doivent cibler)
    assert "Coins à collecter en priorité" in page
    assert "xyz:XYZ100" in page and "<b>812</b>" in page
    assert "generer_coins_lanes.py" in page
    assert "Aucun essai lancé" in page and "En attente du premier essai" not in page
    # la vieille estimation n'est plus présentée comme une stratégie prouvée
    assert "ancienne estimation d" in page and "NON prouvée" in page
    assert "ce que la meilleure stratégie prouvée rapporte" not in page
    assert "chaque palier est un gain prouvé" not in page and "n'est plus mesurable sur les données actuelles" in page

    # un passage qui a réellement tourné sans rien mesurer le dit aussi
    summary["economic_result"] = {"status": "SEARCH_RUNNING", "reason": "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE",
                                  "trials_this_run": 128}
    page = lab._write_economic_html_report(tmp_path, summary).read_text(encoding="utf-8")
    assert "128 essais terminés pendant ce passage" in page and "En attente du premier essai" not in page
    assert "essais terminé ; aucune amélioration prouvée" in page
    assert "Aucun trade exécutable" not in page


def test_le_message_de_rejet_du_gel_cite_le_seuil_REEL_et_non_200_USD():
    """17/11/2026 — le message opérateur disait « la limite de 200 USD de capital paper ».

    Le seuil appliqué est `MAX_GROSS_EXPOSURE_USD` (350 USD : capital paper sans levier), et
    AGENTS.md déclare les mentions de 200 USD « historiques et inactives ». Le rejet lui-même est
    juste — le gel v21 porte `core_notional_usd = 600` — mais l'opérateur lisait un seuil faux.
    Le message est désormais dérivé de la constante : il ne peut plus diverger d'elle.
    """
    import importlib.util
    from pathlib import Path

    from hl_observer.backtesting.copy_vault_protocol import MAX_GROSS_EXPOSURE_USD

    racine = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "console_message_gel", racine / "tools" / "alina_quant_lab_console.py")
    console = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(console)
    message = console.REASON_LABELS["COPY_V21_PAPER_GROSS_EXPOSURE_LIMIT_EXCEEDED"]
    assert f"{MAX_GROSS_EXPOSURE_USD:.0f} USD" in message
    assert "200 USD" not in message
    assert "sans levier" in message
