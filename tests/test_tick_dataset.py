from __future__ import annotations

import hashlib
import json

import hl_observer.collection.tick_dataset as tick_dataset_module
from hl_observer.collection.tick_dataset import (
    SCHEMA_VERSION,
    TickDatasetWriter,
    TickEnvelope,
)
from hl_observer.realtime.feed_quality import FeedEventKind


def test_tick_dataset_preserves_raw_payload_three_clocks_and_provenance(tmp_path) -> None:
    writer = TickDatasetWriter(tmp_path / "ticks", rotate_bytes=1_000_000)
    raw = '{"channel":"bbo","data":{"coin":"BTC"}}'
    writer.append(
        TickEnvelope(
            source_id="hyperliquid_mainnet_readonly",
            channel="bbo",
            instrument="BTC",
            event_kind=FeedEventKind.SNAPSHOT,
            raw_payload=raw,
            exchange_ts_ms=1_000,
            received_ts_ms=1_012,
            written_ts_ms=1_020,
            local_monotonic_ns=123_456,
            connection_id="hl-1",
            sequence=7,
            reconnect_count=2,
            gap_count=1,
            provenance={
                "url": "wss://api.hyperliquid.xyz/ws",
                "network": "mainnet",
                "access": "read_only",
            },
            parsed_summary={"best_bid": 100, "best_ask": 101},
            venue="hyperliquid",
            matching_engine_ts_ms=999,
            server_ts_ms=1_001,
            clock_probe_rtt_ms=12.5,
            observed_clock_offset_ms=-3.25,
            clock_offset_uncertainty_ms=6.25,
        )
    )
    [record] = list(writer.iter_records())
    assert record["schema_version"] == SCHEMA_VERSION
    assert record["raw_payload"] == raw
    assert record["raw_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    assert record["exchange_ts_ms"] == 1_000
    assert record["received_ts_ms"] == 1_012
    assert record["written_ts_ms"] == 1_020
    assert record["local_monotonic_ns"] == 123_456
    assert record["recv_wall_ts_ms"] == 1_012
    assert record["write_wall_ts_ms"] == 1_020
    assert record["recv_mono_ns"] == 123_456
    assert record["event_kind"] == "SNAPSHOT"
    assert record["venue"] == "hyperliquid"
    assert record["matching_engine_ts_ms"] == 999
    assert record["server_ts_ms"] == 1_001
    assert record["clock_probe_rtt_ms"] == 12.5
    assert record["observed_clock_offset_ms"] == -3.25
    assert record["clock_offset_uncertainty_ms"] == 6.25
    assert record["provenance"]["access"] == "read_only"
    assert record["real_execution"] is False


def test_tick_dataset_rotation_is_replayable_and_keeps_all_records(tmp_path) -> None:
    writer = TickDatasetWriter(tmp_path / "ticks", rotate_bytes=1)
    for index in range(3):
        writer.append(
            TickEnvelope(
                source_id="hyperliquid_mainnet_readonly",
                channel="trades",
                instrument="ETH",
                event_kind=FeedEventKind.EVENT,
                raw_payload={"tid": index, "px": str(100 + index)},
                exchange_ts_ms=1_000 + index,
                received_ts_ms=1_010 + index,
            )
        )

    records = list(writer.iter_records())
    assert [record["parsed_summary"] for record in records] == [{}, {}, {}]
    assert [record["exchange_ts_ms"] for record in records] == [1_000, 1_001, 1_002]
    shards = list((tmp_path / "ticks" / "shards").glob("*.jsonl.gz"))
    assert len(shards) == 3
    assert writer.manifest_path.exists()
    sidecars = list((tmp_path / "ticks" / "shards").glob("*.jsonl.gz.manifest.json"))
    assert len(sidecars) == 3
    metadata = json.loads(sidecars[0].read_text(encoding="utf-8"))
    data_path = sidecars[0].with_name(metadata["file_name"])
    assert metadata["sha256"] == hashlib.sha256(data_path.read_bytes()).hexdigest()
    assert metadata["event_count"] == 1
    assert metadata["bytes"] == data_path.stat().st_size


def test_tick_dataset_retries_transient_manifest_replace_lock(tmp_path, monkeypatch) -> None:
    writer = TickDatasetWriter(tmp_path / "ticks", rotate_bytes=1_000_000)
    real_replace = tick_dataset_module.os.replace
    attempts = 0

    def replace_with_one_transient_lock(source, destination):
        nonlocal attempts
        if str(destination) == str(writer.manifest_path) and attempts == 0:
            attempts += 1
            raise PermissionError(13, "temporary Windows sharing violation")
        return real_replace(source, destination)

    monkeypatch.setattr(tick_dataset_module.os, "replace", replace_with_one_transient_lock)

    writer.append(
        TickEnvelope(
            source_id="gate_public_ws",
            channel="bbo",
            instrument="ARK_USDT",
            event_kind=FeedEventKind.EVENT,
            raw_payload={"bid": "1", "ask": "2"},
            exchange_ts_ms=1_000,
            received_ts_ms=1_001,
        )
    )

    assert attempts == 1
    assert writer.manifest_path.exists()
    assert len(list(writer.iter_records())) == 1


def test_tick_dataset_manifest_interval_throttles_and_refreshes(tmp_path, monkeypatch) -> None:
    clock = [10_000_000_000]
    monkeypatch.setattr(tick_dataset_module.time, "monotonic_ns", lambda: clock[0])
    writer = TickDatasetWriter(
        tmp_path / "ticks",
        rotate_bytes=1_000_000,
        flush_every=100_000,
        manifest_interval_s=5.0,
    )

    def event(index: int) -> TickEnvelope:
        return TickEnvelope(
            source_id="gate_public_ws",
            channel="trades",
            instrument="BTC_USDT",
            event_kind=FeedEventKind.EVENT,
            raw_payload={"trade_id": index},
            exchange_ts_ms=1_000 + index,
            received_ts_ms=1_010 + index,
            written_ts_ms=1_020 + index,
        )

    writer.append_batch([event(0), event(1)])
    first = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert first["current_records"] == 2

    clock[0] += 4_000_000_000
    writer.append_batch([event(2), event(3)])
    still_first = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert still_first["current_records"] == 2
    assert len(list(writer.iter_records())) == 4

    clock[0] += 1_000_000_000
    writer.append_batch([event(4), event(5)])
    refreshed = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert refreshed["current_records"] == 6
    assert refreshed["manifest_interval_s"] == 5.0
    assert len(list(writer.iter_records())) == 6


def test_tick_dataset_flush_every_uses_accumulated_records_not_modulo(tmp_path) -> None:
    writer = TickDatasetWriter(
        tmp_path / "ticks",
        rotate_bytes=1_000_000,
        flush_every=4,
    )
    events = [
        TickEnvelope(
            source_id="gate_public_ws",
            channel="trades",
            instrument="BTC_USDT",
            event_kind=FeedEventKind.EVENT,
            raw_payload={"trade_id": index},
            exchange_ts_ms=1_000 + index,
            received_ts_ms=1_010 + index,
        )
        for index in range(6)
    ]

    writer.append_batch(events[:3])
    assert not writer.manifest_path.exists()
    writer.append_batch(events[3:])

    assert writer.manifest_path.exists()
    assert len(list(writer.iter_records())) == 6


def _event_cache(index: int) -> TickEnvelope:
    return TickEnvelope(
        source_id="bybit_public_ws",
        channel="bbo",
        instrument="0GUSDT",
        event_kind=FeedEventKind.EVENT,
        raw_payload={"seq": index},
        exchange_ts_ms=1_000 + index,
        received_ts_ms=1_010 + index,
    )


def _vieillir_dossier(path, secondes: int = 3_600) -> None:
    """Met l'heure de modification du dossier une heure en arrière (dossier « au repos »)."""
    import os
    import time

    ancien = time.time_ns() - secondes * 1_000_000_000
    os.utime(path, ns=(ancien, ancien))


def test_tick_dataset_manifest_does_not_relist_an_unchanged_shards_directory(tmp_path, monkeypatch) -> None:
    """11/12/2026 — mesuré : un dossier de morceaux de 17 132 fichiers coûte ~140 ms à relire, et chaque
    manifeste le relisait deux fois (249 partitions BBO = 15 s toutes les 5 s) : la file débordait, 72 %
    des ticks BBO et 97 % des ticks des places natives étaient jetés. Un dossier qui n'a pas changé ne se
    relit plus."""
    import pathlib

    writer = TickDatasetWriter(tmp_path / "ticks", stream_name="ticks", rotate_bytes=1_000_000, flush_every=1)
    writer.append(_event_cache(0))
    writer.rotate()
    _vieillir_dossier(writer.shards_directory)
    writer.append(_event_cache(1))                          # une relecture permise : le dossier vient d'être vu au repos

    lectures = []
    vrai_glob = pathlib.Path.glob

    def glob_compte(self, pattern, *args, **kwargs):
        if pathlib.Path(self).name == "shards":
            lectures.append(pattern)
        return vrai_glob(self, pattern, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "glob", glob_compte)
    for index in range(2, 7):
        writer.append(_event_cache(index))

    assert lectures == []
    manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert manifeste["current_records"] == 6
    assert manifeste["immutable_shards"] == [
        p.name for p in sorted(writer.shards_directory.glob("ticks.*.jsonl.gz"))
    ]
    assert len(manifeste["immutable_shards"]) == 1


def test_tick_dataset_manifest_sees_shards_added_or_removed_by_another_hand(tmp_path) -> None:
    """Le manifeste reste exactement celui d'avant : un morceau posé ou retiré par un autre outil y apparaît
    ou en disparaît dès le manifeste suivant (le dossier a changé, il est relu)."""
    writer = TickDatasetWriter(tmp_path / "ticks", stream_name="ticks", rotate_bytes=1_000_000, flush_every=1)
    writer.append(_event_cache(0))
    premier = writer.rotate()
    _vieillir_dossier(writer.shards_directory)
    writer.append(_event_cache(1))

    etranger = writer.shards_directory / "ticks.5-6.7.jsonl.gz"
    etranger.write_bytes(b"")
    (writer.shards_directory / (etranger.name + ".manifest.json")).write_text("{}", encoding="utf-8")
    writer.append(_event_cache(2))
    manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert manifeste["immutable_shards"] == sorted([premier.name, etranger.name])
    assert manifeste["immutable_shard_manifests"] == sorted(
        [premier.name + ".manifest.json", etranger.name + ".manifest.json"]
    )

    _vieillir_dossier(writer.shards_directory, secondes=1_800)
    writer.append(_event_cache(3))
    (writer.shards_directory / (etranger.name + ".manifest.json")).unlink()
    etranger.unlink()
    writer.append(_event_cache(4))
    manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert manifeste["immutable_shards"] == [premier.name]
    assert manifeste["immutable_shard_manifests"] == [premier.name + ".manifest.json"]


def test_tick_dataset_manifest_lists_its_own_new_shard_right_after_rotation(tmp_path) -> None:
    writer = TickDatasetWriter(tmp_path / "ticks", stream_name="ticks", rotate_bytes=1_000_000, flush_every=1)
    writer.append(_event_cache(0))
    premier = writer.rotate()
    _vieillir_dossier(writer.shards_directory)
    writer.append(_event_cache(1))
    second = writer.rotate()

    manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert manifeste["immutable_shards"] == sorted([premier.name, second.name])
    assert manifeste["shards_written"] == 2


def test_tick_dataset_rotation_adds_its_shard_without_relisting_the_directory(tmp_path, monkeypatch) -> None:
    """11/12/2026 — mesuré en direct : un lot de 3 532 ticks des places natives bloqué 126 s. À chaque
    changement de connexion, chaque partition ferme son morceau puis relisait tout son dossier, souvent
    hors cache (~0,5 s pour 15 000 fichiers). La fermeture ajoute désormais ses deux noms à la liste
    connue ; le manifeste reste identique à une relecture complète."""
    import pathlib

    writer = TickDatasetWriter(tmp_path / "ticks", stream_name="ticks", rotate_bytes=1_000_000, flush_every=1)
    writer.append(_event_cache(0))
    writer.rotate()
    _vieillir_dossier(writer.shards_directory)
    writer.append(_event_cache(1))                          # liste connue, dossier au repos

    lectures = []
    vrai_glob = pathlib.Path.glob

    def glob_compte(self, pattern, *args, **kwargs):
        if pathlib.Path(self).name == "shards":
            lectures.append(pattern)
        return vrai_glob(self, pattern, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "glob", glob_compte)
    for index in range(2, 6):
        writer.append(_event_cache(index))
        writer.rotate()
    writer.append(_event_cache(6))

    assert lectures == []
    manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert manifeste["immutable_shards"] == [
        p.name for p in sorted(vrai_glob(writer.shards_directory, "ticks.*.jsonl.gz"))
    ]
    assert manifeste["immutable_shard_manifests"] == [
        p.name for p in sorted(vrai_glob(writer.shards_directory, "ticks.*.jsonl.gz.manifest.json"))
    ]
    assert len(manifeste["immutable_shards"]) == 5
    assert manifeste["shards_written"] == 5


def test_tick_dataset_quiet_partition_lists_its_directory_once_across_rotations(tmp_path, monkeypatch) -> None:
    """11/12/2026 22:27 — mesuré en direct : toutes les 5 min (renouvellement des connexions), un lot des places
    natives restait bloqué 37 à 51 s. Une partition calme n'atteint jamais 128 ticks entre deux fermetures : sa
    liste n'était jamais gardée (relue juste après sa propre fermeture, donc « pas au repos ») et CHAQUE fermeture
    relisait tout le dossier. La fermeture lit désormais le dossier au repos AVANT de poser ses fichiers."""
    import pathlib

    writer = TickDatasetWriter(tmp_path / "ticks", stream_name="ticks", rotate_bytes=1_000_000, flush_every=100_000)
    writer.append(_event_cache(0))
    writer.rotate()
    _vieillir_dossier(writer.shards_directory)              # cinq minutes plus tard : le dossier est au repos

    lectures = []
    vrai_glob = pathlib.Path.glob
    vrai_scandir = tick_dataset_module.os.scandir

    def scandir_compte(chemin, *args, **kwargs):
        # 12/12/2026 : une relecture complète = UNE lecture du dossier (os.scandir), plus deux glob.
        if pathlib.Path(chemin).name == "shards":
            lectures.append(chemin)
        return vrai_scandir(chemin, *args, **kwargs)

    monkeypatch.setattr(tick_dataset_module.os, "scandir", scandir_compte)
    for index in range(1, 5):
        writer.append(_event_cache(index))
        writer.rotate()

    assert len(lectures) == 1                               # une seule relecture complète, en une passe
    manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert manifeste["immutable_shards"] == [
        p.name for p in sorted(vrai_glob(writer.shards_directory, "ticks.*.jsonl.gz"))
    ]
    assert manifeste["immutable_shard_manifests"] == [
        p.name for p in sorted(vrai_glob(writer.shards_directory, "ticks.*.jsonl.gz.manifest.json"))
    ]
    assert len(manifeste["immutable_shards"]) == 5


def test_tick_dataset_shard_list_memory_stays_small(tmp_path) -> None:
    """11/12/2026 22:56 — mesuré : les listes gardées en mémoire (~235 octets par morceau, deux listes de noms)
    ont fait passer le collecteur des places natives de 281 Mo à 1 057 Mo (~1 000 partitions de ~10 000
    morceaux). Les listes restent identiques ; elles sont gardées compactes (≤ 60 octets par morceau)."""
    import gc
    import os
    import tracemalloc

    writer = TickDatasetWriter(tmp_path / "ticks", stream_name="ticks", rotate_bytes=1_000_000, flush_every=100_000)
    writer.shards_directory.mkdir(parents=True, exist_ok=True)
    nombre = 1_500
    for rang in range(nombre):
        debut = 1_797_000_000_000 + rang * 300_000
        nom = f"ticks.{debut}-{debut + 299_731}.{(debut + 300_123) * 1_000_000 + rang * 7}.jsonl.gz"
        (writer.shards_directory / nom).write_bytes(b"")
        (writer.shards_directory / f"{nom}.manifest.json").write_bytes(b"")
    _vieillir_dossier(writer.shards_directory)

    gc.collect()
    tracemalloc.start()
    writer._write_manifest()
    gc.collect()
    garde, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    attendus = sorted(os.listdir(writer.shards_directory))
    assert manifeste["immutable_shards"] == [nom for nom in attendus if nom.endswith(".jsonl.gz")]
    assert manifeste["immutable_shard_manifests"] == [nom for nom in attendus if nom.endswith(".manifest.json")]
    assert garde <= 60 * nombre


def test_tick_dataset_compact_lists_keep_unpaired_names_exactly(tmp_path) -> None:
    """Un manifeste sans morceau (ou l'inverse), posé par une autre main, reste listé tel quel."""
    writer = TickDatasetWriter(tmp_path / "ticks", stream_name="ticks", rotate_bytes=1_000_000, flush_every=100_000)
    writer.shards_directory.mkdir(parents=True, exist_ok=True)
    for nom in ("ticks.1-2.3.jsonl.gz", "ticks.4-5.6.jsonl.gz"):
        (writer.shards_directory / nom).write_bytes(b"")
    (writer.shards_directory / "ticks.1-2.3.jsonl.gz.manifest.json").write_bytes(b"")
    (writer.shards_directory / "ticks.7-8.9.jsonl.gz.manifest.json").write_bytes(b"")
    _vieillir_dossier(writer.shards_directory)

    for _ in range(2):                                      # relecture, puis liste gardée en mémoire
        writer._write_manifest()
        manifeste = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
        assert manifeste["immutable_shards"] == ["ticks.1-2.3.jsonl.gz", "ticks.4-5.6.jsonl.gz"]
        assert manifeste["immutable_shard_manifests"] == [
            "ticks.1-2.3.jsonl.gz.manifest.json",
            "ticks.7-8.9.jsonl.gz.manifest.json",
        ]
