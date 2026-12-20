"""Repeated scientific identities must not count as independent lessons."""

import pytest

from hl_observer.research.process_memory import (
    ProcessMemoryValidationError,
    candidate_memory_effect,
    combine_process_records,
    load_process_records,
)


def _lesson(record_id, source_id):
    return {
        "record_id": record_id,
        "created_at_utc": "2026-12-16T00:00:00Z",
        "family": "copy_vault",
        "mechanism_signature": "copy-test",
        "context": ["liquid"],
        "change_motif": "capture",
        "outcome": "FAILURE",
        "evidence_count": 5,
        "confidence": 0.95,
        "failure_reason": "coverage-gap",
        "provenance": "runtime",
        "source_record_id": source_id,
        "source_experiment_ids": ["experiment-" + source_id],
        "source_independent_utc_days": [f"2026-12-{day:02d}" for day in range(1, 6)],
        "source_record_sha256": "a" * 64,
    }


def test_duplicate_record_cannot_trigger_a_veto():
    lesson = _lesson("PM-A", "H-A")
    candidate = {"family": "copy_vault", "mechanism_signature": "copy-test", "context": ["liquid"]}
    with pytest.raises(ProcessMemoryValidationError, match="duplicate record_id"):
        candidate_memory_effect(candidate, [lesson, lesson])


def test_same_source_cannot_be_counted_as_two_lessons(tmp_path):
    import json

    first, second = _lesson("PM-A", "H-A"), _lesson("PM-B", "H-A")
    with pytest.raises(ProcessMemoryValidationError, match="duplicate source_record_id"):
        combine_process_records([first], [second])
    path = tmp_path / "memory.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in (first, second)), encoding="utf-8")
    with pytest.raises(ProcessMemoryValidationError, match="duplicate source_record_id"):
        load_process_records(path)


def test_distinct_source_lessons_still_trigger_veto():
    candidate = {"family": "copy_vault", "mechanism_signature": "copy-test", "context": ["liquid"]}
    records = [_lesson("PM-A", "H-A"), _lesson("PM-B", "H-B")]
    assert candidate_memory_effect(candidate, records)["veto"] is True


def test_shared_experiment_cannot_count_as_independent_failure():
    candidate = {"family": "copy_vault", "mechanism_signature": "copy-test", "context": ["liquid"]}
    first, second = _lesson("PM-A", "H-A"), _lesson("PM-B", "H-B")
    second["source_experiment_ids"] = first["source_experiment_ids"]
    effect = candidate_memory_effect(candidate, [first, second])
    assert effect["high_confidence_failures"] == 2
    assert effect["failure_evidence_groups"] == 1
    assert effect["veto"] is False


def test_transitive_experiment_overlap_and_positive_boost():
    candidate = {"family": "copy_vault", "mechanism_signature": "copy-test", "context": ["liquid"]}
    first, second, third = [_lesson(f"PM-{i}", f"H-{i}") for i in range(3)]
    first["source_experiment_ids"] = ["E1"]
    second["source_experiment_ids"] = ["E1", "E2"]
    third["source_experiment_ids"] = ["E2"]
    for row in (first, second, third):
        row.update(outcome="SUCCESS", success_evidence="test", failure_reason=None)
    single = candidate_memory_effect(candidate, [first])["boost"]
    effect = candidate_memory_effect(candidate, [first, second, third])
    assert effect["success_evidence_groups"] == 1
    assert effect["boost"] == single


def test_contradictory_shared_experiment_cannot_boost():
    candidate = {"family": "copy_vault", "mechanism_signature": "copy-test", "context": ["liquid"]}
    failure, success = _lesson("PM-A", "H-A"), _lesson("PM-B", "H-B")
    success.update(source_experiment_ids=failure["source_experiment_ids"],
                   outcome="SUCCESS", success_evidence="test", failure_reason=None)
    effect = candidate_memory_effect(candidate, [failure, success])
    assert effect["boost"] == 0
    assert effect["conflicting_evidence_groups"] == 1


def test_retest_does_not_override_unrelated_failure_groups():
    candidate = {"family": "copy_vault", "mechanism_signature": "copy-test", "context": ["liquid"],
                 "retest_evidence": ["new capture"]}
    records = [_lesson(f"PM-{i}", f"H-{i}") for i in range(3)]
    for row, condition in zip(records, ("new capture", "new funding", "new latency"), strict=True):
        row["retest_condition"] = condition
    effect = candidate_memory_effect(candidate, records)
    assert effect["retest_override"] is True
    assert effect["unresolved_failure_evidence_groups"] == 2
    assert effect["veto"] is True


def test_positive_summary_cannot_merge_distinct_failure_groups():
    candidate = {"family": "copy_vault", "mechanism_signature": "copy-test", "context": ["liquid"]}
    first, second, summary = [_lesson(f"PM-{i}", f"H-{i}") for i in range(3)]
    summary.update(source_experiment_ids=first["source_experiment_ids"] + second["source_experiment_ids"],
                   outcome="SUCCESS", success_evidence="test", failure_reason=None)
    effect = candidate_memory_effect(candidate, [first, second, summary])
    assert effect["failure_evidence_groups"] == 2
    assert effect["veto"] is True
    assert effect["boost"] == 0
