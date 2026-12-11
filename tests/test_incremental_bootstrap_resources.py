"""Bounded historical bootstrap must resume without losing any source."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import corpus_incremental as INC  # noqa: E402
import logs_recherche as LOGS  # noqa: E402
import pipeline_recherche as PL  # noqa: E402


def test_bootstrap_processes_every_source_once_across_bounded_cycles(
    tmp_path,
    monkeypatch,
):
    source_plan = [f"runtime/data/source-{index}.jsonl" for index in range(5)]
    calls: list[tuple[int, tuple[str, ...]]] = []
    monkeypatch.setenv("HYPERSMART_RECHERCHE_MAX_SOURCES_PER_BOOTSTRAP", "2")
    monkeypatch.setenv("HYPERSMART_RECHERCHE_MAX_BOOTSTRAP_MEGABYTES", "64")

    def cataloguer(
        root,
        rundir,
        *,
        source_offset=0,
        max_sources=None,
        source_paths=None,
        **kwargs,
    ):
        plan = list(source_paths) if source_paths is not None else list(source_plan)
        end = min(len(plan), source_offset + int(max_sources or len(plan)))
        selected = plan[source_offset:end]
        calls.append((source_offset, tuple(selected)))
        sources = [
            {"chemin": path, "format": "jsonl", "sha256": f"sha-{path}"}
            for path in selected
        ]
        return {
            "sources": sources,
            "source_plan": plan,
            "next_source_offset": end,
            "bootstrap_complete": end >= len(plan),
            "accounting": {
                "n_total_detected": len(plan),
                "n_batch_detected": len(selected),
                "n_catalogued": len(selected),
                "n_parsed": len(selected),
                "events": len(selected),
                "octets": len(selected),
            },
        }

    def construire(sources, *, root, max_par_source=None, **kwargs):
        assert max_par_source is None
        return {
            "episodes": [
                {
                    "coin": "BTC",
                    "ts_ms": index,
                    "bid": 99.0,
                    "ask": 101.0,
                    "source": source["chemin"],
                }
                for index, source in enumerate(sources)
            ]
        }

    run_dir = tmp_path / "run"
    first = INC.preparer_historique(
        tmp_path,
        run_dir,
        cataloguer=cataloguer,
        construire=construire,
    )
    second = INC.preparer_historique(
        tmp_path,
        run_dir,
        cataloguer=cataloguer,
        construire=construire,
    )
    third = INC.preparer_historique(
        tmp_path,
        run_dir,
        cataloguer=cataloguer,
        construire=construire,
    )
    cached = INC.preparer_historique(
        tmp_path,
        run_dir,
        cataloguer=cataloguer,
        construire=construire,
    )

    assert first["bootstrap_progress_pct"] == 40.0
    assert second["bootstrap_progress_pct"] == 80.0
    assert third["bootstrap_complete"] is True
    assert third["n_sources_deferred"] == 0
    assert cached["from_cache"] is True
    assert cached["n_sources_parsees_ce_cycle"] == 0
    assert len(cached["corpus"]) == len(source_plan)
    assert cached["replay_scope"]["complete"] is True
    assert [offset for offset, _ in calls] == [0, 2, 4]

    indexed = [
        json.loads(line)
        for line in (run_dir / "historique" / "episodes.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(indexed) == len(source_plan)
    assert {row["source"] for row in indexed} == set(source_plan)
    manifest = json.loads(
        (run_dir / "historique" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["n_sources_processed"] == len(source_plan)
    assert manifest["n_sources_deferred"] == 0


def test_cache_refuses_truthy_string_completion_manifest(tmp_path):
    historical = tmp_path / "run" / "historique"
    historical.mkdir(parents=True)
    (historical / "episodes.jsonl").write_text(
        json.dumps({"coin": "BTC", "ts_ms": 1, "bid": 99, "ask": 101}) + "\n",
        encoding="utf-8",
    )
    (historical / "source_plan.json").write_text(json.dumps(["source.jsonl"]))
    (historical / "manifest.json").write_text(
        json.dumps({"bootstrap_complete": "false", "n_sources": 1, "n_episodes": 1}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="MANIFEST"):
        INC.preparer_historique(
            tmp_path,
            tmp_path / "run",
            cataloguer=lambda *args, **kwargs: pytest.fail("must not trust malformed manifest"),
            construire=lambda *args, **kwargs: pytest.fail("must not rebuild over ambiguous history"),
        )


def test_cache_verifies_every_row_and_manifest_episode_count(tmp_path):
    run_dir = tmp_path / "run"

    def cataloguer(root, rundir, **kwargs):
        return {
            "sources": [{"chemin": "source.jsonl"}],
            "source_plan": ["source.jsonl"],
            "next_source_offset": 1,
            "bootstrap_complete": True,
            "accounting": {"n_total_detected": 1},
        }

    def construire(sources, **kwargs):
        return {"episodes": [{"coin": "BTC", "ts_ms": 1, "bid": 99, "ask": 101}]}

    INC.preparer_historique(tmp_path, run_dir, cataloguer=cataloguer, construire=construire)
    index = run_dir / "historique" / "episodes.jsonl"
    index.write_text(index.read_text(encoding="utf-8") + "null\n", encoding="utf-8")

    with pytest.raises(ValueError, match="CACHE"):
        INC.preparer_historique(tmp_path, run_dir, cataloguer=cataloguer, construire=construire)


def test_cache_filters_complete_index_by_requested_native_market(tmp_path):
    run_dir = tmp_path / "run"

    def cataloguer(root, rundir, **kwargs):
        return {
            "sources": [{"chemin": "source.jsonl"}],
            "source_plan": ["source.jsonl"],
            "next_source_offset": 1,
            "bootstrap_complete": True,
            "accounting": {"n_total_detected": 1},
        }

    def construire(sources, **kwargs):
        return {
            "episodes": [
                {"coin": coin, "ts_ms": ts, "bid": 99, "ask": 101}
                for coin, ts in (("xyz:ABC", 1), ("BTC", 2), ("xyz:ABC", 3))
            ]
        }

    INC.preparer_historique(tmp_path, run_dir, cataloguer=cataloguer, construire=construire)
    result = INC.preparer_historique(
        tmp_path,
        run_dir,
        cataloguer=cataloguer,
        construire=construire,
        coins_to_serve={"xyz:ABC"},
    )

    assert [row["coin"] for row in result["corpus"]] == ["xyz:ABC", "xyz:ABC"]
    assert result["replay_scope"]["kind"] == "MARKET_FILTERED_INDEX"
    assert result["replay_scope"]["n_index_episodes"] == 3
    assert result["replay_scope"]["n_served_episodes"] == 2


def test_incremental_segments_preserve_native_market_and_both_clocks():
    segments = INC.segments_incrementaux(
        [{"symbol": "xyz:ABC", "exchange_ts": 100, "received_at_ms": 120, "bid": 99, "ask": 101}]
    )

    assert segments == [
        {
            "coin": "xyz:ABC",
            "regime": "live",
            "ts_ms": 100,
            "exchange_ts_ms": 100,
            "event_ts_ms": None,
            "received_at_ms": 120,
            "available_at_ms": 120,
            "timestamp_basis": "EXCHANGE_AND_RECEIPT",
            "bid": 99.0,
            "ask": 101.0,
            "fwd_mid": {},
            "_segment": "NEW",
        }
    ]


def test_incremental_segments_exclude_bad_timestamp_and_quote_without_aborting():
    diagnostics = {}
    segments = INC.segments_incrementaux(
        [
            {"coin": "BTC", "bid": 99, "ask": 101},
            {"coin": "BTC", "ts_ms": 2, "bid": True, "ask": 101},
            {"coin": "BTC", "ts_ms": 3, "bid": 102, "ask": 101},
            {"coin": "BTC", "ts_ms": 4, "bid": 99, "ask": 101},
        ],
        diagnostics=diagnostics,
    )

    assert [segment["ts_ms"] for segment in segments] == [4]
    assert diagnostics["n_excluded"] == 3
    assert {row["reason"] for row in diagnostics["exclusions"]} == {
        "TIMESTAMP_MISSING",
        "BID_ASK_INVALID",
        "QUOTE_CROSSED",
    }


def test_incremental_segments_deduplicate_exact_repeats_and_quarantine_conflicts():
    repeated = {
        "coin": "BTC",
        "ts_ms": 7,
        "venue": "HL",
        "source": "bbo",
        "bid": 99,
        "ask": 101,
        "fwd_mid": {"250": 100},
    }
    diagnostics = {}
    segments = INC.segments_incrementaux([repeated] * 5, diagnostics=diagnostics)
    assert len(segments) == 1
    assert diagnostics["n_duplicate"] == 4

    conflict = {**repeated, "ask": 102}
    diagnostics = {}
    segments = INC.segments_incrementaux([repeated, conflict], diagnostics=diagnostics)
    assert segments == []
    assert diagnostics["n_conflict"] == 2


def test_cache_detects_changed_valid_episode_bytes(tmp_path):
    run_dir = tmp_path / "run"

    def cataloguer(root, rundir, **kwargs):
        return {
            "sources": [{"chemin": "source.jsonl"}],
            "source_plan": ["source.jsonl"],
            "next_source_offset": 1,
            "bootstrap_complete": True,
            "accounting": {"n_total_detected": 1},
        }

    def construire(sources, **kwargs):
        return {"episodes": [{"coin": "BTC", "ts_ms": 1, "bid": 99, "ask": 101}]}

    INC.preparer_historique(tmp_path, run_dir, cataloguer=cataloguer, construire=construire)
    index = run_dir / "historique" / "episodes.jsonl"
    index.write_text(
        json.dumps({"coin": "BTC", "ts_ms": 1, "bid": 100, "ask": 101}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="SHA256"):
        INC.preparer_historique(tmp_path, run_dir, cataloguer=cataloguer, construire=construire)


def test_incomplete_bootstrap_is_not_sent_to_trials_or_pnl(tmp_path, monkeypatch):
    def incomplete_history(*args, **kwargs):
        return {
            "corpus": [{"coin": "BTC", "ts_ms": 1, "bid": 99, "ask": 101}],
            "manifest": {"accounting": {}},
            "from_cache": False,
            "n_sources_parsees_ce_cycle": 1,
            "bootstrap_complete": False,
            "bootstrap_progress_pct": 50.0,
            "n_sources_deferred": 1,
            "replay_scope": {
                "kind": "BOOTSTRAP_BATCH",
                "complete": False,
                "reason": "BOOTSTRAP_NOT_COMPLETE",
            },
        }

    monkeypatch.setattr(INC, "preparer_historique", incomplete_history)
    run_dir = tmp_path / "run"

    result = PL.executer_pipeline_donnees_completes(
        tmp_path,
        run_dir,
        code_sha="test-sha",
        new_events=[],
        affected_windows={"coins": ["BTC"]},
    )

    assert result["economic_verdict"] == "MORE_DATA"
    assert result["pnl_admission"] == "BLOCKED_INCOMPLETE_CORPUS"
    assert result["memory_admission"] == "BLOCKED_INCOMPLETE_CORPUS"
    assert result["no_trials_written"] is True
    assert not (run_dir / "ledger" / "trials_results.jsonl").exists()


def test_served_corpus_identity_binds_ordered_rows_and_scope():
    rows = [
        {"coin": "BTC", "ts_ms": 1, "bid": 99, "ask": 101},
        {"coin": "BTC", "ts_ms": 2, "bid": 100, "ask": 102},
    ]
    context = {"mode": "INCREMENTAL", "index_sha256": "a" * 64, "requested_coins": ["BTC"]}

    first = PL._empreinte_corpus_servi(rows, contexte=context)
    same = PL._empreinte_corpus_servi(
        [{"ask": 101, "bid": 99, "ts_ms": 1, "coin": "BTC"}, rows[1]],
        contexte=dict(reversed(list(context.items()))),
    )
    changed_row = PL._empreinte_corpus_servi([rows[0], {**rows[1], "bid": 100.5}], contexte=context)
    changed_scope = PL._empreinte_corpus_servi(rows, contexte={**context, "index_sha256": "b" * 64})
    changed_order = PL._empreinte_corpus_servi(list(reversed(rows)), contexte=context)

    assert len(first) == 64
    assert same == first
    assert changed_row != first
    assert changed_scope != first
    assert changed_order != first


def test_pipeline_passes_served_corpus_identity_to_trial_engine(tmp_path, monkeypatch):
    state = {
        "rows": [{"coin": "BTC", "ts_ms": 1, "bid": 99, "ask": 101}],
        "index_sha": "a" * 64,
    }
    seen_hashes = []

    def complete_history(*args, **kwargs):
        return {
            "corpus": list(state["rows"]),
            "manifest": {"accounting": {}, "episodes_sha256": state["index_sha"], "n_episodes": len(state["rows"])},
            "from_cache": True,
            "n_sources_parsees_ce_cycle": 0,
            "bootstrap_complete": True,
            "bootstrap_progress_pct": 100.0,
            "n_sources_deferred": 0,
            "replay_scope": {
                "kind": "MARKET_FILTERED_INDEX",
                "complete": True,
                "requested_coins": ["BTC"],
                "n_index_episodes": len(state["rows"]),
                "n_served_episodes": len(state["rows"]),
                "n_out_of_scope_episodes": 0,
                "index_sha256": state["index_sha"],
            },
        }

    def capture_pipeline(root, rundir, corpus, *, source_hash, **kwargs):
        seen_hashes.append((list(corpus), source_hash))
        return {"n_pass": 0, "n_variantes": 0}

    monkeypatch.setattr(INC, "preparer_historique", complete_history)
    monkeypatch.setattr(PL, "executer_pipeline_complet", capture_pipeline)
    monkeypatch.setattr(PL, "_ledgers_logs_par_defaut", lambda root: [])
    monkeypatch.setattr(PL, "_ecrire_trial_source_usage", lambda *args: None)
    monkeypatch.setattr(PL, "_ecrire_coverage", lambda *args: None)
    monkeypatch.setattr(LOGS, "analyser", lambda *args: {"n_gaps": 0, "gate_vs_nogate": {}})

    first = PL.executer_pipeline_donnees_completes(
        tmp_path, tmp_path / "run-a", code_sha="test", new_events=[], affected_windows={"coins": ["BTC"]}
    )
    state["rows"] = [{"coin": "BTC", "ts_ms": 1, "bid": 99.5, "ask": 101}]
    state["index_sha"] = "b" * 64
    second = PL.executer_pipeline_donnees_completes(
        tmp_path, tmp_path / "run-b", code_sha="test", new_events=[], affected_windows={"coins": ["BTC"]}
    )

    assert len(seen_hashes) == 2
    assert seen_hashes[0][0] != seen_hashes[1][0]
    assert seen_hashes[0][1] != seen_hashes[1][1]
    assert first["corpus_identity_sha256"] == seen_hashes[0][1]
    assert second["corpus_identity_sha256"] == seen_hashes[1][1]
