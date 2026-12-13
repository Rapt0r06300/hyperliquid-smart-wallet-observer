from __future__ import annotations

import json

from hl_observer.collection.partitioned_tick_dataset import PartitionedTickDatasetWriter
from hl_observer.collection.tick_dataset import TickDatasetWriter, TickEnvelope
from hl_observer.datasets.v2_export import build_manifest_from_tick_shard


def envelope(source: str, channel: str, instrument: str, ts: int) -> TickEnvelope:
    return TickEnvelope(
        source_id=source,
        channel=channel,
        instrument=instrument,
        event_kind="UPDATE",
        raw_payload={"ts": ts, "instrument": instrument},
        exchange_ts_ms=ts,
        received_ts_ms=ts + 5,
        local_monotonic_ns=ts * 1_000,
        connection_id="c1",
        sequence=ts,
        provenance={
            "access": "read_only",
            "authenticated": False,
        },
    )


def test_partitioned_writer_never_mixes_symbol_or_channel(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    batch = [
        envelope("bybit_public_ws", "l2Book", "BTCUSDT", 1000),
        envelope("bybit_public_ws", "trades", "BTCUSDT", 1001),
        envelope("bybit_public_ws", "l2Book", "ETHUSDT", 1002),
    ]
    records = writer.append_batch_records(batch)
    assert len(records) == 3
    assert writer.stats()["partition_count"] == 3

    paths = sorted(tmp_path.glob("*/*/*/ticks.current.jsonl"))
    assert len(paths) == 3
    for path in paths:
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert len({(row["source_id"], row["channel"], row["instrument"]) for row in rows}) == 1


def test_count_only_batch_writes_the_same_bytes_without_returning_records(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("hl_observer.collection.tick_dataset.time.time", lambda: 1_700_000_000)
    batch = [
        envelope("bybit_public_ws", "trades", "BTCUSDT", 1000 + index)
        for index in range(8)
    ] + [envelope("okx_public_ws", "l2Book", "ETH-USDT-SWAP", 2000 + index) for index in range(5)]

    count_writer = PartitionedTickDatasetWriter(tmp_path / "count", rotate_bytes=10_000_000)
    records_writer = PartitionedTickDatasetWriter(tmp_path / "records", rotate_bytes=10_000_000)

    with monkeypatch.context() as patch:
        def fail_if_receipt_records_are_materialized(*_args, **_kwargs):
            raise AssertionError("count-only write must not materialize receipt records")

        patch.setattr(
            TickDatasetWriter,
            "append_batch_records",
            fail_if_receipt_records_are_materialized,
        )
        assert count_writer.append_batch(batch) == len(batch)
    assert len(records_writer.append_batch_records(batch)) == len(batch)

    count_paths = {
        path.relative_to(tmp_path / "count"): path.read_bytes()
        for path in (tmp_path / "count").rglob("ticks.current.jsonl")
    }
    records_paths = {
        path.relative_to(tmp_path / "records"): path.read_bytes()
        for path in (tmp_path / "records").rglob("ticks.current.jsonl")
    }
    assert count_paths == records_paths


def test_partitioned_writer_compact_stats_keep_exact_totals(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    writer.append_batch_records(
        [
            envelope("bybit_public_ws", "l2Book", "BTCUSDT", 1000),
            envelope("bybit_public_ws", "trades", "BTCUSDT", 1001),
            envelope("okx_public_ws", "trades", "ETH-USDT-SWAP", 1002),
        ]
    )

    full = writer.stats()
    compact = writer.stats(include_partitions=False)

    assert len(full["partitions"]) == 3
    assert "partitions" not in compact
    for key in (
        "partition_count",
        "records_written",
        "bytes_written",
        "read_only",
        "real_execution",
    ):
        assert compact[key] == full[key]
    assert full["partition_details_included"] is True
    assert compact["partition_details_included"] is False


def test_rotate_all_seals_each_partition(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    writer.append(envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", 1000))
    writer.append(envelope("okx_public_ws", "trades", "BTC-USDT-SWAP", 1001))
    shards = writer.rotate_all()
    assert len(shards) == 2
    assert all(path.name.endswith(".jsonl.gz") for path in shards)


def test_unicode_instruments_cannot_collapse_into_one_partition(tmp_path) -> None:
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    instruments = ("哈基米USDT", "牛来USDT", "龙虾USDT")
    writer.append_batch_records(
        [
            envelope("bitget_public_rest", "instrument_metadata", symbol, 2000 + index)
            for index, symbol in enumerate(instruments)
        ]
    )

    shards = writer.rotate_all()
    assert len(shards) == 3

    manifests = [
        build_manifest_from_tick_shard(
            shard,
            collector_version="test-unicode-partitions",
        )
        for shard in shards
    ]
    assert {manifest["symbol"] for manifest in manifests} == set(instruments)
    assert all(manifest["source"] == "bitget_public_rest" for manifest in manifests)
    assert all(manifest["family"] == "instrument_metadata" for manifest in manifests)




def test_rotate_all_includes_previous_size_rotations_without_data_loss(tmp_path) -> None:
    import gzip
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=1)
    rows = [envelope("bybit_public_ws", "trades", "BTCUSDT", 1000 + i) for i in range(5)]
    assert len(writer.append_batch_records(rows)) == 5
    # Every append may have auto-rotated; rotate_all must return ALL old assets.
    files = writer.rotate_all()
    assert files
    restored = []
    for path in files:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            restored += [json.loads(line) for line in handle]
    assert len(restored) == 5
    assert sorted(row["exchange_ts_ms"] for row in restored) == [1000, 1001, 1002, 1003, 1004]
    assert all(path.with_name(path.name + ".manifest.json").exists() for path in files)


def test_rotate_all_includes_reconnect_shards_and_preserves_single_connection(tmp_path) -> None:
    import gzip
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    event1 = envelope("bybit_public_ws", "l2Book", "BTCUSDT", 1000)
    event2 = envelope("bybit_public_ws", "l2Book", "BTCUSDT", 1001)
    event3 = envelope("bybit_public_ws", "l2Book", "BTCUSDT", 1002)
    event1.connection_id = "conn-a"
    event2.connection_id = "conn-b"
    event3.connection_id = "conn-c"
    # append() previously bypassed epoch rotation altogether.
    assert writer.append(event1) == 1
    assert writer.append(event2) == 1
    assert writer.append(event3) == 1
    files = writer.rotate_all()
    assert len(files) == 3
    identities = []
    for path in files:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle]
        assert len(rows) == 1
        identities.append(rows[0]["connection_id"])
    assert set(identities) == {"conn-a", "conn-b", "conn-c"}
    assert len(writer.rotate_all()) == 3


def test_mix_auto_rotate_and_batch_reconnect_preserves_every_record(tmp_path):
    import gzip
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=750)
    events = [envelope("gate_public_ws", "trades", "ETH_USDT", 1000+i) for i in range(11)]
    for i, event in enumerate(events):
        event.connection_id = "first" if i < 5 else "second"
    assert len(writer.append_batch_records(events)) == len(events)
    files = writer.rotate_all()
    restored = []
    for file in files:
        with gzip.open(file, "rt", encoding="utf-8") as reader:
            restored.extend(json.loads(line) for line in reader)
    assert len(restored) == len(events)
    assert [row["exchange_ts_ms"] for row in restored] == list(range(1000, 1011))
    for file in files:
        with gzip.open(file, "rt", encoding="utf-8") as reader:
            rows = [json.loads(line) for line in reader]
        assert len({row["connection_id"] for row in rows}) == 1



def test_post_gap_native_l2_snapshot_seals_damaged_prefix_and_recovers_clean_suffix(tmp_path):
    import gzip

    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    def book(ts, seq, previous, kind="UPDATE"):
        tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.parsed_summary = {
            "prev_sequence": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        return tick
    ticks = [
        book(1000, 10, -1, "SNAPSHOT"),
        book(1001, 11, 10),
        book(1002, 15, 13),  # authenticated predecessor gap: 11 != 13.
        book(1003, 20, -1, "SNAPSHOT"),  # genuine source re-anchor.
        book(1004, 21, 20),
    ]
    assert len(writer.append_batch_records(ticks)) == 5
    shards = writer.rotate_all()
    assert len(shards) == 3
    manifests = [build_manifest_from_tick_shard(
        p, collector_version="recovery-test",
    ) for p in shards]
    assert [v["event_count"] for v in manifests] == [2, 1, 2]
    assert manifests[0]["integrity"]["gap_count"] == 0
    assert manifests[0]["replay_compatible"] is True
    assert manifests[1]["integrity"]["desync_count"] > 0
    assert manifests[1]["replay_compatible"] is False
    assert manifests[2]["integrity"]["gap_count"] == 0
    assert manifests[2]["replay_compatible"] is True
    all_rows = []
    for p in shards:
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            all_rows.extend(json.loads(line) for line in fh)
    assert [row["received_ts_ms"] for row in all_rows] == [
        1005, 1006, 1007, 1008, 1009,
    ]


def test_post_gap_no_snapshot_remains_one_bad_shard(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    a = envelope("gate_public_ws", "l2Book", "BTC_USDT", 1000)
    b = envelope("gate_public_ws", "l2Book", "BTC_USDT", 1001)
    c = envelope("gate_public_ws", "l2Book", "BTC_USDT", 1002)
    a.sequence = 10
    b.sequence = 15
    b.parsed_summary = {"first_update_id": 14}
    c.sequence = 16
    c.parsed_summary = {"first_update_id": 16}
    writer.append_batch_records([a, b, c])
    shards = writer.rotate_all()
    assert len(shards) == 1
    manifest = build_manifest_from_tick_shard(shards[0], collector_version="recovery-test")
    assert manifest["integrity"]["gap_count"] > 0
    assert manifest["integrity"]["desync_count"] > 0
    assert manifest["replay_compatible"] is False



def test_l2_gap_on_later_batch_preserves_safe_prefix_without_inventing_deltas(tmp_path):
    import gzip

    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)

    def book(ts, seq, previous, kind="UPDATE"):
        tick = envelope("gate_public_ws", "l2Book", "BTC_USDT", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.parsed_summary = {
            "first_update_id": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        return tick

    writer.append_batch_records([
        book(1000, 10, -1, "SNAPSHOT"),
        book(1001, 11, 10),
    ])
    broken = book(1002, 15, 13)
    later = book(1003, 16, 15)
    writer.append_batch_records([broken, later])
    files = writer.rotate_all()
    assert len(files) == 2
    manifests = [
        build_manifest_from_tick_shard(path, collector_version="recovery-test")
        for path in files
    ]
    assert [m["event_count"] for m in manifests] == [2, 2]
    assert manifests[0]["replay_compatible"] is True
    assert manifests[1]["replay_compatible"] is False
    assert manifests[1]["integrity"]["desync_count"] == 2
    with gzip.open(files[1], "rt", encoding="utf-8") as fh:
        bad, retained = [json.loads(line) for line in fh]
    assert bad["parsed_summary"]["sequence_gap_detected"] is True
    assert bad["parsed_summary"]["expected_prev_sequence"] == 11
    assert bad["parsed_summary"]["quality"] == "DESYNC"
    assert retained["parsed_summary"]["first_update_id"] == 15
    assert retained["parsed_summary"]["quality"] == "DESYNC"
    assert retained["parsed_summary"]["sequence_gap_detected"] is True
    assert bad["raw_sha256"] == broken.as_record(written_ts_ms=0)["raw_sha256"]
    assert broken.raw_payload == {"ts": 1002, "instrument": "BTC_USDT"}


def test_failed_l2_write_does_not_advance_sequence_and_requires_snapshot(
    tmp_path, monkeypatch
):
    import gzip

    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)

    def book(ts, seq, previous, kind="UPDATE"):
        tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.parsed_summary = {
            "prev_sequence": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        tick.raw_payload = {"ts": ts, "seqId": seq, "prevSeqId": previous}
        return tick

    writer.append_batch_records([book(1000, 10, -1, "SNAPSHOT")])
    original = TickDatasetWriter.append_batch_records

    def fail_before_persist(_self, _events):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(TickDatasetWriter, "append_batch_records", fail_before_persist)
    try:
        writer.append_batch_records([book(1001, 11, 10)])
    except OSError:
        pass
    else:
        raise AssertionError("the injected write failure must surface")
    monkeypatch.setattr(TickDatasetWriter, "append_batch_records", original)

    writer.append_batch_records([book(1002, 12, 11)])
    shards = writer.rotate_all()
    with gzip.open(shards[-1], "rt", encoding="utf-8") as handle:
        record = json.loads(handle.readlines()[-1])
    assert record["parsed_summary"]["quality"] == "DESYNC"
    assert record["parsed_summary"]["sequence_gap_detected"] is True


def test_partial_l2_batch_write_keeps_data_but_taints_the_following_suffix(
    tmp_path, monkeypatch
):
    import gzip

    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)

    def book(ts, seq, previous, kind="UPDATE"):
        tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.parsed_summary = {
            "prev_sequence": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        tick.raw_payload = {"ts": ts, "seqId": seq, "prevSeqId": previous}
        return tick

    writer.append_batch_records([book(1000, 10, -1, "SNAPSHOT")])
    original = TickDatasetWriter.append_batch_records

    def persist_prefix_then_fail(self, events):
        first = next(iter(events))
        original(self, [first])
        raise OSError("simulated failure after a durable prefix")

    monkeypatch.setattr(
        TickDatasetWriter, "append_batch_records", persist_prefix_then_fail
    )
    try:
        writer.append_batch_records([book(1001, 11, 10), book(1002, 12, 11)])
    except OSError:
        pass
    else:
        raise AssertionError("the injected partial write must surface")
    monkeypatch.setattr(TickDatasetWriter, "append_batch_records", original)

    writer.append_batch_records([book(1003, 13, 12)])
    shards = writer.rotate_all()
    rows = []
    for shard in shards:
        with gzip.open(shard, "rt", encoding="utf-8") as handle:
            rows.extend(json.loads(line) for line in handle)
    assert [row["sequence"] for row in rows] == [10, 11, 13]
    assert rows[-1]["parsed_summary"]["quality"] == "DESYNC"
    assert rows[-1]["parsed_summary"]["desync_reason"] == "PREDECESSOR_MISMATCH"
    assert rows[-1]["parsed_summary"]["expected_prev_sequence"] == 10


def test_first_l2_delta_without_a_proven_snapshot_is_not_replayable(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", 1000)
    tick.sequence = 10
    tick.parsed_summary = {"prev_sequence": 9}
    writer.append_batch_records([tick])
    shard = writer.rotate_all()[0]
    manifest = build_manifest_from_tick_shard(shard, collector_version="recovery-test")
    assert manifest["replay_compatible"] is False
    assert manifest["integrity"]["desync_count"] > 0


def test_snapshot_like_name_does_not_clear_l2_gap(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)

    def book(ts, seq, previous, kind="UPDATE"):
        tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.parsed_summary = {
            "prev_sequence": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        tick.raw_payload = {"ts": ts, "seqId": seq, "prevSeqId": previous}
        return tick

    writer.append_batch_records([
        book(1000, 10, -1, "SNAPSHOT"),
        book(1001, 11, 10),
        book(1002, 15, 14),
        book(1003, 20, 19, "NOT_SNAPSHOT"),
        book(1004, 30, -1, "SNAPSHOT"),
        book(1005, 31, 30),
    ])
    shards = writer.rotate_all()
    assert len(shards) == 3
    middle = build_manifest_from_tick_shard(shards[1], collector_version="recovery-test")
    assert middle["replay_compatible"] is False
    import gzip

    with gzip.open(shards[1], "rt", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle]
    assert all(row["parsed_summary"]["quality"] == "DESYNC" for row in rows)


def test_malformed_native_predecessor_is_fail_closed(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)

    def book(ts, seq, previous, kind="UPDATE"):
        tick = envelope("bitget_public_ws", "l2Book", "BTCUSDT", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.parsed_summary = {
            "prev_sequence": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        tick.raw_payload = {"ts": ts, "seq": seq, "pseq": previous}
        return tick

    writer.append_batch_records([
        book(1000, 10, -1, "SNAPSHOT"),
        book(1001, 11, "10"),
    ])
    shards = writer.rotate_all()
    assert len(shards) == 2
    bad = build_manifest_from_tick_shard(shards[-1], collector_version="recovery-test")
    assert bad["replay_compatible"] is False


def test_exact_l2_retransmission_is_deduplicated_but_conflict_is_desync(tmp_path):
    import gzip

    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)

    def book(ts, seq, previous, price, kind="UPDATE"):
        tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.parsed_summary = {
            "prev_sequence": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        tick.raw_payload = {"seqId": seq, "prevSeqId": previous, "bid": price}
        return tick

    snapshot = book(1000, 10, -1, "100", "SNAPSHOT")
    first = book(1001, 11, 10, "101")
    duplicate = book(1002, 11, 10, "101")
    conflict = book(1003, 11, 10, "102")
    assert len(writer.append_batch_records([snapshot, first])) == 2
    assert writer.append_batch_records([duplicate]) == []
    assert len(writer.append_batch_records([conflict])) == 1
    shards = writer.rotate_all()
    rows = []
    for shard in shards:
        with gzip.open(shard, "rt", encoding="utf-8") as handle:
            rows.extend(json.loads(line) for line in handle)
    assert len(rows) == 3
    assert rows[-1]["parsed_summary"]["quality"] == "DESYNC"
    assert rows[-1]["parsed_summary"]["sequence_conflict"] is True


def test_structured_partition_stats_do_not_collide_on_separator(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    writer.append_batch_records([
        envelope("a|b", "c", "instrument", 1000),
        envelope("a", "b|c", "instrument", 1001),
    ])
    stats = writer.stats()
    assert stats["partition_count"] == 2
    assert len(stats["partitions"]) == 2


def test_windows_case_alias_partition_is_rejected_before_open(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    writer.append(envelope("xyz", "l2Book", "BTCUSDT", 1000))
    try:
        writer.append(envelope("XYZ", "l2Book", "BTCUSDT", 1001))
    except ValueError as exc:
        assert "partition path collision" in str(exc)
    else:
        raise AssertionError("case-equivalent Windows paths must not be shared")


def test_sanitized_whitespace_identifiers_remain_distinct(tmp_path):
    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    writer.append(envelope("xyz", "l2Book", "BTCUSDT", 1000))
    writer.append(envelope(" xyz ", "l2Book", "BTCUSDT", 1001))
    assert writer.stats()["partition_count"] == 2


def test_process_restart_requires_a_new_l2_snapshot(tmp_path):
    import gzip

    first = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    snapshot = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", 1000)
    snapshot.event_kind = "SNAPSHOT"
    snapshot.sequence = 10
    snapshot.parsed_summary = {
        "depth_curve_replay_ready": True,
        "bid_levels": 1,
        "ask_levels": 1,
    }
    first.append_batch_records([snapshot])
    first.rotate_all()

    resumed = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)
    delta = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", 1001)
    delta.sequence = 11
    delta.parsed_summary = {"prev_sequence": 10}
    resumed.append_batch_records([delta])
    shards = resumed.rotate_all()
    with gzip.open(shards[-1], "rt", encoding="utf-8") as handle:
        row = json.loads(handle.readline())
    assert row["parsed_summary"]["quality"] == "DESYNC"


def test_partitioned_writer_reads_a_new_partition_directory_ahead_in_background(tmp_path, monkeypatch) -> None:
    """11/12/2026 23:30 — mesuré : au démarrage, chaque partition relit une première fois son dossier de morceaux
    hors cache (~0,5 s pour 15 000 fichiers) ; ~1 000 partitions = ~9 min de ticks des places natives jetés à
    chaque relance. Le dossier d'une nouvelle partition est lu d'avance, en tâche de fond, pour le cache du
    système ; cette lecture ne touche à aucun état de l'écrivain."""
    import threading

    import hl_observer.collection.partitioned_tick_dataset as module

    writer = PartitionedTickDatasetWriter(tmp_path / "ticks")
    premier = envelope("bybit_public_ws", "bbo", "BTCUSDT", 1)
    attendu = writer._partition_directory(premier) / "shards"
    vu_en_fond = threading.Event()

    def lire(dossier) -> None:
        if dossier == attendu and threading.current_thread() is not threading.main_thread():
            vu_en_fond.set()

    monkeypatch.setattr(module, "_lire_le_dossier", lire)
    writer.append_batch([premier, envelope("bybit_public_ws", "bbo", "BTCUSDT", 2)])

    assert vu_en_fond.wait(10)
    assert writer._writer(premier).shards_directory == attendu


def test_reading_ahead_never_fails_on_a_missing_directory(tmp_path) -> None:
    import hl_observer.collection.partitioned_tick_dataset as module

    module._lire_le_dossier(tmp_path / "absent" / "shards")


def test_native_l2_snapshot_kept_as_canonical_text_is_still_a_valid_anchor(tmp_path):
    """12/12/2026 : le collecteur natif met le contenu brut en TEXTE JSON canonique avant sa file
    (``_prepare_queue_envelope``). La regle exigeait un dictionnaire : depuis le 11/12, aucun instantane natif n'etait
    valide, TOUS les carnets natifs etaient marques DESYNC et chaque instantane relancait une rotation."""
    from hl_observer.collection.tick_dataset import _raw_text

    writer = PartitionedTickDatasetWriter(tmp_path, rotate_bytes=10_000_000)

    def book(ts, seq, previous, kind="UPDATE"):
        tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", ts)
        tick.event_kind = kind
        tick.sequence = seq
        tick.raw_payload = _raw_text({"action": kind.lower(), "data": [{"seqId": seq, "ts": ts}]})
        tick.parsed_summary = {
            "prev_sequence": previous,
            "depth_curve_replay_ready": True,
            "bid_levels": 1,
            "ask_levels": 1,
        }
        return tick

    rows = writer.append_batch_records([book(1000, 10, -1, "SNAPSHOT"), book(1001, 11, 10), book(1002, 12, 11)])
    assert [row["parsed_summary"].get("quality") for row in rows] == [None, None, None]
    assert len(writer.rotate_all()) == 1


def test_native_l2_snapshot_text_must_be_a_non_empty_json_object():
    for texte, attendu in (("", False), ("{}", False), ("[]", False), ("[1]", False), ("pas du json", False),
                           (b"{}", False), ('{"a":1}', True), (b'{"a":1}', True)):
        tick = envelope("okx_public_ws", "l2Book", "BTC-USDT-SWAP", 1000)
        tick.event_kind = "SNAPSHOT"
        tick.sequence = 10
        tick.raw_payload = texte
        tick.parsed_summary = {"depth_curve_replay_ready": True, "bid_levels": 1, "ask_levels": 1}
        assert PartitionedTickDatasetWriter._valid_native_snapshot(tick) is attendu, texte
