import hashlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hl_observer.research.process_memory import ProcessMemoryValidationError
from hl_observer.research.research_context import (
    SEMANTIC_REQUIRED_SOURCE_INPUTS,
    _select_family,
    build_research_context,
    fingerprint_semantic_inputs,
    semantic_input_paths,
)

ROOT = Path(__file__).resolve().parents[1]


def _memory_record(record_id: str, provenance: str) -> dict:
    return {
        "schema_version": 1,
        "record_id": record_id,
        "family": "lead_lag",
        "mechanism_signature": "test-mechanism",
        "context": ["normal"],
        "change_motif": "test",
        "outcome": "FAILURE",
        "evidence_count": 8,
        "confidence": 0.95,
        "failure_reason": "test failure",
        "success_evidence": None,
        "provenance": provenance,
        "certifying": False,
        "retest_condition": "new evidence",
    }


def _install_head(root: Path, sha: str) -> None:
    git_dir = root / ".git"
    (git_dir / "refs/heads").mkdir(parents=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git_dir / "refs/heads/main").write_text(sha + "\n", encoding="utf-8")


def _semantic_source_inputs(root: Path) -> tuple[dict[str, dict], dict[str, Path]]:
    paths = semantic_input_paths(root)
    for name in SEMANTIC_REQUIRED_SOURCE_INPUTS:
        path = paths[name]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"source:{name}\n", encoding="utf-8")
    return fingerprint_semantic_inputs(root, paths), paths


def test_context_auto_selects_underworked_family_and_stays_compact(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("", encoding="utf-8")
    memory = tmp_path / "memory.jsonl"
    memory.write_text("", encoding="utf-8")
    context = build_research_context(
        tmp_path,
        family=None,
        ledger_path=ledger,
        process_memory_path=memory,
    )
    assert context["family"] == "copy_vault"
    assert context["head"] == "UNKNOWN"
    assert context["next_actions"]
    assert len(json.dumps(context, separators=(",", ":"))) < 6000
    assert context["network_io"] is False
    assert context["quota_policy"]["resume_source"] == "compact_context_only"
    assert context["quota_policy"]["full_history_scan"] is False
    assert context["quota_policy"]["raw_log_scan"] is False


def test_auto_scope_ignores_historical_trial_counts_for_disabled_families():
    records = [
        {"family": "lead_lag", "trial_count": 0},
        {"family": "cross_venue_dislocation_v2", "trial_count": 0},
    ]

    assert _select_family(records) == "copy_vault"


def test_context_rejects_explicit_disabled_family_before_building_context(tmp_path):
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:lead_lag"):
        build_research_context(tmp_path, family="lead_lag")


def test_context_cli_refuses_disabled_family_without_writing_output(tmp_path):
    output = tmp_path / "blocked.json"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(ROOT / "tools/codex_research_context.py"),
            "--family",
            "lead_lag",
            "--out",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "DISABLED_BY_SCOPE:lead_lag" in result.stderr
    assert not output.exists()


def test_context_reads_exact_head_without_shelling_out(tmp_path):
    sha = "1" * 40
    _install_head(tmp_path, sha)
    context = build_research_context(tmp_path)
    assert context["head"] == sha


def test_context_reads_exact_head_from_linked_worktree_common_dir(tmp_path):
    worktree_git_dir = tmp_path / "git-meta/worktrees/codex"
    common_git_dir = tmp_path / "git-meta"
    worktree_git_dir.mkdir(parents=True)
    (common_git_dir / "refs/heads").mkdir(parents=True)
    (tmp_path / ".git").write_text(
        "gitdir: git-meta/worktrees/codex\n", encoding="utf-8"
    )
    (worktree_git_dir / "HEAD").write_text(
        "ref: refs/heads/codex-discovery-v32\n", encoding="utf-8"
    )
    (worktree_git_dir / "commondir").write_text("../..\n", encoding="utf-8")
    sha = "2" * 40
    (common_git_dir / "refs/heads/codex-discovery-v32").write_text(
        sha + "\n", encoding="utf-8"
    )

    context = build_research_context(tmp_path)

    assert context["head"] == sha


def test_context_reports_only_fresh_valid_canonical_runtime_data_bbo_surface(tmp_path):
    bbo = tmp_path / "runtime/data/bbo_synchro.jsonl"
    bbo.parent.mkdir(parents=True)
    bbo.write_text("{}\n", encoding="utf-8")

    context = build_research_context(tmp_path)

    assert "runtime/data/bbo_synchro.jsonl" in context["data_surface_hints"]

    bbo.write_text("not-json\n", encoding="utf-8")
    malformed = build_research_context(tmp_path)
    assert "runtime/data/bbo_synchro.jsonl" not in malformed["data_surface_hints"]

    bbo.write_text("{}\n", encoding="utf-8")
    stale = time.time() - 3600
    os.utime(bbo, (stale, stale))
    stale_context = build_research_context(tmp_path)
    assert "runtime/data/bbo_synchro.jsonl" not in stale_context["data_surface_hints"]


def test_context_reports_semantic_candidates_filtered_before_llm_for_exact_head(tmp_path):
    sha = "3" * 40
    _install_head(tmp_path, sha)
    source_inputs, _ = _semantic_source_inputs(tmp_path)
    shortlist = tmp_path / "runtime/codex_research/SEMANTIC_SHORTLIST.json"
    shortlist.parent.mkdir(parents=True, exist_ok=True)
    shortlist.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "head": sha,
                "family": "copy_vault",
                "shortlist": [
                    {
                        "semantic_key": "a" * 64,
                        "family": "copy_vault",
                        "event": "leader-exit",
                        "context": "persistent-leader",
                        "data_surface": "user-fills",
                        "temporal_operator": "lag-250ms",
                        "regime": "normal",
                        "target": "leader-exit-markout",
                        "execution": "paper-depth-aware",
                        "mechanism": "wallet exit flow predicts executable net markout",
                        "data_availability_status": "NOT_CHECKED",
                        "physical_data_verified": False,
                        "data_feasibility_basis": "CATALOG_PRIOR_UNVERIFIED",
                        "prior_measured_law_memory": {
                            "source": "src/hl_observer/research/lois_mesurees.py",
                            "policy": "ADVISORY_ONLY",
                            "evidence_status": "HISTORICAL_REQUIRES_REVALIDATION",
                            "matches": [
                                {
                                    "key": "copy_global",
                                    "verdict": "REFUTE",
                                    "date": "2026-12-02",
                                    "title": "Global copy trading did not cover costs",
                                    "measured_summary": "Negative net return across held-out signals.",
                                    "reopen_condition": "New independent data and a causal net replay.",
                                }
                            ],
                        },
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    shortlist_output = fingerprint_semantic_inputs(
        tmp_path, {"shortlist": shortlist}
    )["shortlist"]
    status = tmp_path / "runtime/codex_research/SEMANTIC_DISCOVERY_STATUS.json"
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "head": sha,
                "families": {
                    "copy_vault": {
                        "family": "copy_vault",
                        "generated": 2000,
                        "shortlisted": 1,
                        "filtered_before_llm": 1999,
                        "data_availability_status": "NOT_CHECKED",
                        "physical_data_verified": False,
                        "certifying": False,
                        "source_inputs": source_inputs,
                        "shortlist_output": shortlist_output,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    context = build_research_context(tmp_path, family="copy_vault")
    assert context["trial_accounting"]["semantic_candidates_filtered_before_llm"] == 1999
    assert context["semantic_discovery"]["available"] is True
    assert context["semantic_discovery"]["data_availability_status"] == "NOT_CHECKED"
    assert context["semantic_discovery"]["physical_data_verified"] is False
    assert context["semantic_discovery"]["certifying"] is False
    preview = context["semantic_discovery"]["shortlist_preview"]
    assert preview[0]["prior_measured_law_memory"]["matches"][0]["key"] == "copy_global"
    assert "raw_records" not in context
    assert "raw_logs" not in context

    status_payload = json.loads(status.read_text(encoding="utf-8"))
    original_status = status.read_text(encoding="utf-8")
    original_shortlist = shortlist.read_text(encoding="utf-8")
    inconsistent_counts = json.loads(original_status)
    inconsistent_counts["families"]["copy_vault"]["filtered_before_llm"] += 1
    status.write_text(json.dumps(inconsistent_counts), encoding="utf-8")
    count_mismatch = build_research_context(tmp_path, family="copy_vault")
    assert count_mismatch["semantic_discovery"]["available"] is False
    status.write_text(original_status, encoding="utf-8")

    malformed_shortlist = json.loads(original_shortlist)
    malformed_shortlist["family"] = "lead_lag"
    shortlist.write_text(json.dumps(malformed_shortlist) + "\n", encoding="utf-8")
    malformed_status = json.loads(original_status)
    malformed_status["families"]["copy_vault"]["shortlist_output"] = (
        fingerprint_semantic_inputs(tmp_path, {"shortlist": shortlist})["shortlist"]
    )
    status.write_text(json.dumps(malformed_status), encoding="utf-8")
    malformed = build_research_context(tmp_path, family="copy_vault")
    assert malformed["semantic_discovery"]["available"] is False
    status.write_text(original_status, encoding="utf-8")
    shortlist.write_text(original_shortlist, encoding="utf-8")

    corpus = tmp_path / "corpus" / "t001"
    corpus.mkdir(parents=True)
    ordres = [{"signal_ts_ms": 100, "causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT",
               "signal_source": "LIVE_POLL", "first_event_id": f"e{i}", "member_events": [
                   {"event_id": f"e{i}", "source": "LIVE_POLL", "causal_forward_eligible": True,
                    "ts_ms": 90, "local_receipt_at_ms": 100}]} for i in range(2)]
    livre = {"coin": "BTC", "ts_ms": 100, "received_at_ms": 100, "exchange_ts_ms": 90,
             "causal_observation": True, "data_origin": "REAL_OBSERVED", "source": "HYPERLIQUID_L2_WS",
             "connection_id": "c1", "l2_gap_epoch": 0, "bid": 99, "ask": 101,
             "bids5": [[99, 2]], "asks5": [[101, 2]]}
    contenus = {"metaordres.jsonl": "".join(json.dumps(o) + "\n" for o in ordres),
                "carnets.jsonl": json.dumps({"coin": "BTC", "carnets": [livre] * 3}) + "\n"}
    hashes = {}
    for filename, key in (("metaordres.jsonl", "sha256_metaordres"), ("carnets.jsonl", "sha256_carnets")):
        content = contenus[filename].encode("utf-8")
        (corpus / filename).write_bytes(content)
        hashes[key] = hashlib.sha256(content).hexdigest()
    (corpus / "MANIFESTE.json").write_text(json.dumps({"format_version": 1, **hashes}), encoding="utf-8")
    reference = tmp_path / "reference.json"
    reference.write_text(json.dumps({"tranches": [{"tranche": "t001", **hashes}]}), encoding="utf-8")
    sample = {
        "scope": "LOCAL_EXPLORATORY_SAMPLE", "safe_certified": False, "replay_coverage_proven": False,
        "checked_surfaces": ["user-fills", "hl-bbo"], "observed_counts": {"user-fills": 2, "hl-bbo": 3},
        "reference_sha256": hashlib.sha256(reference.read_bytes()).hexdigest(),
        "source_binding": {"reference": "reference.json", "root": "corpus"},
        "tranches": [{"tranche": "t001", **hashes}],
    }
    checked_shortlist = json.loads(original_shortlist)
    checked_shortlist["exploratory_sample"] = sample
    checked_shortlist["shortlist"][0].update({
        "data_availability_status": "OBSERVED_IN_EXPLORATORY_SAMPLE",
        "data_feasibility_basis": "VERIFIED_LOCAL_SAMPLE_SCHEDULING_ONLY", "sample_observations": 2,
    })
    shortlist.write_text(json.dumps(checked_shortlist), encoding="utf-8")
    checked_status = json.loads(original_status)
    checked_family = checked_status["families"]["copy_vault"]
    checked_family.update({
        "data_availability_status": "EXPLORATORY_SAMPLE_CHECKED", "exploratory_sample": sample,
        "shortlist_output": fingerprint_semantic_inputs(tmp_path, {"shortlist": shortlist})["shortlist"],
    })
    status.write_text(json.dumps(checked_status), encoding="utf-8")
    checked = build_research_context(tmp_path, family="copy_vault")["semantic_discovery"]
    assert checked["available"] is True and checked["certifying"] is False
    assert checked["shortlist_preview"][0]["sample_observations"] == 2
    (corpus / "carnets.jsonl").write_bytes(b"corrompu")
    assert build_research_context(tmp_path, family="copy_vault")["semantic_discovery"]["available"] is False
    status.write_text(original_status, encoding="utf-8")
    shortlist.write_text(original_shortlist, encoding="utf-8")

    for field, value in (
        ("data_availability_status", "VERIFIED"),
        ("physical_data_verified", True),
        ("certifying", True),
    ):
        tampered = json.loads(json.dumps(status_payload))
        tampered["families"]["copy_vault"][field] = value
        status.write_text(json.dumps(tampered), encoding="utf-8")
        rejected = build_research_context(tmp_path, family="copy_vault")
        assert rejected["semantic_discovery"]["available"] is False
        assert rejected["semantic_discovery"]["data_availability_status"] == "UNKNOWN"


def test_context_rejects_semantic_status_when_engine_source_fingerprint_is_stale(tmp_path):
    sha = "6" * 40
    _install_head(tmp_path, sha)
    source_inputs, _ = _semantic_source_inputs(tmp_path)
    source_inputs["semantic_engine"]["sha256"] = "0" * 64
    status = tmp_path / "runtime/codex_research/SEMANTIC_DISCOVERY_STATUS.json"
    status.parent.mkdir(parents=True)
    status.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "head": sha,
                "families": {
                    "copy_vault": {
                        "family": "copy_vault",
                        "generated": 2000,
                        "shortlisted": 12,
                        "filtered_before_llm": 1988,
                        "source_inputs": source_inputs,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    context = build_research_context(tmp_path, family="copy_vault")

    assert context["semantic_discovery"]["available"] is False


def test_context_rejects_semantic_status_when_shortlist_artifact_sha_is_stale(tmp_path):
    sha = "7" * 40
    _install_head(tmp_path, sha)
    source_inputs, _ = _semantic_source_inputs(tmp_path)
    shortlist = tmp_path / "runtime/codex_research/SEMANTIC_SHORTLIST.json"
    shortlist.parent.mkdir(parents=True, exist_ok=True)
    shortlist.write_text('{"shortlist":[{"event":"leader-exit"}]}\n', encoding="utf-8")
    shortlist_output = fingerprint_semantic_inputs(
        tmp_path, {"shortlist": shortlist}
    )["shortlist"]
    status = tmp_path / "runtime/codex_research/SEMANTIC_DISCOVERY_STATUS.json"
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "head": sha,
                "families": {
                    "copy_vault": {
                        "family": "copy_vault",
                        "generated": 20,
                        "shortlisted": 1,
                        "filtered_before_llm": 19,
                        "source_inputs": source_inputs,
                        "shortlist_output": shortlist_output,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    shortlist.write_text('{"shortlist":[]}\n', encoding="utf-8")

    context = build_research_context(tmp_path, family="copy_vault")

    assert context["semantic_discovery"]["available"] is False


def test_context_rejects_semantic_status_from_another_head(tmp_path):
    _install_head(tmp_path, "4" * 40)
    status = tmp_path / "runtime/codex_research/SEMANTIC_DISCOVERY_STATUS.json"
    status.parent.mkdir(parents=True)
    status.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "head": "5" * 40,
                "families": {
                    "copy_vault": {
                        "family": "copy_vault",
                        "generated": 2000,
                        "shortlisted": 12,
                        "filtered_before_llm": 1988,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    context = build_research_context(tmp_path, family="copy_vault")

    assert context["semantic_discovery"]["available"] is False
    assert context["trial_accounting"]["semantic_candidates_filtered_before_llm"] == 0


def test_context_rejects_duplicate_ids_across_historical_and_runtime_memory(tmp_path):
    historical = tmp_path / "docs/quant/HISTORICAL_EXPERIMENT_MEMORY.jsonl"
    historical.parent.mkdir(parents=True)
    historical.write_text(
        json.dumps(_memory_record("PM-DUP", "historical")) + "\n",
        encoding="utf-8",
    )
    runtime = tmp_path / "runtime-memory.jsonl"
    runtime.write_text(
        json.dumps(_memory_record("PM-DUP", "runtime")) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ProcessMemoryValidationError, match="duplicate record_id PM-DUP"):
        build_research_context(
            tmp_path,
            process_memory_path=runtime,
        )


def test_context_cli_runs_from_clean_isolated_interpreter():
    result = subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools/codex_research_context.py"), "--auto"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["family"] == "copy_vault"
    assert payload["network_io"] is False
    assert payload["quota_policy"]["resume_source"] == "compact_context_only"


@pytest.mark.parametrize("blocked", [False, True])
def test_context_cli_json_is_safe_for_legacy_windows_code_page(monkeypatch, blocked):
    from tools import codex_research_context

    expected = (
        {"status": "BLOCKED", "error": "unavailable −"}
        if blocked
        else {"family": "copy_vault", "label": "− leader markout"}
    )

    def build_context(*args, **kwargs):
        if blocked:
            raise ValueError("unavailable −")
        return expected

    monkeypatch.setattr(codex_research_context, "build_research_context", build_context)
    monkeypatch.setattr(sys, "argv", ["codex_research_context.py", "--auto"])
    stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", write_through=True)
    stderr = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", write_through=True)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert codex_research_context.main() == (2 if blocked else 0)
    selected_stream = stderr if blocked else stdout
    selected_stream.flush()

    payload = json.loads(selected_stream.buffer.getvalue().decode("cp1252"))
    assert payload == expected


def test_context_cli_file_output_preserves_unicode_as_utf8(monkeypatch, tmp_path):
    from tools import codex_research_context

    expected = {"family": "copy_vault", "label": "− leader markout"}
    output = tmp_path / "context.json"
    monkeypatch.setattr(codex_research_context, "build_research_context", lambda *args, **kwargs: expected)
    monkeypatch.setattr(sys, "argv", ["codex_research_context.py", "--auto", "--out", str(output)])

    assert codex_research_context.main() == 0

    raw = output.read_bytes()
    assert "−".encode() in raw
    assert json.loads(raw.decode("utf-8")) == expected
