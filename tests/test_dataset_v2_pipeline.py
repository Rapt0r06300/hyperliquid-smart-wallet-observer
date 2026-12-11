from __future__ import annotations

import hashlib

from hl_observer.collection.partitioned_tick_dataset import PartitionedTickDatasetWriter
from hl_observer.collection.tick_dataset import TickEnvelope
from hl_observer.datasets.v2_pipeline import (
    assess_manifest,
    attach_reconciliation,
    build_bundle,
    finalize_manifest,
    infer_reconciliation_status,
    summarize_admission_rejections,
    verify_remote_asset,
)
from hl_observer.datasets.v2_export import build_manifest_from_tick_shard


def _event(ts: int, *, connection: str = "ws-1", gap_count: int = 0, snapshot: bool = False) -> TickEnvelope:
    # 10/12/2026 : l'écrivain (partitioned_tick_dataset) ne croit un carnet Bybit/OKX/Gate/Bitget en mises à jour
    # qu'à partir d'une IMAGE COMPLÈTE valide au début de chaque connexion — comme les vrais collecteurs l'envoient
    # (native_market_tape : SNAPSHOT + depth_curve_replay_ready). `snapshot=True` fabrique cette image.
    return TickEnvelope(
        source_id="bybit_public_ws",
        channel="l2Book",
        instrument="BTCUSDT",
        event_kind="SNAPSHOT" if snapshot else "UPDATE",
        raw_payload={"topic": "orderbook.200.BTCUSDT", "ts": ts, **({"type": "snapshot"} if snapshot else {})},
        exchange_ts_ms=ts,
        received_ts_ms=ts + 5,
        local_monotonic_ns=ts * 1_000,
        connection_id=connection,
        sequence=ts,
        gap_count=gap_count,
        provenance={
            "access": "read_only",
            "transport": "websocket",
            "authenticated": False,
        },
        parsed_summary={
            "transport_rtt_ms": 12.0,
            "clock_offset_ms": 2.0,
            **({"depth_curve_replay_ready": True, "bid_levels": 1, "ask_levels": 1} if snapshot else {}),
        },
    )


def test_https_historical_copy_vault_snapshot_requires_causal_availability_semantics():
    base = {
        "family": "copy_vault_snapshot",
        "provenance": {"transports": ["https"]},
    }
    assert infer_reconciliation_status(base) == "UNVERIFIED"
    verified = {
        **base,
        "provenance": {
            "transports": ["https"],
            "timestamp_semantics": ["causal_event_availability"],
        },
    }
    assert infer_reconciliation_status(verified) == "SNAPSHOT_VERIFIED"


def test_copy_vault_broad_state_is_receive_time_only_and_safe_when_bound(tmp_path):
    address = "0x" + "1" * 40
    writer = PartitionedTickDatasetWriter(tmp_path)
    writer.append(TickEnvelope(
        source_id="hyperliquid_public_info",
        channel="copy_vault_broad_state",
        instrument="*",
        event_kind="SNAPSHOT",
        raw_payload={
            "vault": address,
            "phase": "START",
            "clearinghouseState": {
                "marginSummary": {"accountValue": "1000"},
                "assetPositions": [],
                "time": 999,
            },
        },
        exchange_ts_ms=None,
        received_ts_ms=1_000,
        local_monotonic_ns=2_000,
        provenance={
            "url": "https://api.hyperliquid.xyz/info",
            "network": "mainnet",
            "access": "read_only",
            "transport": "https",
            "authenticated": False,
            "request_type": "clearinghouseState",
            "broad_sweep": True,
            "timestamp_semantics": "receive_observation_time_only",
            "request_send_wall_ms": 900,
            "request_receive_wall_ms": 1_000,
        },
        parsed_summary={"vault": address, "phase": "START", "nav_usd": 1_000.0},
    ))
    [shard] = writer.rotate_all()

    manifest = build_manifest_from_tick_shard(shard, collector_version="test")
    assert manifest["family"] == "copy_vault_broad_state"
    assert manifest["integrity"]["missing_timestamp_count"] == 0
    assert manifest["replay_compatible"] is True
    assert infer_reconciliation_status(manifest) == "SNAPSHOT_VERIFIED"
    manifest["asset_verified"] = True
    manifest["reconciliation"] = {"status": "SNAPSHOT_VERIFIED"}
    finalized = finalize_manifest(manifest)
    assert finalized["quality_status"] == "SAFE"
    assert finalized["proof_of_pnl_allowed"] is False


def test_copy_vault_broad_state_without_request_bounds_cannot_be_replayable_or_safe(tmp_path):
    address = "0x" + "1" * 40
    writer = PartitionedTickDatasetWriter(tmp_path)
    writer.append(TickEnvelope(
        source_id="hyperliquid_public_info",
        channel="copy_vault_broad_state",
        instrument="*",
        event_kind="SNAPSHOT",
        raw_payload={
            "vault": address,
            "phase": "START",
            "clearinghouseState": {
                "marginSummary": {"accountValue": "1000"},
                "assetPositions": [],
            },
        },
        exchange_ts_ms=None,
        received_ts_ms=1_000,
        local_monotonic_ns=2_000,
        provenance={
            "url": "https://api.hyperliquid.xyz/info",
            "network": "mainnet",
            "access": "read_only",
            "transport": "https",
            "authenticated": False,
            "request_type": "clearinghouseState",
            "broad_sweep": True,
            "timestamp_semantics": "receive_observation_time_only",
            "request_receive_wall_ms": 1_000,
        },
        parsed_summary={"vault": address, "phase": "START", "nav_usd": 1_000.0},
    ))
    [shard] = writer.rotate_all()

    manifest = build_manifest_from_tick_shard(shard, collector_version="test")

    assert manifest["integrity"]["invalid_record_count"] == 1
    assert manifest["replay_compatible"] is False
    manifest["asset_verified"] = True
    manifest["reconciliation"] = {"status": "SNAPSHOT_VERIFIED"}
    assert finalize_manifest(manifest)["quality_status"] != "SAFE"


def _copy_vault_ws_manifest(*, heartbeat=None):
    synchronization = {
        "connection_ids": ["copy-ws-1"],
        "connection_count": 1,
    }
    if heartbeat is not None:
        synchronization["heartbeat"] = heartbeat
    return {
        "event_count": 2,
        "bytes": 20,
        "start_ts_ms": 1_000,
        "end_ts_ms": 2_000,
        "sha256": "a" * 64,
        "collector_version": "a" * 40,
        "family": "copy_vault_bbo",
        "asset_verified": True,
        "integrity": {
            "gap_count": 0,
            "duplicate_count": 0,
            "regression_count": 0,
            "missing_timestamp_count": 0,
            "missing_monotonic_count": 0,
            "desync_count": 0,
            "invalid_record_count": 0,
        },
        "provenance": {
            "public_data_only": True,
            "authenticated": False,
            "real_execution": False,
            "transports": ["websocket"],
        },
        "synchronization": synchronization,
        "required_channels": [],
        "observed_channels": ["copy_vault_bbo"],
        "cost_model": {"applicable": False, "ready": False},
        "replay_compatible": True,
    }


def test_copy_vault_websocket_shard_without_heartbeat_is_not_replay_admissible():
    manifest = finalize_manifest(_copy_vault_ws_manifest())
    assert manifest["reconciliation"]["status"] == "UNVERIFIED"
    assert manifest["quality_status"] == "PARTIAL"
    assert manifest["validation_allowed"] is False
    assert "HEARTBEAT_EVIDENCE_MISSING" in manifest["quality_reasons"]


def test_copy_vault_websocket_shard_requires_heartbeat_reply_on_same_connection():
    heartbeat = {
        "connection_id": "another-connection",
        "sent_count": 1,
        "received_count": 1,
        "unmatched_pong_count": 0,
        "status": "HEALTHY",
        "first_received_at_ms": 1_500,
    }
    manifest = finalize_manifest(_copy_vault_ws_manifest(heartbeat=heartbeat))
    assert manifest["quality_status"] == "PARTIAL"
    assert manifest["validation_allowed"] is False
    assert "HEARTBEAT_EVIDENCE_INVALID" in manifest["quality_reasons"]

    heartbeat["connection_id"] = "copy-ws-1"
    heartbeat["received_count"] = 0
    manifest = finalize_manifest(_copy_vault_ws_manifest(heartbeat=heartbeat))
    assert manifest["quality_status"] == "PARTIAL"
    assert "HEARTBEAT_REPLY_MISSING" in manifest["quality_reasons"]

    heartbeat["received_count"] = 1
    heartbeat["unmatched_pong_count"] = 1
    manifest = finalize_manifest(_copy_vault_ws_manifest(heartbeat=heartbeat))
    assert manifest["quality_status"] == "PARTIAL"
    assert "HEARTBEAT_REPLY_MISSING" in manifest["quality_reasons"]

    heartbeat["unmatched_pong_count"] = 0
    heartbeat["status"] = "PING_SEND_FAILED"
    manifest = finalize_manifest(_copy_vault_ws_manifest(heartbeat=heartbeat))
    assert manifest["quality_status"] == "PARTIAL"
    assert "HEARTBEAT_REPLY_MISSING" in manifest["quality_reasons"]


def test_copy_vault_websocket_shard_with_causal_heartbeat_can_be_safe():
    manifest = finalize_manifest(_copy_vault_ws_manifest(heartbeat={
        "connection_id": "copy-ws-1",
        "sent_count": 1,
        "received_count": 1,
        "unmatched_pong_count": 0,
        "status": "HEALTHY",
        "first_received_at_ms": 1_500,
        "last_received_at_ms": 1_500,
    }))
    assert manifest["reconciliation"]["status"] == "SOURCE_CONTINUITY_VERIFIED"
    assert manifest["quality_status"] == "SAFE"
    assert manifest["validation_allowed"] is True


def test_point_in_time_copy_vault_snapshot_does_not_need_future_heartbeat():
    manifest = _copy_vault_ws_manifest()
    manifest["family"] = "copy_vault_snapshot"
    manifest["observed_channels"] = ["copy_vault_snapshot"]
    manifest["provenance"]["timestamp_semantics"] = [
        "causal_event_availability"
    ]
    finalized = finalize_manifest(manifest)
    assert finalized["reconciliation"]["status"] == "SNAPSHOT_VERIFIED"
    assert finalized["quality_status"] == "SAFE"
    assert finalized["validation_allowed"] is True


def test_copy_vault_manifest_rejects_malformed_transport_evidence():
    manifest = _copy_vault_ws_manifest(heartbeat={
        "connection_id": "copy-ws-1",
        "sent_count": 1,
        "received_count": 1,
        "unmatched_pong_count": 0,
        "first_received_at_ms": 1_500,
        "last_received_at_ms": 1_500,
    })
    manifest["provenance"]["transports"] = "websocket"
    finalized = finalize_manifest(manifest)
    assert finalized["quality_status"] == "PARTIAL"
    assert "TRANSPORT_EVIDENCE_INVALID" in finalized["quality_reasons"]


def test_copy_vault_manifest_rejects_heartbeat_outside_shard_time_bounds():
    manifest = _copy_vault_ws_manifest(heartbeat={
        "connection_id": "copy-ws-1",
        "sent_count": 1,
        "received_count": 1,
        "unmatched_pong_count": 0,
        "status": "HEALTHY",
        "first_received_at_ms": 2_001,
        "last_received_at_ms": 2_001,
    })
    finalized = finalize_manifest(manifest)
    assert finalized["quality_status"] == "PARTIAL"
    assert "HEARTBEAT_EVIDENCE_INVALID" in finalized["quality_reasons"]


def test_copy_vault_heartbeat_does_not_override_unreconciled_gap():
    manifest = _copy_vault_ws_manifest(heartbeat={
        "connection_id": "copy-ws-1",
        "sent_count": 1,
        "received_count": 1,
        "unmatched_pong_count": 0,
        "first_received_at_ms": 1_500,
        "last_received_at_ms": 1_500,
    })
    manifest["integrity"]["gap_count"] = 1
    finalized = finalize_manifest(manifest)
    assert finalized["quality_status"] == "REJECT"
    assert finalized["replay_compatible"] is False
    assert "SEQUENCE_OR_QUEUE_GAP" in finalized["quality_reasons"]


def test_connection_change_seals_previous_partition_epoch(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    writer.append_batch_records(
        [
            _event(1000, connection="ws-a"),
            _event(1010, connection="ws-a"),
            _event(1020, connection="ws-b"),
        ]
    )
    writer.rotate_all()
    shards = sorted((tmp_path / "ticks").glob("**/shards/*.jsonl.gz"))
    assert len(shards) == 2


def test_bundle_compacts_compatible_small_shards_without_changing_raw(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    writer.append(_event(1000, connection="ws-a"))
    first = writer.rotate_all()
    writer.append(_event(1010, connection="ws-a"))
    second = writer.rotate_all()
    source_shards = sorted((tmp_path / "ticks").glob("**/shards/*.jsonl.gz"))
    source_hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in source_shards}

    index = build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="a" * 40,
        compact_target_bytes=10_000_000,
    )

    assert first and second
    assert index["source_shard_count"] == 2
    assert index["shard_count"] == 1
    assert index["compacted_source_shard_count"] == 2
    import json
    manifest = json.loads(next((tmp_path / "bundle" / "manifests").glob("*.json")).read_text())
    assert manifest["event_count"] == 2
    assert len(manifest["source_shards"]) == 2
    assert manifest["compacted"] is True
    assert source_hashes == {
        path: hashlib.sha256(path.read_bytes()).hexdigest() for path in source_shards
    }


def test_bundle_index_preserves_collection_config_and_continuation_cursor(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    writer.append(_event(1000))
    writer.rotate_all()

    index = build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="a" * 40,
        collection_config={"venue": "bybit", "symbols": ["BTCUSDT"], "tier": "A"},
        continuation_cursor={"last_exchange_ts_ms": 1000},
    )

    assert index["collection_config"] == {
        "venue": "bybit",
        "symbols": ["BTCUSDT"],
        "tier": "A",
    }
    assert index["continuation_cursor"] == {"last_exchange_ts_ms": 1000}


def test_remote_digest_is_required_before_safe(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    writer.append(_event(1000, snapshot=True))
    writer.append(_event(1010))
    writer.rotate_all()

    index = build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="a" * 40,
    )
    assert index["shard_count"] == 1
    manifest_path = next((tmp_path / "bundle" / "manifests").glob("*.json"))
    import json
    manifest = json.loads(manifest_path.read_text())
    assert manifest["quality_status"] == "PARTIAL"
    assert manifest["reconciliation"]["status"] == "SOURCE_CONTINUITY_VERIFIED"
    assert "REMOTE_ASSET_NOT_VERIFIED" in manifest["quality_reasons"]

    asset = tmp_path / "bundle" / "assets" / manifest["release_asset"]
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    verified = verify_remote_asset(
        manifest,
        repository="Rapt0r06300/hyperliquid-smart-wallet-observer",
        release_tag="data-v2-run-1-1",
        release_id=10,
        asset_id=20,
        asset_name=manifest["release_asset"],
        remote_size=asset.stat().st_size,
        remote_digest="sha256:" + digest,
    )
    assert verified["quality_status"] == "SAFE"
    assert verified["validation_allowed"] is True
    assert verified["proof_of_pnl_allowed"] is False


def test_gap_inside_shard_is_rejected_even_with_remote_hash(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    writer.append(_event(1000, gap_count=0))
    writer.append(_event(1010, gap_count=1))
    writer.rotate_all()
    build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="b" * 40,
    )
    import json
    manifest_path = next((tmp_path / "bundle" / "manifests").glob("*.json"))
    manifest = json.loads(manifest_path.read_text())
    asset = tmp_path / "bundle" / "assets" / manifest["release_asset"]
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    verified = verify_remote_asset(
        manifest,
        repository="Rapt0r06300/hyperliquid-smart-wallet-observer",
        release_tag="data-v2-run-2-1",
        release_id=11,
        asset_id=21,
        asset_name=manifest["release_asset"],
        remote_size=asset.stat().st_size,
        remote_digest="sha256:" + digest,
    )
    status, reasons = assess_manifest(verified)
    assert status == "REJECT"
    assert "SEQUENCE_OR_QUEUE_GAP" in reasons


def test_wrong_remote_digest_never_promotes_safe(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    writer.append(_event(1000, snapshot=True))
    writer.rotate_all()
    build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="c" * 40,
    )
    import json
    manifest = json.loads(next((tmp_path / "bundle" / "manifests").glob("*.json")).read_text())
    asset = tmp_path / "bundle" / "assets" / manifest["release_asset"]
    verified = verify_remote_asset(
        manifest,
        repository="Rapt0r06300/hyperliquid-smart-wallet-observer",
        release_tag="data-v2-run-3-1",
        release_id=12,
        asset_id=22,
        asset_name=manifest["release_asset"],
        remote_size=asset.stat().st_size,
        remote_digest="sha256:" + "0" * 64,
    )
    assert verified["asset_verified"] is False
    assert verified["quality_status"] == "PARTIAL"
    assert verified["validation_allowed"] is False


def test_collection_queue_drop_rejects_every_native_bundle_shard(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    writer.append(_event(1000))
    writer.append(_event(1010))
    writer.rotate_all()

    index = build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="d" * 40,
        collection_queue_drops=3,
    )
    assert index["collection_queue_drops"] == 3
    assert index["reject_count"] == index["shard_count"] == 1
    assert index["safe_count"] == 0

    import json
    manifest = json.loads(
        next((tmp_path / "bundle" / "manifests").glob("*.json")).read_text()
    )
    assert manifest["collection_queue_drops"] == 3
    assert manifest["integrity"]["gap_count"] >= 3
    assert manifest["quality_status"] == "REJECT"
    assert "SEQUENCE_OR_QUEUE_GAP" in manifest["quality_reasons"]


def test_clean_live_trade_shard_can_use_source_continuity(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    trade = TickEnvelope(
        source_id="bybit_public_ws",
        channel="trades",
        instrument="BTCUSDT",
        event_kind="EVENT",
        raw_payload={"topic": "publicTrade.BTCUSDT", "ts": 1000, "data": [{"i": "a"}]},
        exchange_ts_ms=1000,
        received_ts_ms=1005,
        local_monotonic_ns=1_000_000,
        connection_id="ws-1",
        sequence=1,
        provenance={
            "access": "read_only",
            "transport": "websocket",
            "authenticated": False,
        },
    )
    writer.append(trade)
    writer.rotate_all()

    build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="e" * 40,
    )
    import json
    manifest_path = next((tmp_path / "bundle" / "manifests").glob("*.json"))
    manifest = json.loads(manifest_path.read_text())
    assert manifest["family"] == "trades"
    assert manifest["reconciliation"]["status"] == "SOURCE_CONTINUITY_VERIFIED"
    assert manifest["quality_status"] == "PARTIAL"
    assert "RECONCILIATION_MATCH_REQUIRED" not in manifest["quality_reasons"]
    assert "REMOTE_ASSET_NOT_VERIFIED" in manifest["quality_reasons"]

    asset = tmp_path / "bundle" / "assets" / manifest["release_asset"]
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    verified = verify_remote_asset(
        manifest,
        repository="Rapt0r06300/hyperliquid-smart-wallet-observer",
        release_tag="data-v2-run-trades",
        release_id=30,
        asset_id=40,
        asset_name=manifest["release_asset"],
        remote_size=asset.stat().st_size,
        remote_digest="sha256:" + digest,
    )
    assert verified["quality_status"] == "SAFE"

    reconciled = attach_reconciliation(
        verified,
        {
            "status": "MATCHED",
            "live_count": 1,
            "reference_count": 1,
            "matched_count": 1,
            "missing_from_live": 0,
            "live_only": 0,
            "duplicate_live_keys": 0,
            "backfill_status": "OK",
        },
    )
    assert reconciled["quality_status"] == "SAFE"
    assert reconciled["validation_allowed"] is True


def test_partial_trade_reconciliation_never_promotes_safe(tmp_path) -> None:
    manifest = {
        "event_count": 1,
        "bytes": 10,
        "start_ts_ms": 1000,
        "end_ts_ms": 1000,
        "sha256": "f" * 64,
        "collector_version": "f" * 40,
        "family": "trades",
        "asset_verified": True,
        "integrity": {
            "gap_count": 0,
            "duplicate_count": 0,
            "regression_count": 0,
            "missing_timestamp_count": 0,
            "missing_monotonic_count": 0,
            "desync_count": 0,
        },
        "provenance": {
            "public_data_only": True,
            "authenticated": False,
            "real_execution": False,
            "transports": ["websocket"],
        },
        "synchronization": {"connection_count": 1},
        "required_channels": [],
        "observed_channels": ["trades"],
        "cost_model": {"applicable": False, "ready": False},
        "reconciliation": {"status": "UNVERIFIED"},
        "replay_compatible": True,
    }
    partial = attach_reconciliation(
        manifest,
        {
            "status": "PARTIAL",
            "live_count": 10,
            "reference_count": 11,
            "matched_count": 10,
            "missing_from_live": 1,
            "live_only": 0,
            "duplicate_live_keys": 0,
            "backfill_status": "OK",
        },
    )
    assert partial["quality_status"] == "PARTIAL"
    assert "RECONCILIATION_MATCH_REQUIRED" in partial["quality_reasons"]


def test_reference_tail_lag_preserves_locally_proven_source_continuity() -> None:
    manifest = {
        "event_count": 10,
        "bytes": 100,
        "start_ts_ms": 1000,
        "end_ts_ms": 2000,
        "sha256": "f" * 64,
        "collector_version": "f" * 40,
        "family": "trades",
        "asset_verified": True,
        "integrity": {
            "gap_count": 0,
            "duplicate_count": 0,
            "regression_count": 0,
            "missing_timestamp_count": 0,
            "missing_monotonic_count": 0,
            "desync_count": 0,
        },
        "provenance": {
            "public_data_only": True,
            "authenticated": False,
            "real_execution": False,
            "transports": ["websocket"],
        },
        "synchronization": {"connection_count": 1},
        "required_channels": [],
        "observed_channels": ["trades"],
        "cost_model": {"applicable": False, "ready": False},
        "reconciliation": {"status": "UNVERIFIED"},
        "replay_compatible": True,
    }
    reconciled = attach_reconciliation(
        manifest,
        {
            "status": "PARTIAL",
            "live_count": 10,
            "reference_count": 8,
            "matched_count": 8,
            "missing_from_live": 0,
            "live_only": 2,
            "duplicate_live_keys": 0,
        },
    )
    assert reconciled["reconciliation"]["status"] == "SOURCE_CONTINUITY_VERIFIED"
    assert reconciled["reconciliation"]["reference_status"] == "PARTIAL"
    assert reconciled["quality_status"] == "SAFE"


def test_receive_observation_snapshot_can_be_safe_without_exchange_timestamp(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    event = TickEnvelope(
        source_id="hyperliquid_public_ws",
        channel="activeAssetCtx",
        instrument="BTC",
        event_kind="SNAPSHOT",
        raw_payload={"channel": "activeAssetCtx", "data": {"coin": "BTC"}},
        exchange_ts_ms=None,
        received_ts_ms=1_005,
        local_monotonic_ns=1_000_000,
        connection_id="hl-1",
        sequence=None,
        provenance={
            "access": "read_only",
            "transport": "websocket",
            "authenticated": False,
            "timestamp_semantics": "receive_observation_time_only",
        },
        parsed_summary={"mark_price": 100.0},
    )
    writer.append(event)
    writer.rotate_all()

    build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="9" * 40,
    )
    import json
    manifest = json.loads(next((tmp_path / "bundle" / "manifests").glob("*.json")).read_text())
    assert manifest["integrity"]["missing_timestamp_count"] == 0
    assert manifest["quality_status"] == "PARTIAL"
    assert "REMOTE_ASSET_NOT_VERIFIED" in manifest["quality_reasons"]

    asset = tmp_path / "bundle" / "assets" / manifest["release_asset"]
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    verified = verify_remote_asset(
        manifest,
        repository="Rapt0r06300/hyperliquid-smart-wallet-observer",
        release_tag="data-v2-receive-only",
        release_id=90,
        asset_id=91,
        asset_name=manifest["release_asset"],
        remote_size=asset.stat().st_size,
        remote_digest="sha256:" + digest,
    )
    assert verified["quality_status"] == "SAFE"
    assert verified["validation_allowed"] is True


def test_missing_exchange_timestamp_without_explicit_semantics_stays_partial(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=10_000_000)
    event = TickEnvelope(
        source_id="hyperliquid_public_ws",
        channel="activeAssetCtx",
        instrument="ETH",
        event_kind="SNAPSHOT",
        raw_payload={"channel": "activeAssetCtx", "data": {"coin": "ETH"}},
        exchange_ts_ms=None,
        received_ts_ms=2_005,
        local_monotonic_ns=2_000_000,
        connection_id="hl-1",
        sequence=None,
        provenance={
            "access": "read_only",
            "transport": "websocket",
            "authenticated": False,
        },
    )
    writer.append(event)
    writer.rotate_all()

    build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="8" * 40,
    )
    import json
    manifest = json.loads(next((tmp_path / "bundle" / "manifests").glob("*.json")).read_text())
    assert manifest["integrity"]["missing_timestamp_count"] == 1

    asset = tmp_path / "bundle" / "assets" / manifest["release_asset"]
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    verified = verify_remote_asset(
        manifest,
        repository="Rapt0r06300/hyperliquid-smart-wallet-observer",
        release_tag="data-v2-missing-time",
        release_id=92,
        asset_id=93,
        asset_name=manifest["release_asset"],
        remote_size=asset.stat().st_size,
        remote_digest="sha256:" + digest,
    )
    assert verified["quality_status"] == "PARTIAL"
    assert "MISSING_EXCHANGE_OR_RECEIVE_TIMESTAMP" in verified["quality_reasons"]


def test_explicit_trade_reconciliation_mismatch_is_rejected() -> None:
    manifest = {
        "event_count": 2,
        "bytes": 100,
        "start_ts_ms": 1000,
        "end_ts_ms": 1010,
        "sha256": "a" * 64,
        "collector_version": "b" * 40,
        "family": "trades",
        "asset_verified": True,
        "integrity": {
            "gap_count": 0,
            "duplicate_count": 0,
            "regression_count": 0,
            "missing_timestamp_count": 0,
            "missing_monotonic_count": 0,
            "desync_count": 0,
        },
        "provenance": {
            "public_data_only": True,
            "authenticated": False,
            "real_execution": False,
            "transports": ["websocket"],
        },
        "synchronization": {"connection_count": 1},
        "required_channels": [],
        "observed_channels": ["trades"],
        "cost_model": {"applicable": False, "ready": False},
        "reconciliation": {"status": "UNVERIFIED"},
        "replay_compatible": True,
    }
    rejected = attach_reconciliation(
        manifest,
        {
            "status": "MISMATCH",
            "live_count": 2,
            "reference_count": 2,
            "matched_count": 1,
            "missing_from_live": 1,
            "live_only": 1,
            "duplicate_live_keys": 0,
        },
    )
    assert rejected["quality_status"] == "REJECT"
    assert rejected["validation_allowed"] is False
    assert "RECONCILIATION_MISMATCH" in rejected["quality_reasons"]


def test_binance_agg_trade_family_requires_explicit_matched_reference() -> None:
    manifest = {
        "event_count": 2,
        "bytes": 100,
        "start_ts_ms": 1000,
        "end_ts_ms": 1010,
        "sha256": "a" * 64,
        "collector_version": "b" * 40,
        "family": "agg_trades",
        "asset_verified": True,
        "integrity": {
            "gap_count": 0,
            "duplicate_count": 0,
            "regression_count": 0,
            "missing_timestamp_count": 0,
            "missing_monotonic_count": 0,
            "desync_count": 0,
        },
        "provenance": {
            "public_data_only": True,
            "authenticated": False,
            "real_execution": False,
            "transports": ["websocket"],
        },
        "synchronization": {"connection_count": 1},
        "required_channels": [],
        "observed_channels": ["agg_trades"],
        "cost_model": {"applicable": False, "ready": False},
        "reconciliation": {"status": "UNVERIFIED"},
        "replay_compatible": True,
    }
    status, reasons = assess_manifest(manifest)
    assert status == "PARTIAL"
    assert "RECONCILIATION_MATCH_REQUIRED" in reasons

    reconciled = attach_reconciliation(
        manifest,
        {
            "status": "MATCHED",
            "live_count": 2,
            "reference_count": 2,
            "matched_count": 2,
            "missing_from_live": 0,
            "live_only": 0,
            "duplicate_live_keys": 0,
        },
    )
    assert reconciled["quality_status"] == "SAFE"
    assert reconciled["validation_allowed"] is True
    assert reconciled["proof_of_pnl_allowed"] is False

def test_safe_requires_explicit_replay_compatibility() -> None:
    manifest = {
        "event_count": 1,
        "bytes": 10,
        "start_ts_ms": 1000,
        "end_ts_ms": 1000,
        "sha256": "a" * 64,
        "collector_version": "a" * 40,
        "family": "funding_settlement",
        "asset_verified": True,
        "integrity": {
            "gap_count": 0,
            "duplicate_count": 0,
            "regression_count": 0,
            "missing_timestamp_count": 0,
            "missing_monotonic_count": 0,
            "desync_count": 0,
        },
        "provenance": {
            "public_data_only": True,
            "authenticated": False,
            "real_execution": False,
            "transports": ["https"],
        },
        "synchronization": {"connection_count": 0},
        "required_channels": [],
        "observed_channels": ["funding_settlement"],
        "cost_model": {"applicable": False, "ready": False},
        "reconciliation": {"status": "SNAPSHOT_VERIFIED"},
    }
    status, reasons = assess_manifest(manifest)
    assert status == "PARTIAL"
    assert "REPLAY_COMPATIBILITY_NOT_PROVEN" in reasons
    manifest["replay_compatible"] = True
    status, reasons = assess_manifest(manifest)
    assert status == "SAFE"
    assert reasons == []



def test_queue_loss_attached_after_export_invalidates_old_replay_receipt(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks", rotate_bytes=100000)
    writer.append(_event(1000, snapshot=True))
    writer.rotate_all()
    build_bundle(
        tmp_path / "ticks",
        tmp_path / "bundle",
        collector_version="a" * 40,
    )
    import json
    row_path = next((tmp_path / "bundle" / "manifests").glob("*.json"))
    manifest = json.loads(row_path.read_text())
    assert manifest["replay_compatible"] is True
    manifest["integrity"]["gap_count"] += 5
    manifest["collection_queue_drops"] = 5
    repaired = finalize_manifest(manifest)
    assert repaired["quality_status"] == "REJECT"
    assert repaired["replay_compatible"] is False
    assert "QUEUE_DROPS" in repaired["replay_reason"]
    assert repaired["validation_allowed"] is False


def test_corrupt_integrity_proof_cannot_become_safe(tmp_path) -> None:
    import json
    writer = PartitionedTickDatasetWriter(tmp_path / "ticks")
    writer.append(_event(1000, snapshot=True))
    writer.rotate_all()
    build_bundle(tmp_path / "ticks", tmp_path / "bundle", collector_version="a" * 40)
    manifest_path = next((tmp_path / "bundle" / "manifests").glob("*.json"))
    row = json.loads(manifest_path.read_text(encoding="utf-8"))
    row["asset_verified"] = True
    assert finalize_manifest(row)["quality_status"] == "SAFE"

    for name, value in (
        ("gap_count", None),
        ("regression_count", "0"),
        ("duplicate_count", -1),
        ("invalid_record_count", "unknown"),
    ):
        altered = {**row, "integrity": {**row["integrity"], name: value}}
        verdict = finalize_manifest(altered)
        assert verdict["quality_status"] == "REJECT"
        assert verdict["validation_allowed"] is False
        assert "INCOMPLETE_OR_INVALID_INTEGRITY_COUNTERS" in verdict["quality_reasons"]


def test_collector_replay_only_admission_never_stages_reject_payload(tmp_path) -> None:
    """Source admission happens BEFORE GitHub Release publication or packing."""
    import json

    writer = PartitionedTickDatasetWriter(tmp_path / "raw")
    writer.append(_event(1_000, connection="good", snapshot=True))
    writer.append(_event(1_010, connection="bad", gap_count=1))
    writer.rotate_all()

    bundle_dir = tmp_path / "bundle"
    index = build_bundle(
        tmp_path / "raw", bundle_dir,
        collector_version="a" * 40,
        replay_admission_only=True,
    )

    assert index["source_shard_count"] == 2
    assert index["shard_count"] == 1
    assert index["partial_count"] == 1  # Remote SHA verification is pending.
    assert index["reject_count"] == 0
    assert index["source_admission"]["mode"] == "replay_only"
    assert index["source_admission"]["excluded_shards"] == 1
    assert index["source_admission"]["no_rejected_payload_published"] is True
    assert len(list((bundle_dir / "assets").glob("*.jsonl.gz"))) == 1
    assert len(list((bundle_dir / "manifests").glob("*.json"))) == 1
    row = json.loads((bundle_dir / index["manifests"][0]).read_text())
    assert row["replay_compatible"] is True
    assert row["quality_status"] == "PARTIAL"
    assert row["quality_reasons"] == ["REMOTE_ASSET_NOT_VERIFIED"]
    # The publisher can promote only after checking the real remote digest;
    # the final download/sync must never see this provisional PARTIAL label.
    assert row["validation_allowed"] is False
    # A digest-derived asset name may legitimately contain the hex letters
    # "bad"; inspect the actual published payload instead of substring matching.
    import gzip

    published = []
    for asset in (bundle_dir / "assets").glob("*.jsonl.gz"):
        with gzip.open(asset, "rt", encoding="utf-8") as handle:
            published.extend(json.loads(line) for line in handle)
    assert published
    assert all(row["connection_id"] == "good" for row in published)
    assert all(int(row["gap_count"]) == 0 for row in published)


def test_admission_rejection_summary_keeps_exact_excluded_record_counts():
    summary = summarize_admission_rejections(
        [
            {
                "reasons": ["GAP"],
                "compressed_bytes": 100,
                "record_count": 3,
                "family": "l2Book",
            },
            {
                "reasons": ["NO_REPLAY_ADAPTER"],
                "compressed_bytes": 50,
                "record_count": 4,
                "family": "trades",
            },
        ]
    )

    assert summary["excluded_shards"] == 2
    assert summary["excluded_record_count"] == 7
    assert summary["excluded_record_count_exact"] is True
    assert summary["excluded_record_count_by_family"] == {
        "l2book": 3,
        "trades": 4,
    }
    assert summary["excluded_compressed_bytes"] == 150
    assert summary["excluded_compressed_bytes_exact"] is True
    assert summary["no_rejected_payload_published"] is True

    incomplete = summarize_admission_rejections(
        [{"reasons": ["UNKNOWN"], "compressed_bytes": 1, "family": "trades"}]
    )
    assert incomplete["excluded_record_count"] is None
    assert incomplete["excluded_record_count_exact"] is False
    assert incomplete["excluded_compressed_bytes"] == 1
    assert incomplete["excluded_compressed_bytes_exact"] is True

    unknown_size = summarize_admission_rejections(
        [{"reasons": ["UNKNOWN"], "record_count": 1, "family": "trades"}]
    )
    assert unknown_size["excluded_compressed_bytes"] is None
    assert unknown_size["excluded_compressed_bytes_exact"] is False
