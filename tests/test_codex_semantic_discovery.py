import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hl_observer.research.process_memory import load_process_records
from hl_observer.research.research_context import read_repository_head
from hl_observer.research.semantic_discovery import (
    generate_semantic_plans,
    load_catalog,
    rank_semantic_plans,
    summarize_semantic_trials,
)

ROOT = Path(__file__).resolve().parents[1]


def _catalog():
    return {
        "families": {
            "copy_vault": {
                "events": ["external-bbo-move", "trade-burst"],
                "contexts": ["liquid", "volatile"],
                "data_surfaces": ["binance-bbo", "hl-bbo"],
                "temporal_operators": ["lag-100ms", "lag-500ms"],
                "regimes": ["normal", "high-vol"],
                "targets": ["hl-markout"],
                "executions": ["paper-taker"],
                "invalid_combinations": [
                    {"event": "trade-burst", "context": "volatile", "regime": "normal"}
                ],
                "priority_hints": {
                    "data_feasibility": {"binance-bbo": 0.9, "hl-bbo": 1.0},
                    "falsification_cost": {"external-bbo-move": 0.2, "trade-burst": 0.5},
                    "executable_headroom": {"paper-taker": 0.4},
                },
            }
        }
    }


def _ledger_record(plan, *, temporal_operator=None):
    operator = temporal_operator or plan["temporal_operator"]
    mechanism = (
        f"{plan['event']} on {plan['data_surface']} predicts {plan['target']} via {operator}"
    )
    return {
        "record_id": "R-1",
        "hypothesis_id": "H-1",
        "family": plan["family"],
        "stage": "DISCOVERY",
        "mechanism": mechanism,
        "data_surfaces": [plan["data_surface"]],
        "temporal_operator": operator,
        "conditioning": [plan["context"], plan["regime"]],
        "prediction_target": plan["target"],
        "execution_translation": plan["execution"],
        "change_class": "NEW_MECHANISM",
        "rationale": "test",
        "falsification_test": "test",
        "trial_count": 1,
        "baseline": False,
    }


def _failure(plan, record_id):
    return {
        "record_id": record_id,
        "family": plan["family"],
        "mechanism_signature": plan["mechanism_signature"],
        "context": [plan["context"]],
        "change_motif": "candidate",
        "outcome": "FAILURE",
        "evidence_count": 10,
        "confidence": 0.99,
        "failure_reason": "no-edge",
        "success_evidence": None,
        "provenance": "historical",
        "certifying": False,
        "retest_condition": "new-data",
    }


def test_generation_is_deterministic_structured_deduplicated_and_filters_invalid():
    first = generate_semantic_plans(_catalog(), "copy_vault", 40, 7)
    second = generate_semantic_plans(_catalog(), "copy_vault", 40, 7)
    assert first == second
    assert len({p["semantic_key"] for p in first}) == len(first)
    assert all(p["family"] == "copy_vault" for p in first)
    assert not any(
        p["event"] == "trade-burst"
        and p["context"] == "volatile"
        and p["regime"] == "normal"
        for p in first
    )
    assert all("data_feasibility" in p for p in first)
    assert all(
        p["data_feasibility_basis"] == "CATALOG_PRIOR_UNVERIFIED"
        and p["data_availability_status"] == "NOT_CHECKED"
        and p["physical_data_verified"] is False
        for p in first
    )


def test_trial_accounting_keeps_duplicate_semantic_attempts_for_multiple_testing():
    result = summarize_semantic_trials(
        [
            {"trial_id": "T-1", "semantic_key": "same", "outcome": "REJECTED"},
            {"trial_id": "T-2", "semantic_key": "same", "outcome": "PROVEN"},
        ]
    )
    assert result["trial_count"] == 2
    assert result["pbo_trial_count"] == 2
    assert result["dsr_trial_count"] == 2
    assert result["semantic_key_counts"] == {"same": 2}
    assert result["duplicate_semantic_keys"] == ["same"]


def test_trial_accounting_rejects_duplicate_trial_id():
    with pytest.raises(ValueError, match="duplicate trial_id"):
        summarize_semantic_trials(
            [
                {"trial_id": "T-1", "semantic_key": "a", "outcome": "REJECTED"},
                {"trial_id": "T-1", "semantic_key": "b", "outcome": "REJECTED"},
            ]
        )


def test_disabled_family_is_refused_before_semantic_generation():
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:lead_lag"):
        generate_semantic_plans({}, "lead_lag", 40, 7)


def test_disabled_semantic_cli_writes_no_shortlist_or_status(tmp_path):
    catalog_path = tmp_path / "invalid-if-read.json"
    output = tmp_path / "shortlist.json"
    status = tmp_path / "status.json"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(ROOT / "tools/codex_semantic_discovery.py"),
            "--family",
            "lead_lag",
            "--catalog",
            str(catalog_path),
            "--out",
            str(output),
            "--status-out",
            str(status),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "DISABLED_BY_SCOPE:lead_lag" in result.stderr
    assert not output.exists()
    assert not status.exists()


def test_shortlist_prioritizes_distinct_mechanisms_before_timing_variants():
    catalog = load_catalog(
        ROOT / ".agents/skills/alina-quant-research/references/semantic-catalog-v32.json"
    )
    plans = generate_semantic_plans(catalog, "copy_vault", 2000, 0)
    assert len({plan["mechanism_signature"] for plan in plans}) >= 12
    selected = rank_semantic_plans(plans, [], [], 12)
    assert len(selected) == 12
    assert len({plan["mechanism_signature"] for plan in selected}) == 12
    assert len({plan["archetype_key"] for plan in selected}) >= 5
    # A surface/timing combination is not a distinct economic mechanism. Keep
    # breadth across the causal event -> outcome pair before spending slots on
    # alternative measurements or execution styles.
    assert len({(plan["event"], plan["target"]) for plan in selected}) >= 5
    assert len({plan["causal_archetype_key"] for plan in selected}) >= 5


def test_shortlist_carries_measured_law_reopening_conditions_without_vetoing():
    plan = generate_semantic_plans(_catalog(), "copy_vault", 40, 7)[0]

    selected = rank_semantic_plans([plan], [], [], 1)

    assert len(selected) == 1
    memory = selected[0]["prior_measured_law_memory"]
    assert memory["policy"] == "ADVISORY_ONLY"
    assert memory["evidence_status"] == "HISTORICAL_REQUIRES_REVALIDATION"
    matches = {item["key"]: item for item in memory["matches"]}
    assert "copy_global" in matches
    assert matches["copy_global"]["verdict"] == "REFUTE"
    assert matches["copy_global"]["reopen_condition"]


def test_catalog_rejects_invalid_rule_values_outside_declared_axes(tmp_path):
    catalog = _catalog()
    catalog["families"]["copy_vault"]["invalid_combinations"] = [
        {"regime": "typo-regime"}
    ]
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid_combinations.*regime.*declared"):
        load_catalog(path)


def test_ranking_vetoes_only_matching_failed_context_and_is_deterministic():
    plans = generate_semantic_plans(_catalog(), "copy_vault", 40, 3)
    failed_plan = plans[0]
    failed = [_failure(failed_plan, "PM-1"), _failure(failed_plan, "PM-2")]
    ranked = rank_semantic_plans(plans, [], failed, 5)
    assert ranked == rank_semantic_plans(plans, [], failed, 5)
    assert all(
        not (
            p["mechanism_signature"] == failed_plan["mechanism_signature"]
            and p["context"] == failed_plan["context"]
        )
        for p in ranked
    )
    assert len(ranked) <= 5
    assert all("priority_components" in p for p in ranked)


def test_unverified_catalog_data_feasibility_does_not_change_priority():
    plan = generate_semantic_plans(_catalog(), "copy_vault", 40, 17)[0]
    low_prior = {**plan, "data_feasibility": 0.0}
    high_prior = {**plan, "data_feasibility": 1.0}

    low = rank_semantic_plans([low_prior], [], [], 1)[0]
    high = rank_semantic_plans([high_prior], [], [], 1)[0]

    assert low["priority_score"] == high["priority_score"]
    assert low["priority_components"]["catalog_data_feasibility_prior"] == 0.0
    assert high["priority_components"]["catalog_data_feasibility_prior"] == 1.0
    assert low["priority_components"]["data_feasibility_rank_signal"] == 0.5
    assert high["priority_components"]["data_feasibility_rank_signal"] == 0.5
    assert high["data_availability_status"] == "NOT_CHECKED"
    assert high["physical_data_verified"] is False


def test_ranking_includes_regime_in_negative_memory_context():
    plans = generate_semantic_plans(_catalog(), "copy_vault", 80, 5)
    normal = next(plan for plan in plans if plan["regime"] == "normal")
    other_regime = next(
        plan
        for plan in plans
        if plan["regime"] != normal["regime"]
        and all(
            plan[field] == normal[field]
            for field in (
                "event",
                "context",
                "data_surface",
                "temporal_operator",
                "target",
                "execution",
            )
        )
    )
    failures = [_failure(normal, "PM-R1"), _failure(normal, "PM-R2")]
    for failure in failures:
        failure["context"] = [normal["context"], normal["regime"]]

    ranked = rank_semantic_plans([other_regime], [], failures, 1)

    assert [plan["semantic_key"] for plan in ranked] == [other_regime["semantic_key"]]


def test_ranking_filters_near_semantic_duplicate_from_ledger():
    plans = generate_semantic_plans(_catalog(), "copy_vault", 80, 11)
    left = next(
        plan
        for plan in plans
        if any(
            other["event"] == plan["event"]
            and other["context"] == plan["context"]
            and other["data_surface"] == plan["data_surface"]
            and other["regime"] == plan["regime"]
            and other["target"] == plan["target"]
            and other["execution"] == plan["execution"]
            and other["temporal_operator"] != plan["temporal_operator"]
            for other in plans
        )
    )
    right = next(
        other
        for other in plans
        if other["event"] == left["event"]
        and other["context"] == left["context"]
        and other["data_surface"] == left["data_surface"]
        and other["regime"] == left["regime"]
        and other["target"] == left["target"]
        and other["execution"] == left["execution"]
        and other["temporal_operator"] != left["temporal_operator"]
    )
    ranked = rank_semantic_plans([right], [_ledger_record(left)], [], 1)
    assert ranked == []


def test_ranking_keeps_material_single_axis_change_from_ledger():
    plans = generate_semantic_plans(_catalog(), "copy_vault", 80, 13)
    left = next(
        plan
        for plan in plans
        if any(
            other["data_surface"] != plan["data_surface"]
            and all(
                other[field] == plan[field]
                for field in (
                    "event",
                    "context",
                    "temporal_operator",
                    "regime",
                    "target",
                    "execution",
                )
            )
            for other in plans
        )
    )
    right = next(
        other
        for other in plans
        if other["data_surface"] != left["data_surface"]
        and all(
            other[field] == left[field]
            for field in (
                "event",
                "context",
                "temporal_operator",
                "regime",
                "target",
                "execution",
            )
        )
    )

    ranked = rank_semantic_plans([right], [_ledger_record(left)], [], 1)

    assert [plan["semantic_key"] for plan in ranked] == [right["semantic_key"]]


def test_cross_venue_history_stays_readable_but_generation_is_disabled():
    catalog = load_catalog(
        ROOT / ".agents/skills/alina-quant-research/references/semantic-catalog-v32.json"
    )
    history = load_process_records(
        ROOT / "docs/quant/HISTORICAL_EXPERIMENT_MEMORY.jsonl"
    )

    assert all(record["family"] in {"copy_vault", "lead_lag", "cross_venue_dislocation_v2"} for record in history)
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:cross_venue_dislocation"):
        generate_semantic_plans(catalog, "cross_venue_dislocation_v2", 2000, 0)


def test_semantic_cli_marks_retest_evidence_as_an_unverified_assertion(tmp_path):
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(json.dumps(_catalog()), encoding="utf-8")
    plans = generate_semantic_plans(_catalog(), "copy_vault", 40, 3)
    failed_plan = plans[0]
    historical = tmp_path / "historical.jsonl"
    historical.write_text(
        "\n".join(
            json.dumps(_failure(failed_plan, record_id))
            for record_id in ("PM-H1", "PM-H2")
        )
        + "\n",
        encoding="utf-8",
    )
    runtime = tmp_path / "runtime.jsonl"
    runtime.write_text("", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("", encoding="utf-8")

    def run(extra_args):
        output = tmp_path / ("with-retest.json" if extra_args else "without-retest.json")
        status = tmp_path / ("with-status.json" if extra_args else "without-status.json")
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                str(ROOT / "tools/codex_semantic_discovery.py"),
                "--family",
                "copy_vault",
                "--pool-size",
                "40",
                "--shortlist",
                "40",
                "--seed",
                "3",
                "--catalog",
                str(catalog_path),
                "--ledger",
                str(ledger),
                "--process-memory",
                str(runtime),
                "--historical-process-memory",
                str(historical),
                "--out",
                str(output),
                "--status-out",
                str(status),
                *extra_args,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(output.read_text(encoding="utf-8"))

    without_retest = run([])
    assert without_retest["retest_evidence_status"] == "NONE"
    assert failed_plan["semantic_key"] not in {
        plan["semantic_key"] for plan in without_retest["shortlist"]
    }

    with_retest = run(["--retest-evidence", "new-data"])
    assert with_retest["retest_evidence_status"] == "UNVERIFIED_ASSERTION"
    assert with_retest["certifying"] is False
    assert failed_plan["semantic_key"] in {
        plan["semantic_key"] for plan in with_retest["shortlist"]
    }


def test_semantic_status_preserves_multiple_families_and_binds_to_head(tmp_path):
    status = tmp_path / "semantic-status.json"
    ledger = tmp_path / "ledger.jsonl"
    runtime = tmp_path / "runtime.jsonl"
    historical = tmp_path / "historical.jsonl"
    for path in (ledger, runtime, historical):
        path.write_text("", encoding="utf-8")

    legacy_status = {
        "family": "lead_lag",
        "generated": 120,
        "shortlisted": 8,
        "filtered_before_llm": 112,
    }
    status.write_text(
        json.dumps({"schema_version": 2, "head": read_repository_head(ROOT), "families": {"lead_lag": legacy_status}}),
        encoding="utf-8",
    )
    for family in ("copy_vault",):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                str(ROOT / "tools/codex_semantic_discovery.py"),
                "--family",
                family,
                "--pool-size",
                "10",
                "--shortlist",
                "2",
                "--ledger",
                str(ledger),
                "--process-memory",
                str(runtime),
                "--historical-process-memory",
                str(historical),
                "--status-out",
                str(status),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr

    payload = json.loads(status.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 2
    assert len(payload["head"]) == 40
    assert set(payload["families"]) == {"copy_vault", "lead_lag"}
    assert payload["families"]["lead_lag"] == legacy_status


def test_semantic_cli_runs_from_clean_interpreter_without_touching_repo_runtime(tmp_path):
    output = tmp_path / "shortlist.json"
    status = tmp_path / "status.json"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(ROOT / "tools/codex_semantic_discovery.py"),
            "--family",
            "copy_vault",
            "--pool-size",
            "40",
            "--shortlist",
            "5",
            "--out",
            str(output),
            "--status-out",
            str(status),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(output.read_text(encoding="utf-8"))
    accounting = json.loads(status.read_text(encoding="utf-8"))
    assert payload["certifying"] is False
    assert payload["data_availability_status"] == "NOT_CHECKED"
    assert payload["physical_data_verified"] is False
    family_status = accounting["families"]["copy_vault"]
    assert family_status["filtered_before_llm"] == family_status["generated"] - 5
    assert family_status["data_availability_status"] == "NOT_CHECKED"
    assert family_status["physical_data_verified"] is False


def test_semantic_cli_binds_shortlist_to_exact_inputs_without_changing_ranking(tmp_path):
    catalog_path = tmp_path / "catalog.json"
    catalog_bytes = json.dumps(_catalog(), sort_keys=True).encode("utf-8")
    catalog_path.write_bytes(catalog_bytes)
    input_paths = {
        "catalog": catalog_path,
        "hypothesis_ledger": tmp_path / "ledger.jsonl",
        "runtime_process_memory": tmp_path / "runtime.jsonl",
        "historical_process_memory": tmp_path / "historical.jsonl",
    }
    for name, path in input_paths.items():
        if name not in {"catalog", "runtime_process_memory"}:
            path.write_bytes(b"")

    output = tmp_path / "shortlist.json"
    status = tmp_path / "status.json"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(ROOT / "tools/codex_semantic_discovery.py"),
            "--family",
            "copy_vault",
            "--pool-size",
            "40",
            "--shortlist",
            "5",
            "--seed",
            "3",
            "--catalog",
            str(input_paths["catalog"]),
            "--ledger",
            str(input_paths["hypothesis_ledger"]),
            "--process-memory",
            str(input_paths["runtime_process_memory"]),
            "--historical-process-memory",
            str(input_paths["historical_process_memory"]),
            "--out",
            str(output),
            "--status-out",
            str(status),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(output.read_text(encoding="utf-8"))
    source_inputs = payload["source_inputs"]
    for input_name, path in input_paths.items():
        fingerprint = source_inputs[input_name]
        if input_name == "runtime_process_memory":
            assert fingerprint == {
                "path": f"external/{path.name}",
                "status": "MISSING",
                "size_bytes": None,
                "sha256": None,
            }
        else:
            content = path.read_bytes()
            assert fingerprint == {
                "path": f"external/{path.name}",
                "status": "VERIFIED",
                "size_bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        assert str(tmp_path) not in fingerprint["path"]

    assert (payload["pool_size"], payload["shortlist_limit"], payload["seed"]) == (40, 5, 3)
    expected = rank_semantic_plans(
        generate_semantic_plans(_catalog(), "copy_vault", 40, 3), [], [], 5
    )
    assert payload["shortlist"] == expected
    assert json.loads(status.read_text(encoding="utf-8"))["families"]["copy_vault"][
        "source_inputs"
    ] == source_inputs
    first_receipt = output.read_bytes()
    repeated = subprocess.run(
        result.args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert repeated.returncode == 0, repeated.stderr
    assert output.read_bytes() == first_receipt
