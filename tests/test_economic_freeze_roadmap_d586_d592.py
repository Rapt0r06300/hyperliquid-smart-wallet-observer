from __future__ import annotations

from pathlib import Path

import pytest

from hl_observer.simulation.economic_campaign_provenance import (
    audit_frozen_dataset_provenance,
    canonical_parameters_sha256,
    dataset_provenance,
    find_oldest_parameter_freeze,
    freeze_parameters,
)
from hl_observer.simulation.economic_freeze_registry import (
    build_immutable_freeze_revision,
    canonical_json_sha256,
    economic_freeze_safety_receipt,
    parameter_hash,
)


def _revision(base: dict, *, costs: dict | None = None, timestamp: int = 1_100) -> dict:
    return build_immutable_freeze_revision(
        base,
        data_sha256="b" * 64,
        config_sha256="c" * 64,
        seed=7,
        costs={"fees_bps": 1.0} if costs is None else costs,
        frozen_at_ms=timestamp,
    )


def test_d587_parameter_hash_is_shared_and_unicode_stable() -> None:
    parameters = {"mode": "calibré", "nested": {"β": [1, True]}}
    assert parameter_hash(parameters) == canonical_parameters_sha256(parameters)
    assert parameter_hash({"sample_n": True}) != parameter_hash({"sample_n": 1})


def test_d590_revision_chain_requires_exact_parent_hash_and_monotone_epoch(tmp_path: Path) -> None:
    base = freeze_parameters(
        tmp_path,
        "copy_vault",
        {"horizon_ms": 1000},
        {},
        campaign_id="chain-base",
        frozen_at_ms=1000,
    )
    revision_2 = _revision(base, timestamp=1100)
    revision_3 = build_immutable_freeze_revision(
        revision_2,
        previous_chain=[base],
        data_sha256="d" * 64,
        config_sha256="e" * 64,
        seed=8,
        costs={"fees_bps": 1.0},
        frozen_at_ms=1200,
    )
    assert revision_3["revision"] == 3
    assert economic_freeze_safety_receipt(
        revision_3, previous_freeze=revision_2, previous_chain=[base]
    )["status"] == "PROVEN"
    forged = dict(revision_3)
    forged["supersedes_freeze_hash"] = "f" * 64
    forged["freeze_hash"] = canonical_json_sha256(
        {key: value for key, value in forged.items() if key != "freeze_hash"}
    )
    assert economic_freeze_safety_receipt(
        forged, previous_freeze=revision_2, previous_chain=[base]
    )["status"] == "REJECTED"


def test_d588_empty_or_absent_required_inputs_never_prove_reproduction(tmp_path: Path) -> None:
    empty = audit_frozen_dataset_provenance(
        tmp_path, {"dataset_provenance": {"files": []}}
    )
    assert empty["reproduction_allowed"] is False

    provenance = dataset_provenance(tmp_path, ["missing-required.jsonl"])
    result = audit_frozen_dataset_provenance(
        tmp_path, {"dataset_provenance": provenance}
    )
    assert result["reproduction_allowed"] is False
    assert result["files"][0]["status"] == "REQUIRED_INPUT_ABSENT_AT_FREEZE"


def test_d588_optional_absence_requires_another_full_verified_input(tmp_path: Path) -> None:
    required = tmp_path / "required.jsonl"
    required.write_text('{"row":1}\n', encoding="utf-8")
    provenance = dataset_provenance(
        tmp_path,
        ["required.jsonl", "optional-cache.jsonl"],
        optional_paths=["optional-cache.jsonl"],
    )
    result = audit_frozen_dataset_provenance(
        tmp_path, {"dataset_provenance": provenance}
    )
    assert result["status"] == "EXACT_INPUT_MATCH"
    assert result["reproduction_allowed"] is True
    assert result["verified_full_input_count"] == 1
    assert result["files"][1]["status"] == "OPTIONAL_INPUT_ABSENT"

    only_optional = dataset_provenance(
        tmp_path, ["optional-cache.jsonl"], optional_paths=["optional-cache.jsonl"]
    )
    no_bytes = audit_frozen_dataset_provenance(
        tmp_path, {"dataset_provenance": only_optional}
    )
    assert no_bytes["status"] == "UNMEASURABLE_NO_VERIFIED_INPUTS"
    assert no_bytes["reproduction_allowed"] is False


def test_d588_required_input_declared_missing_at_freeze_is_not_optional(tmp_path: Path) -> None:
    provenance = dataset_provenance(tmp_path, ["needed.bin"])
    result = audit_frozen_dataset_provenance(
        tmp_path, {"dataset_provenance": provenance}
    )
    assert result["reproduction_allowed"] is False


def test_d589_protocol_match_requires_presence_and_exact_json_type(tmp_path: Path) -> None:
    freeze_parameters(
        tmp_path,
        "copy_vault",
        {"sample_n": True},
        {},
        campaign_id="bool-sample",
        frozen_at_ms=1000,
    )
    freeze_parameters(
        tmp_path,
        "copy_vault",
        {"sample_n": 1},
        {},
        campaign_id="integer-sample",
        frozen_at_ms=1100,
    )
    freeze_parameters(
        tmp_path,
        "copy_vault",
        {"sample_n": 1, "optional": None},
        {},
        campaign_id="explicit-null",
        frozen_at_ms=1200,
    )

    assert find_oldest_parameter_freeze(
        tmp_path, "copy_vault", required_parameters={"sample_n": 1}
    )["campaign_id"] == "integer-sample"
    assert find_oldest_parameter_freeze(
        tmp_path,
        "copy_vault",
        required_parameters={"sample_n": 1, "optional": None},
    )["campaign_id"] == "explicit-null"


@pytest.mark.parametrize("costs", [{"fees_bps": True}, {"fees_bps": -0.1}, {"fees_bps": float("inf")}, {}])
def test_d591_unmeasured_invalid_or_negative_scalar_costs_are_rejected(
    tmp_path: Path, costs: dict
) -> None:
    base = freeze_parameters(
        tmp_path,
        "copy_vault",
        {"seed": 1},
        {},
        campaign_id="cost-parent",
        frozen_at_ms=1000,
    )
    with pytest.raises(ValueError):
        _revision(base, costs=costs)


def test_d591_documented_rebate_is_distinct_from_unknown_negative_cost(tmp_path: Path) -> None:
    base = freeze_parameters(
        tmp_path,
        "copy_vault",
        {"seed": 1},
        {},
        campaign_id="rebate-parent",
        frozen_at_ms=1000,
    )
    revision = _revision(
        base,
        costs={
            "taker_fee": {"value": 4.5, "unit": "bps", "kind": "fee"},
            "maker_rebate": {
                "value": -0.2,
                "unit": "bps",
                "kind": "rebate",
                "evidence_id": "receipt-123",
            },
        },
    )
    assert revision["costs"]["maker_rebate"]["evidence_id"] == "receipt-123"
    assert economic_freeze_safety_receipt(
        revision, previous_freeze=base
    )["status"] == "PROVEN"
