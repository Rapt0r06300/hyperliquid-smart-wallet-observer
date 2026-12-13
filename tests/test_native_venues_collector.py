from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hl_observer.collection.native_venue_market import NativeMarketSnapshot
from hl_observer.collection.tick_dataset import TickEnvelope
from hl_observer.ops.collecteur_registry import (
    COLLECTEURS_CORE,
    COLLECTEURS_HARVEST,
    REGISTRE,
)
from tools import collecter_native_venues as native_module
from tools.collecter_native_venues import (
    RecordingNativeVenueCoordinator,
    envelope_from_snapshot,
    snapshot_summary,
)


def test_native_venues_is_harvest_not_core() -> None:
    assert "native-venues" in COLLECTEURS_HARVEST
    assert "native-venues" not in COLLECTEURS_CORE
    row = next(item for item in REGISTRE if item["nom"] == "native-venues")
    assert row["script"] == "tools/collecter_native_venues.py"
    assert row["heartbeat"] == "runtime/data/native_venues_heartbeat.json"


def test_snapshot_summary_is_explicitly_read_only() -> None:
    snap = NativeMarketSnapshot.build(
        venue="bybit",
        coin="BTC",
        exchange_symbol="BTCUSDT",
        bid=100.0,
        ask=100.1,
        exchange_ts_ms=1_700_000_000_000,
        receive_ts_ms=1_700_000_000_010,
        now_ms=1_700_000_000_010,
    )
    summary = snapshot_summary(snap)
    assert summary["venue"] == "bybit"
    assert summary["coin"] == "BTC"
    assert summary["mid"] > 0
    assert summary["read_only"] is True
    assert summary["real_execution"] is False

    envelope = envelope_from_snapshot(
        snap,
        {"topic": "orderbook.1.BTCUSDT", "type": "snapshot"},
        monotonic_ns=123,
    )
    record = envelope.as_record(written_ts_ms=1_700_000_000_020)
    assert record["source_id"] == "bybit_public_readonly"
    assert record["local_monotonic_ns"] == 123
    assert record["read_only"] is True
    assert record["real_execution"] is False


def test_recording_coordinator_emits_normalized_bybit_snapshot() -> None:
    captured = []
    coordinator = RecordingNativeVenueCoordinator(
        on_snapshot=captured.append,
        clock_domain_id="test-clock-domain",
        ccxt_snapshot_path=None,
        stale_after_ms=1_000,
    )
    payload = {
        "topic": "orderbook.50.BTCUSDT",
        "type": "snapshot",
        "ts": 1_700_000_000_010,
        "data": {
            "s": "BTCUSDT",
            "b": [["65000.0", "2.5"]],
            "a": [["65001.0", "1.5"]],
            "u": 42,
            "seq": 100,
            "cts": 1_700_000_000_000,
        },
    }
    snap = coordinator.ingest_bybit(
        payload,
        receive_ts_ms=1_700_000_000_015,
        now_ms=1_700_000_000_015,
    )
    assert snap is not None
    assert snap.venue == "bybit"
    assert captured
    record = captured[0].as_record(written_ts_ms=1_700_000_000_020)
    assert record["parsed_summary"]["bid"] == 65000.0
    assert record["parsed_summary"]["ask"] == 65001.0
    assert record["parsed_summary"]["clock_domain_id"] == "test-clock-domain"


def test_native_collector_has_no_execution_surface() -> None:
    text = Path("tools/collecter_native_venues.py").read_text(encoding="utf-8").lower()
    assert "/exchange" not in text
    assert "private_key" not in text
    assert "place_order" not in text
    assert "cancel_order" not in text


def test_native_runner_publishes_canonical_harvest_heartbeat() -> None:
    text = Path("tools/collecter_native_venues.py").read_text(encoding="utf-8")
    assert 'HB.battre(' in text
    assert '"native-venues"' in text
    assert 'venue for venue in ("bybit", "okx") if venue in enabled_venues' in text
    assert '"required_venues_ready"' in text
    assert '"queue_estimated_bytes"' in text
    assert '"queue_oversized_drops"' in text
    assert "HEARTBEAT_WRITE_INTERVAL_S = 5.0" in text
    assert "writer.stats(include_partitions=False)" in text
    assert "counts.get(venue, 0) > 0" in text
    assert "last_event_ms.get(venue, 0) > 0" in text
    assert "final_health = coordinator.health" in text
    assert '"coordinator_health": final_health' in text


def test_native_collector_batches_mutable_manifests_without_skipping_durable_event_fsync():
    text = Path("tools/collecter_native_venues.py").read_text(encoding="utf-8")
    writer_source = Path(
        "src/hl_observer/collection/tick_dataset.py"
    ).read_text(encoding="utf-8")
    assert "MANIFEST_FLUSH_RECORDS = 128" in text
    assert "flush_every=MANIFEST_FLUSH_RECORDS" in text
    assert "os.fsync(handle.fileno())" in writer_source
    assert "self._records_since_manifest >= self.flush_every" in writer_source

def test_native_final_heartbeat_preserves_coordinator_health() -> None:
    text = Path("tools/collecter_native_venues.py").read_text(encoding="utf-8")
    assert "final_health = coordinator.health(" in text
    final_block = text.split("final = {", 1)[1]
    assert '"coordinator_health": final_health' in final_block

def test_native_heartbeat_exposes_per_channel_counts() -> None:
    text = Path("tools/collecter_native_venues.py").read_text(encoding="utf-8")
    assert "channel_counts: dict[str, dict[str, int]]" in text
    assert 'venue_counts[channel] = int(venue_counts.get(channel, 0)) + 1' in text
    assert '"channel_counts": {' in text


@pytest.mark.parametrize(
    ("reject_queue_event", "received_timestamps"),
    [
        (False, (1_700_000_000_000,)),
        (True, (1_700_000_000_000,)),
        (False, (0,)),
        (False, (1_700_000_000_000, 0)),
    ],
)
def test_native_enqueue_records_each_envelope_once(
    monkeypatch, tmp_path, capsys, reject_queue_event, received_timestamps
) -> None:
    coordinator_instances = []

    class FakeCoordinator:
        def __init__(self, *, on_snapshot, **_kwargs):
            self.on_snapshot = on_snapshot
            self.bybit_client = SimpleNamespace(
                last_instrument_metadata=(),
                rest_base_url="https://api.bybit.com",
            )
            self.emitted = False
            self.loop_ticks = 0
            coordinator_instances.append(self)

        def discover(self):
            return ["BTCUSDT"]

        def refresh_clock_sync(self):
            return None

        def symbols_for(self, venue):
            return ("BTCUSDT",) if venue == "bybit" else ()

        async def run_bybit(self):
            while True:
                self.loop_ticks += 1
                if not self.emitted:
                    self.emitted = True
                    now_ms = 1_700_000_000_000
                    for received_ts_ms in received_timestamps:
                        self.on_snapshot(TickEnvelope(
                            source_id="bybit_public_readonly",
                            channel="orderbook_snapshot",
                            instrument="BTCUSDT",
                            event_kind="L2_SNAPSHOT",
                            raw_payload={"test": "real-shape"},
                            received_ts_ms=received_ts_ms,
                            exchange_ts_ms=now_ms,
                        ))
                await asyncio.sleep(0.01)

        async def run_clock_sync(self):
            await asyncio.sleep(60)

        def health(self, *, now_ms):
            return {"checked_at_ms": now_ms}

    class FakeWriter:
        def __init__(self, *_args, **_kwargs):
            self.rows = []

        def append_batch(self, rows):
            if rows and not reject_queue_event:
                time.sleep(0.6)  # simulate a slow local disk write
            self.rows.extend(rows)
            return len(rows)

        def rotate_all(self):
            return None

        def stats(self, *, include_partitions=True):
            result = {
                "partition_count": 1,
                "records_written": len(self.rows),
                "bytes_written": 0,
                "partition_details_included": include_partitions,
                "read_only": True,
                "real_execution": False,
            }
            if include_partitions:
                result["partitions"] = {"test": {"records_written": len(self.rows)}}
            return result

    writer = FakeWriter()
    heartbeats = []

    class RejectingQueue:
        max_estimated_bytes = 1
        estimated_bytes = 0

        def __init__(self, **_kwargs):
            pass

        def __len__(self):
            return 0

        def append(self, envelope, *, on_drop):
            on_drop(envelope)
            return False

        def pop_batch(self, **_kwargs):
            return []

    if reject_queue_event:
        monkeypatch.setattr(
            native_module, "BoundedTickEnvelopeQueue", RejectingQueue
        )
    monkeypatch.setattr(native_module, "RecordingNativeVenueCoordinator", FakeCoordinator)
    monkeypatch.setattr(native_module, "PartitionedTickDatasetWriter", lambda *a, **k: writer)
    monkeypatch.setattr(native_module, "build_bundle", lambda *a, **k: {})
    monkeypatch.setattr(
        native_module,
        "_atomic_json",
        lambda _path, payload, **_kwargs: heartbeats.append(payload) or True,
    )
    monkeypatch.setattr(native_module.HB, "battre", lambda *a, **k: None)
    monkeypatch.setattr(native_module, "fetch_bybit_funding_settlements", _async_empty)

    result = asyncio.run(native_module._run(
        tmp_path,
        max_symbols=1,
        stale_after_ms=1_000,
            # Keep the 50-cycle responsiveness assertion while giving Windows
            # hosts sharing CPU with active collectors enough scheduling margin.
            duration_s=0.9,
        universe_refresh_s=0,
        enabled_venues=("bybit",),
    ))

    assert result == 0
    assert coordinator_instances[0].loop_ticks >= 50
    expected_states = ["RUNNING", "STOPPING", "STOPPED"]
    assert [row["state"] for row in heartbeats] == expected_states
    valid_count = sum(ts_ms > 0 for ts_ms in received_timestamps)
    invalid_count = sum(ts_ms <= 0 for ts_ms in received_timestamps)
    accepted_count = 0 if reject_queue_event else valid_count
    assert heartbeats[0]["writer_batch_pending"] is bool(accepted_count)
    assert heartbeats[0]["writer_batch_records"] == accepted_count
    assert len(writer.rows) == accepted_count
    if accepted_count:
        assert writer.rows[0].raw_payload == '{"test":"real-shape"}'
    assert heartbeats
    final = heartbeats[-1]
    assert final["required_venues_ready"] is bool(accepted_count)
    assert final["channel_counts"]["bybit"].get("orderbook_snapshot", 0) == (
        accepted_count
    )
    assert final["last_event_ms"]["bybit"] == (
        max((ts for ts in received_timestamps if ts > 0), default=0)
        if accepted_count
        else 0
    )
    assert final["queue_drops_by_venue"] == (
        {"bybit": len(received_timestamps)} if reject_queue_event else {}
    )
    assert final["queue_drops_by_channel"].get("bybit", {}) == (
        {"orderbook_snapshot": len(received_timestamps)} if reject_queue_event else {}
    )
    assert final["invalid_receive_timestamp_count"] == (
        0 if reject_queue_event else invalid_count
    )
    assert final["invalid_receive_timestamp_by_venue"] == (
        {"bybit": invalid_count} if invalid_count and not reject_queue_event else {}
    )
    assert final["pid"] > 0
    assert final["collection_run_id"]
    assert "bybit reconnect #1" not in capsys.readouterr().out
    assert "partitions" not in final["dataset"]
    assert final["dataset"]["partition_details_included"] is False
    assert final["dataset"]["records_written"] == len(writer.rows)


def test_queue_compacts_mapping_without_changing_persisted_record():
    original = {"z": ["é", 2], "a": {"bid": "1.25"}}
    envelope = TickEnvelope(
        source_id="bybit_public_ws",
        channel="l2Book",
        instrument="BTCUSDT",
        event_kind="UPDATE",
        raw_payload=original,
        received_ts_ms=1_700_000_000_000,
        sequence=7,
    )

    expected = envelope.as_record(written_ts_ms=1_700_000_000_001)
    queued = native_module._prepare_queue_envelope(envelope)

    assert queued is not envelope
    assert envelope.raw_payload is original
    assert isinstance(queued.raw_payload, str)
    assert queued.as_record(written_ts_ms=1_700_000_000_001) == expected


async def _async_empty(*_args, **_kwargs):
    return []



def test_native_writer_takes_the_whole_queue_in_one_batch() -> None:
    """11/12/2026 — mesuré : chaque lot paie un fsync par partition touchée (~1 150 partitions, ~3 s), quelle
    que soit sa taille. Plafonné à 5 000 ticks (≈ 3 500 avec l'estimation d'octets), l'écrivain suivait
    1 200 ticks/s pour ~4 150 reçus/s : 96 % jetés. Un lot prend désormais toute la file (banc : 4 500
    ticks/s avec 15 000 ticks par lot), la mémoire restant bornée par les plafonds de la file."""
    import inspect

    assert native_module.WRITE_BATCH_MAX_ITEMS >= native_module.QUEUE_MAX
    assert native_module.WRITE_BATCH_MAX_BYTES >= native_module.QUEUE_MAX_BYTES
    source = inspect.getsource(native_module._run)
    assert source.count("max_items=WRITE_BATCH_MAX_ITEMS") == 2
    assert source.count("max_estimated_bytes=WRITE_BATCH_MAX_BYTES") == 2
    assert "max_items=5_000" not in source


def test_native_queue_holds_a_rotation_wave_on_top_of_the_steady_backlog() -> None:
    """11/12/2026 23:30 — mesuré (banc, ~1 200 partitions) : un lot paie ~4,3 s de fsync fixes + ~62 µs par tick.
    À ~3 800 ticks/s, la file garde en régime établi ~21 000 ticks, et ~38 000 quand les fsync ralentissent : le
    plafond de 256 Mo estimés (~28 900 ticks) débordait déjà hors des vagues de fermeture (1 à 26 % jetés).
    768 Mo estimés (~86 000 ticks ; 410 à 650 Mo réels mesurés, 4,8 à 7,5 Ko par tick) laissent ~17 s de marge
    pour une sous-vague, et des lots de 84 000 ticks écrivent ~9 000 ticks/s au lieu de ~4 700."""
    assert native_module.QUEUE_MAX_BYTES == 768 * 1024 * 1024
    assert native_module.QUEUE_MAX >= 150_000
    assert native_module.WRITE_BATCH_MAX_BYTES == native_module.QUEUE_MAX_BYTES
