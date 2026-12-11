from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from hl_observer.simulation import economic_campaign_provenance as freeze_provenance
from hl_observer.simulation.economic_campaign_provenance import (
    find_oldest_parameter_freeze,
    freeze_or_reuse_parameters,
    freeze_parameters,
)
from hl_observer.simulation.economic_freeze_registry import (
    REVISION_SCHEMA,
    build_immutable_freeze_revision,
    economic_freeze_safety_receipt,
    first_compatible_freeze,
    first_freeze,
    list_freezes,
    parameter_hash,
    partition_pre_post_freeze,
    reuse_or_create_freeze,
    split_pre_post_freeze,
)


def _freeze_payload_sha256(payload: dict) -> str:
    material = dict(payload)
    material.pop("freeze_payload_sha256", None)
    canonical = json.dumps(
        material,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_immutable_freeze_revision_binds_inputs_without_mutating_previous(tmp_path: Path):
    parameters = {"horizon_ms": 1000}
    previous = freeze_parameters(
        tmp_path,
        "copy_vault",
        parameters,
        {"dataset_fingerprint": "a" * 64},
        campaign_id="revision-parent",
        frozen_at_ms=1000,
    )
    before = json.loads(json.dumps(previous))
    revision = build_immutable_freeze_revision(
        previous,
        data_sha256="b" * 64,
        config_sha256="c" * 64,
        seed=7,
        costs={"fees_bps": 1.0, "slippage_bps": 2.0},
        frozen_at_ms=1234,
    )
    assert previous == before
    assert revision["schema_version"] == REVISION_SCHEMA
    assert revision["revision"] == 2
    assert revision["supersedes_freeze_hash"] == previous["freeze_payload_sha256"]
    assert len(revision["freeze_hash"]) == 64
    assert revision["paper_only"] is True and revision["real_execution"] is False
    assert economic_freeze_safety_receipt(previous)["status"] == "PROVEN"
    assert economic_freeze_safety_receipt(
        revision, previous_freeze=previous
    )["status"] == "PROVEN"
    changed = build_immutable_freeze_revision(
        previous,
        data_sha256="d" * 64,
        config_sha256="c" * 64,
        seed=7,
        costs={"fees_bps": 1.0, "slippage_bps": 2.0},
        frozen_at_ms=1234,
    )
    assert changed["freeze_hash"] != revision["freeze_hash"]


def test_revision_requires_a_strictly_later_timestamp_and_increments_exactly(tmp_path: Path):
    previous = freeze_parameters(
        tmp_path,
        "copy_vault",
        {"horizon_ms": 1000},
        {},
        campaign_id="timestamp-parent",
        frozen_at_ms=1000,
    )
    for timestamp in (999, 1000, True, 1000.5):
        with pytest.raises(ValueError):
            build_immutable_freeze_revision(
                previous,
                data_sha256="b" * 64,
                config_sha256="c" * 64,
                seed=1,
                costs={"fees_bps": 1.0},
                frozen_at_ms=timestamp,  # type: ignore[arg-type]
            )


def _write(root: Path, family: str, name: str, ts: int, params: dict) -> None:
    target = root / "runtime" / "reports" / "economic_campaigns" / "freezes" / family / name
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "hypersmart.economic_parameter_freeze.v1",
        "campaign_id": name.removesuffix(".json"),
        "family": family,
        "frozen_at_ms": ts,
        "selected_before_final_evaluation": True,
        "parameters": params,
        "parameters_sha256": parameter_hash(params),
        "dataset_provenance": {},
        "paper_only": True,
        "real_execution": False,
        "path": target.relative_to(root).as_posix(),
    }
    payload["freeze_payload_sha256"] = _freeze_payload_sha256(payload)
    target.write_text(json.dumps(payload), encoding="utf-8")


def test_registry_reuses_earliest_compatible_freeze(tmp_path: Path):
    params = {"horizon_ms": 1000, "seuil": 8.0}
    _write(tmp_path, "lead_lag", "later.json", 2_000, params)
    _write(tmp_path, "lead_lag", "first.json", 1_000, params)
    _write(tmp_path, "lead_lag", "other.json", 500, {"horizon_ms": 500, "seuil": 8.0})

    rows = list_freezes(tmp_path, "lead_lag")
    assert [row["frozen_at_ms"] for row in rows] == [500, 1000, 2000]
    assert first_freeze(tmp_path, "lead_lag")["frozen_at_ms"] == 500
    assert first_compatible_freeze(tmp_path, "lead_lag", params)["frozen_at_ms"] == 1000


def test_reuse_or_create_keeps_original_boundary_when_dataset_grows(tmp_path: Path):
    params = {"horizon_ms": 1000, "seuil": 8.0}
    first = reuse_or_create_freeze(
        tmp_path,
        "lead_lag",
        params,
        {"dataset_fingerprint": "a" * 64, "files": [{"path": "first"}]},
    )
    second = reuse_or_create_freeze(
        tmp_path,
        "lead_lag",
        params,
        {"dataset_fingerprint": "b" * 64, "files": [{"path": "grown"}]},
    )

    assert second["campaign_id"] == first["campaign_id"]
    assert second["frozen_at_ms"] == first["frozen_at_ms"]
    assert second["dataset_provenance"] == first["dataset_provenance"]
    assert first["freeze_payload_sha256"] == _freeze_payload_sha256(first)
    assert len(list_freezes(tmp_path, "lead_lag")) == 1


def test_reuse_or_create_makes_new_boundary_when_parameters_change(tmp_path: Path):
    first = reuse_or_create_freeze(
        tmp_path,
        "lead_lag",
        {"horizon_ms": 1000},
        {"dataset_fingerprint": "a" * 64, "files": []},
    )
    second = reuse_or_create_freeze(
        tmp_path,
        "lead_lag",
        {"horizon_ms": 1500},
        {"dataset_fingerprint": "b" * 64, "files": []},
    )

    assert second["parameters_sha256"] != first["parameters_sha256"]
    assert len(list_freezes(tmp_path, "lead_lag")) == 2


def test_freeze_writer_rejects_zero_boundary_timestamp(tmp_path: Path):
    with pytest.raises(ValueError, match="frozen_at_ms"):
        freeze_parameters(
            tmp_path,
            "copy_vault",
            {"horizon_ms": 1000},
            {},
            frozen_at_ms=0,
        )


def test_interrupted_freeze_write_does_not_leave_partial_target(tmp_path: Path, monkeypatch):
    target = (
        tmp_path
        / "runtime/reports/economic_campaigns/freezes/copy_vault/interrupted.json"
    )

    def fail_after_partial_write(payload, handle, **kwargs):
        handle.write("{")
        raise OSError("simulated interruption during serialization")

    monkeypatch.setattr(freeze_provenance.json, "dump", fail_after_partial_write)
    with pytest.raises(OSError, match="simulated interruption"):
        freeze_parameters(
            tmp_path,
            "copy_vault",
            {"horizon_ms": 1000},
            {},
            campaign_id="interrupted",
            frozen_at_ms=1000,
        )

    assert not target.exists()
    assert not list(target.parent.glob(".interrupted.json.*.tmp"))


def test_corrupt_freeze_is_never_reused(tmp_path: Path):
    params = {"horizon_ms": 1000}
    _write(tmp_path, "lead_lag", "bad.json", 1000, params)
    path = next((tmp_path / "runtime/reports/economic_campaigns/freezes/lead_lag").glob("*.json"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["parameters"]["horizon_ms"] = 999
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert list_freezes(tmp_path, "lead_lag") == []


def test_legacy_freeze_without_payload_integrity_is_not_a_forward_boundary(tmp_path: Path):
    params = {"horizon_ms": 1000}
    _write(tmp_path, "copy_vault", "legacy.json", 1000, params)
    path = next((tmp_path / "runtime/reports/economic_campaigns/freezes/copy_vault").glob("*.json"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.pop("freeze_payload_sha256")
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert list_freezes(tmp_path, "copy_vault") == []
    assert first_freeze(tmp_path, "copy_vault") is None


@pytest.mark.parametrize(
    "field,value",
    [("frozen_at_ms", 2000), ("dataset_provenance", {"files": ["changed"]})],
)
def test_metadata_change_invalidates_freeze_and_forward_boundary(tmp_path: Path, field, value):
    params = {"horizon_ms": 1000}
    _write(tmp_path, "copy_vault", "changed.json", 1000, params)
    path = next((tmp_path / "runtime/reports/economic_campaigns/freezes/copy_vault").glob("*.json"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload[field] = value
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert list_freezes(tmp_path, "copy_vault") == []


def test_non_finite_metadata_is_rejected_without_crashing_registry(tmp_path: Path):
    params = {"horizon_ms": 1000}
    _write(tmp_path, "copy_vault", "non-finite.json", 1000, params)
    path = next((tmp_path / "runtime/reports/economic_campaigns/freezes/copy_vault").glob("*.json"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["dataset_provenance"] = {"clock_offset_ms": float("nan")}
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert list_freezes(tmp_path, "copy_vault") == []


def test_forward_freeze_readers_ignore_corrupt_record_and_create_new_boundary(tmp_path: Path):
    params = {"horizon_ms": 1000}
    freeze = freeze_parameters(
        tmp_path,
        "copy_vault",
        params,
        {"dataset_fingerprint": "a" * 64},
        campaign_id="original",
        frozen_at_ms=1000,
    )
    path = tmp_path / freeze["path"]
    corrupt = json.loads(path.read_text(encoding="utf-8"))
    corrupt["frozen_at_ms"] = 2_000
    path.write_text(json.dumps(corrupt), encoding="utf-8")

    assert find_oldest_parameter_freeze(
        tmp_path, "copy_vault", required_parameters=params
    ) is None
    replacement = freeze_or_reuse_parameters(
        tmp_path,
        "copy_vault",
        params,
        {"dataset_fingerprint": "b" * 64},
    )
    assert replacement["campaign_id"] != "original"
    assert replacement["freeze_payload_sha256"] == _freeze_payload_sha256(replacement)


def test_forward_freeze_reader_ignores_non_mapping_json_without_crashing(tmp_path: Path):
    directory = tmp_path / "runtime/reports/economic_campaigns/freezes/copy_vault"
    directory.mkdir(parents=True)
    (directory / "malformed.json").write_text("[]", encoding="utf-8")

    assert find_oldest_parameter_freeze(
        tmp_path, "copy_vault", required_parameters={"horizon_ms": 1000}
    ) is None


def test_controller_freeze_receipt_accepts_only_versioned_intact_shapes(tmp_path: Path):
    base = freeze_parameters(
        tmp_path,
        "copy_vault",
        {"horizon_ms": 1000},
        {},
        campaign_id="receipt-parent",
        frozen_at_ms=1000,
    )
    assert economic_freeze_safety_receipt(base)["status"] == "PROVEN"
    revision = build_immutable_freeze_revision(
        base,
        data_sha256="b" * 64,
        config_sha256="c" * 64,
        seed=3,
        costs={"fees_bps": 1.0},
        frozen_at_ms=1100,
    )
    assert economic_freeze_safety_receipt(revision)["status"] == "REJECTED"
    assert economic_freeze_safety_receipt(
        revision, previous_freeze=base
    )["status"] == "PROVEN"
    for field in ("freeze_hash", "data_sha256", "config_sha256", "parameters_sha256"):
        invalid = dict(revision)
        invalid[field] = "g" * 64
        assert economic_freeze_safety_receipt(
            invalid, previous_freeze=base
        )["status"] == "REJECTED"


def test_physical_forward_requires_strictly_post_freeze_timestamp():
    freeze = {"frozen_at_ms": 1_000}
    pre, post = split_pre_post_freeze(
        [{"ts_ms": 999}, {"ts_ms": 1000}, {"ts_ms": 1001}, {"ts_ms": 2000}],
        freeze,
    )
    assert [row["ts_ms"] for row in pre] == [999, 1000]
    assert [row["ts_ms"] for row in post] == [1001, 2000]


def test_partition_reports_all_rows_and_retains_invalid_timestamp_rows():
    partition = partition_pre_post_freeze(
        [
            {"ts_ms": 999},
            {"ts_ms": 1000},
            {"ts_ms": 1001},
            {"ts_ms": None},
            {"ts_ms": 1000.9},
            {},
        ],
        {"frozen_at_ms": 1000},
    )
    assert partition["status"] == "UNMEASURABLE_INVALID_ROWS"
    assert partition["input_count"] == 6
    assert partition["partitioned_count"] == 3
    assert len(partition["unknown"]) == 3
    assert partition["input_count"] == partition["partitioned_count"] + len(partition["unknown"])
    with pytest.raises(ValueError, match="1 invalid row"):
        split_pre_post_freeze(
            [{"ts_ms": 1001}, {"ts_ms": None}], {"frozen_at_ms": 1000}
        )
