import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hl_observer.research.hypothesis_ledger import validate_record
from hl_observer.research.process_memory import (
    ProcessMemoryValidationError,
    candidate_memory_effect,
    load_process_records,
    process_memory_summary,
)
from hl_observer.research.research_context import build_research_context

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools" / "codex_process_memory.py"


def _ledger_record(
    *,
    record_id="R-CV-TEST",
    stage="REJECTED",
    verdict="REJECTED",
    experiment_ids=None,
    days=None,
):
    return validate_record(
        {
            "schema_version": 1,
            "record_id": record_id,
            "created_at_utc": "2026-12-10T12:00:00Z",
            "hypothesis_id": "H-CV-TEST",
            "family": "copy_vault",
            "stage": stage,
            "mechanism": "causal leader exit markout",
            "data_surfaces": ["user-fills", "hl-bbo"],
            "temporal_operator": "after-receipt",
            "conditioning": ["normal-liquidity"],
            "prediction_target": "net executable markout",
            "execution_translation": "paper depth-aware replay",
            "change_class": "NEW_MECHANISM",
            "rationale": "predeclared causal hypothesis",
            "falsification_test": "paired net return is not positive",
            "experiment_ids": experiment_ids or [],
            "trial_count": 1,
            "verdict": verdict,
            "economic_progress": {"independent_utc_days": days or []},
        }
    )


def _learn_payload(source, *, outcome="FAILURE", **overrides):
    process_memory = {
        "mechanism_signature": "semantic-grid:event=leader-exit;data_surface=user-fills;target=net-markout;execution=paper-depth-aware",
        "context": ["normal-liquidity"],
        "change_motif": "leader exit signal fails after executable costs",
        "outcome": outcome,
        "evidence_count": len(set(source["economic_progress"]["independent_utc_days"])),
        "confidence": 0.7,
        "failure_reason": "paired net edge did not survive costs" if outcome != "SUCCESS" else None,
        "success_evidence": "held-out net edge survived costs" if outcome == "SUCCESS" else None,
        "retest_condition": "new independent SAFE days with causal L2 replay",
    }
    payload = {
        "source_record_id": source["record_id"],
        "source_experiment_ids": source["experiment_ids"],
        "source_independent_utc_days": source["economic_progress"]["independent_utc_days"],
        "process_memory": process_memory,
    }
    payload.update(overrides)
    return payload


def _write_ledger(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")


def test_followup_marks_only_evidence_eligible_copy_vault_rows_learnable():
    from hl_observer.research.process_memory import process_memory_followup

    rejected = _ledger_record(
        record_id="R-CV-REJECTED",
        experiment_ids=["exp-a"],
        days=["2026-12-01", "2026-12-02"],
    )
    provisional_freeze = _ledger_record(
        record_id="R-CV-TRAIN-FREEZE",
        stage="FREEZE",
        verdict="TRAIN_ELIGIBLE_TO_FREEZE",
        experiment_ids=["train-only"],
        days=["2026-12-03"],
    )
    blocked = _ledger_record(
        record_id="R-CV-BLOCKED",
        stage="BLOCKED",
        verdict="MORE_DATA",
    )

    report = process_memory_followup([rejected, provisional_freeze, blocked], [])

    assert report["eligible_unbound"] == 2
    assert report["ineligible_terminal"] == 1
    assert {row["source_record_id"] for row in report["examples"]} == {
        "R-CV-REJECTED",
        "R-CV-BLOCKED",
        "R-CV-TRAIN-FREEZE",
    }


def test_followup_accepts_the_ledgers_reject_and_no_go_more_data_verdicts():
    from hl_observer.research.process_memory import process_memory_followup

    rejected = _ledger_record(
        record_id="R-CV-REJECT-ALIAS",
        verdict="REJECT",
        experiment_ids=["exp-a"],
        days=["2026-12-01"],
    )
    blocked = _ledger_record(
        record_id="R-CV-NO-GO-MORE-DATA",
        stage="BLOCKED",
        verdict="NO_GO_MORE_DATA",
    )

    report = process_memory_followup([rejected, blocked], [])

    assert report["eligible_unbound"] == 2
    assert report["ineligible_terminal"] == 0


def test_blocked_record_preserves_attempts_without_economic_evidence():
    from hl_observer.research.process_memory import (
        bind_process_memory_to_source,
        process_memory_followup,
    )

    source = _ledger_record(
        stage="BLOCKED",
        verdict="NO_GO_MORE_DATA",
        experiment_ids=["daily-certification"],
    )

    report = process_memory_followup([source], [])

    assert report["eligible_unbound"] == 1
    payload = _learn_payload(source, outcome="BLOCKED")
    payload["source_attempt_ids"] = payload["source_experiment_ids"]
    payload["source_experiment_ids"] = []
    bound = bind_process_memory_to_source(source, payload)
    assert bound["source_attempt_ids"] == ["daily-certification"]
    assert bound["source_experiment_ids"] == []
    assert bound["evidence_count"] == 0
    assert process_memory_followup([source], [bound])["eligible_bound"] == 1
    effect = candidate_memory_effect(
        {"family": "copy_vault", "mechanism_signature": bound["mechanism_signature"],
         "context": bound["context"]},
        [bound],
    )
    assert effect["veto"] is False and effect["boost"] == 0
    altered = {**bound, "source_attempt_ids": ["other-attempt"]}
    assert process_memory_followup([source], [altered])["stale_bindings"] == 1
    payload["source_attempt_ids"] = ["invented"]
    with pytest.raises(ProcessMemoryValidationError, match="source_attempt_ids must exactly match"):
        bind_process_memory_to_source(source, payload)


def test_blocked_attempts_cannot_supply_days_or_economic_evidence():
    from hl_observer.research.process_memory import bind_process_memory_to_source

    source = _ledger_record(
        stage="BLOCKED", verdict="MORE_DATA", experiment_ids=["attempt-1"]
    )
    payload = _learn_payload(source, outcome="BLOCKED")
    payload["source_attempt_ids"] = ["attempt-1"]
    with pytest.raises(ProcessMemoryValidationError, match="zero experiment evidence"):
        bind_process_memory_to_source(source, payload)
    payload["source_experiment_ids"] = []
    payload["process_memory"]["evidence_count"] = 1
    with pytest.raises(ProcessMemoryValidationError, match="evidence_count"):
        bind_process_memory_to_source(source, payload)
    with_days = _ledger_record(
        stage="BLOCKED", verdict="MORE_DATA", experiment_ids=["attempt-1"], days=["2026-12-01"]
    )
    with pytest.raises(ProcessMemoryValidationError, match="not eligible"):
        bind_process_memory_to_source(with_days, payload)


def test_insufficient_sample_is_not_negative_learning():
    from hl_observer.research.process_memory import process_memory_followup

    source = _ledger_record(
        verdict="PROMISING_BUT_INSUFFICIENT_SAMPLE",
        experiment_ids=["exp-a"],
        days=["2026-12-01"],
    )

    report = process_memory_followup([source], [])

    assert report["eligible_unbound"] == 0
    assert report["ineligible_terminal"] == 1
    assert report["examples"][0]["reason"] == "FAILURE_VERDICT_IS_PROVISIONAL_OR_INSUFFICIENT"


def test_blocked_memory_never_becomes_a_negative_veto_or_failure_summary():
    blocked = {
        "record_id": "PM-BLOCKED-LEGACY",
        "family": "copy_vault",
        "mechanism_signature": "stale-scoring-promotion-proof",
        "context": ["normal-liquidity"],
        "change_motif": "data not yet measurable",
        "outcome": "BLOCKED",
        "evidence_count": 8,
        "confidence": 0.99,
        "failure_reason": "missing causal observations",
        "provenance": "historical",
        "retest_condition": "new independent SAFE observations",
    }
    candidate = {
        "family": "copy_vault",
        "mechanism_signature": "stale-scoring-promotion-proof",
        "context": ["normal-liquidity"],
    }

    effect = candidate_memory_effect(candidate, [blocked, dict(blocked, record_id="PM-BLOCKED-2")])
    summary = process_memory_summary([blocked], family="copy_vault")

    assert effect["veto"] is False
    assert effect["high_confidence_failures"] == 0
    assert summary["high_confidence_veto_motifs"] == []


def test_followup_examples_prioritize_learnable_rows_over_old_ineligible_rows():
    from hl_observer.research.process_memory import process_memory_followup

    old_rows = [
        _ledger_record(
            record_id=f"R-CV-OLD-{index}",
            verdict="PROMISING_BUT_INSUFFICIENT_SAMPLE",
            experiment_ids=[f"exp-{index}"],
            days=["2026-12-01"],
        )
        for index in range(6)
    ]
    eligible = _ledger_record(
        record_id="R-CV-ELIGIBLE-LAST",
        verdict="REJECT",
        experiment_ids=["exp-last"],
        days=["2026-12-02"],
    )

    report = process_memory_followup([*old_rows, eligible], [], example_limit=1)

    assert report["examples"][0]["source_record_id"] == "R-CV-ELIGIBLE-LAST"
    assert report["examples"][0]["status"] == "UNBOUND"


def test_binding_uses_exact_ledger_experiments_days_and_source_hash():
    from hl_observer.research.process_memory import (
        bind_process_memory_to_source,
        source_record_sha256,
    )

    source = _ledger_record(
        experiment_ids=["exp-a", "exp-b"],
        days=["2026-12-01", "2026-12-02"],
    )

    bound = bind_process_memory_to_source(source, _learn_payload(source))

    assert bound["source_record_id"] == source["record_id"]
    assert bound["source_experiment_ids"] == ["exp-a", "exp-b"]
    assert bound["source_independent_utc_days"] == ["2026-12-01", "2026-12-02"]
    assert bound["source_record_sha256"] == source_record_sha256(source)
    assert bound["evidence_count"] == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_experiment_ids", ["exp-a"]),
        ("source_independent_utc_days", ["2026-12-02"]),
    ],
)
def test_binding_rejects_invented_or_partial_source_evidence(field, value):
    from hl_observer.research.process_memory import bind_process_memory_to_source

    source = _ledger_record(
        experiment_ids=["exp-a", "exp-b"],
        days=["2026-12-01", "2026-12-02"],
    )
    payload = _learn_payload(source)
    payload[field] = value

    with pytest.raises(ProcessMemoryValidationError, match="must exactly match"):
        bind_process_memory_to_source(source, payload)


def test_binding_rejects_duplicate_days_and_conflicting_evidence_count():
    from hl_observer.research.process_memory import bind_process_memory_to_source

    source = _ledger_record(
        experiment_ids=["exp-a"],
        days=["2026-12-01", "2026-12-02"],
    )
    duplicate_days = _learn_payload(source)
    duplicate_days["source_independent_utc_days"] = ["2026-12-01", "2026-12-01"]
    with pytest.raises(ProcessMemoryValidationError, match="duplicate UTC dates"):
        bind_process_memory_to_source(source, duplicate_days)

    wrong_count = _learn_payload(source)
    wrong_count["process_memory"]["evidence_count"] = 1
    with pytest.raises(ProcessMemoryValidationError, match="evidence_count"):
        bind_process_memory_to_source(source, wrong_count)


def test_success_cannot_be_learned_from_train_only_freeze():
    from hl_observer.research.process_memory import bind_process_memory_to_source

    source = _ledger_record(
        stage="FREEZE",
        verdict="TRAIN_ELIGIBLE_TO_FREEZE",
        experiment_ids=["train-only"],
        days=["2026-12-01"],
    )

    with pytest.raises(ProcessMemoryValidationError, match="not eligible"):
        bind_process_memory_to_source(source, _learn_payload(source, outcome="SUCCESS"))


def test_followup_marks_changed_source_binding_as_stale():
    from hl_observer.research.process_memory import (
        bind_process_memory_to_source,
        process_memory_followup,
    )

    source = _ledger_record(experiment_ids=["exp-a"], days=["2026-12-01"])
    bound = bind_process_memory_to_source(source, _learn_payload(source))
    changed_source = dict(source, notes="changed after learning")

    report = process_memory_followup([changed_source], [bound])

    assert report["stale_bindings"] == 1
    assert report["eligible_bound"] == 0


def test_followup_marks_learning_stale_when_its_source_becomes_ineligible():
    from hl_observer.research.process_memory import (
        bind_process_memory_to_source,
        process_memory_followup,
    )

    source = _ledger_record(experiment_ids=["exp-a"], days=["2026-12-01"])
    bound = bind_process_memory_to_source(source, _learn_payload(source))
    changed_source = dict(source, stage="TOURNAMENT", verdict="PENDING")

    report = process_memory_followup([changed_source], [bound])

    assert report["stale_bindings"] == 1
    assert report["ineligible_terminal"] == 0
    assert report["orphaned_bindings"] == 0


def test_context_exposes_process_memory_followup_without_writing(tmp_path):
    source = _ledger_record(experiment_ids=["exp-a"], days=["2026-12-01"])
    ledger = tmp_path / "ledger.jsonl"
    memory = tmp_path / "runtime/PROCESS_MEMORY.jsonl"
    _write_ledger(ledger, [source])

    context = build_research_context(
        tmp_path,
        family="copy_vault",
        ledger_path=ledger,
        process_memory_path=memory,
    )

    assert context["process_memory_followup"]["eligible_unbound"] == 1
    assert context["next_actions"][0] == "review_and_bind_eligible_process_memory_lessons"
    assert not memory.exists()


def test_cli_status_is_read_only_and_reports_pending_evidence(tmp_path):
    source = _ledger_record(experiment_ids=["exp-a"], days=["2026-12-01"])
    ledger = tmp_path / "ledger.jsonl"
    memory = tmp_path / "PROCESS_MEMORY.jsonl"
    _write_ledger(ledger, [source])

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(CLI),
            "--ledger",
            str(ledger),
            "--memory",
            str(memory),
            "status",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["eligible_unbound"] == 1
    assert not memory.exists()


def test_cli_learn_persists_a_bound_advisory_record(tmp_path):
    source = _ledger_record(
        experiment_ids=["exp-a"],
        days=["2026-12-01", "2026-12-02"],
    )
    ledger = tmp_path / "ledger.jsonl"
    memory = tmp_path / "runtime/PROCESS_MEMORY.jsonl"
    payload_path = tmp_path / "lesson.json"
    _write_ledger(ledger, [source])
    payload_path.write_text(json.dumps(_learn_payload(source)), encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(CLI),
            "--ledger",
            str(ledger),
            "--memory",
            str(memory),
            "learn",
            str(payload_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["status"] == "LEARNED"
    records = load_process_records(memory)
    assert len(records) == 1
    assert records[0]["source_record_sha256"]
    assert records[0]["evidence_count"] == 2


def test_cli_refuses_train_freeze_success_and_keeps_memory_untouched(tmp_path):
    source = _ledger_record(
        stage="FREEZE",
        verdict="TRAIN_ELIGIBLE_TO_FREEZE",
        experiment_ids=["train-only"],
        days=["2026-12-01"],
    )
    ledger = tmp_path / "ledger.jsonl"
    memory = tmp_path / "PROCESS_MEMORY.jsonl"
    payload_path = tmp_path / "lesson.json"
    _write_ledger(ledger, [source])
    payload_path.write_text(json.dumps(_learn_payload(source, outcome="SUCCESS")), encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(CLI),
            "--ledger",
            str(ledger),
            "--memory",
            str(memory),
            "learn",
            str(payload_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "not eligible" in result.stderr
    assert not memory.exists()


def test_concurrent_learning_cannot_bind_two_lessons_to_one_source(tmp_path):
    from hl_observer.research.process_memory import bind_process_memory_to_source

    source = _ledger_record(
        experiment_ids=["exp-a"],
        days=["2026-12-01", "2026-12-02"],
    )
    memory = tmp_path / "runtime/PROCESS_MEMORY.jsonl"
    payloads = []
    ready_files = []
    for suffix in ("A", "B"):
        payload = bind_process_memory_to_source(source, _learn_payload(source))
        payload["record_id"] = f"PM-CONCURRENT-{suffix}"
        payload_path = tmp_path / f"lesson-{suffix}.json"
        payload_path.write_text(json.dumps(payload), encoding="utf-8")
        payloads.append(payload_path)
        ready_files.append(tmp_path / f"ready-{suffix}")
    gate = tmp_path / "start"
    script = """
import json
import sys
import time
from pathlib import Path
root, target, payload_path, ready, gate = map(Path, sys.argv[1:])
sys.path.insert(0, str(root / "src"))
from hl_observer.research.process_memory import append_process_record
payload = json.loads(payload_path.read_text(encoding="utf-8"))
ready.write_text("ready", encoding="utf-8")
while not gate.exists():
    time.sleep(0.005)
append_process_record(target, payload)
"""
    children = [
        subprocess.Popen(
            [sys.executable, "-I", "-c", script, str(ROOT), str(memory), str(payload), str(ready), str(gate)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for payload, ready in zip(payloads, ready_files, strict=True)
    ]
    deadline = time.monotonic() + 20
    while not all(path.exists() for path in ready_files) and time.monotonic() < deadline:
        time.sleep(0.01)
    if not all(path.exists() for path in ready_files):
        for child in children:
            child.kill()
        outputs = [child.communicate() for child in children]
        pytest.fail(f"writers failed to reach the barrier: {outputs}")
    gate.write_text("go", encoding="utf-8")
    outputs = [child.communicate(timeout=20) for child in children]
    return_codes = [child.returncode for child in children]

    assert sorted(return_codes) == [0, 1], outputs
    error_output = "\n".join(stderr for _stdout, stderr in outputs)
    assert (
        "source record already has a runtime memory binding" in error_output
        or "process-memory writer lock is already held" in error_output
    )
    assert len(load_process_records(memory)) == 1
