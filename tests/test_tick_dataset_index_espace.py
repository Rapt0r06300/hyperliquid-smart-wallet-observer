"""19/12/2026 — l'index d'une partition active n'est plus réécrit plus d'une fois par délai minimal.

Mesure en direct (Bitget, 19/12 20:15) : 1 605 lignes/s sur 330 partitions, index de 808 Ko en médiane (273 Mo en
tout), réécrit en entier toutes les 128 lignes : ≥ 3,5 Mo/s d'index en plus de 4,25 Mo/s de données, sur un disque
déjà engorgé ; Bitget est le collecteur qui jette le plus de ticks. Le BBO a été corrigé le 12/12 (index toutes les
30 s au plus) mais pas le collecteur natif.

Ce que ce délai NE change pas : chaque lot de données reste forcé sur le disque ; une fermeture de morceau réécrit
toujours l'index tout de suite (la liste des morceaux, seule chose que lisent rejeu, vérificateur et envoi, reste
exacte) ; une partition calme garde la règle des ``flush_every`` lignes.
"""
from __future__ import annotations

import json
from pathlib import Path

from hl_observer.collection.partitioned_tick_dataset import PartitionedTickDatasetWriter
from hl_observer.collection.tick_dataset import TickDatasetWriter, TickEnvelope
from hl_observer.realtime.feed_quality import FeedEventKind


def _enveloppe(i: int, instrument: str = "BTC") -> TickEnvelope:
    return TickEnvelope(
        source_id="bitget_public_ws",
        channel="bbo",
        instrument=instrument,
        event_kind=FeedEventKind.SNAPSHOT,
        raw_payload={"i": i, "p": "100.5"},
        exchange_ts_ms=1_000 + i,
        received_ts_ms=2_000 + i,
    )


def _compte_dans_l_index(writer: TickDatasetWriter) -> int:
    return int(json.loads(writer.manifest_path.read_text(encoding="utf-8"))["records_written"])


def test_l_index_d_une_partition_active_attend_le_delai_minimal(tmp_path: Path) -> None:
    writer = TickDatasetWriter(tmp_path, flush_every=2, manifest_min_interval_s=30.0)
    writer.append_batch([_enveloppe(0), _enveloppe(1)])
    assert _compte_dans_l_index(writer) == 2                      # première écriture : tout de suite
    writer.append_batch([_enveloppe(2), _enveloppe(3)])
    writer.append_batch([_enveloppe(4), _enveloppe(5)])
    assert _compte_dans_l_index(writer) == 2                      # 4 lignes de plus, mais < 30 s : pas réécrit
    writer._last_manifest_write_ns -= 31 * 1_000_000_000          # 31 s plus tard
    writer.append_batch([_enveloppe(6)])
    assert _compte_dans_l_index(writer) == 7                      # le retard est rattrapé d'un coup


def test_une_partition_calme_garde_la_regle_des_lignes(tmp_path: Path) -> None:
    writer = TickDatasetWriter(tmp_path, flush_every=2, manifest_min_interval_s=30.0)
    writer.append_batch([_enveloppe(0), _enveloppe(1)])
    writer._last_manifest_write_ns -= 31 * 1_000_000_000
    writer.append_batch([_enveloppe(2)])
    assert _compte_dans_l_index(writer) == 2                      # 1 ligne < flush_every : pas d'écriture forcée
    writer.append_batch([_enveloppe(3)])
    assert _compte_dans_l_index(writer) == 4


def test_une_fermeture_de_morceau_reecrit_l_index_tout_de_suite(tmp_path: Path) -> None:
    writer = TickDatasetWriter(tmp_path, flush_every=2, manifest_min_interval_s=30.0, rotate_bytes=1)
    writer.append_batch([_enveloppe(0), _enveloppe(1)])           # dépasse 1 octet : fermeture immédiate
    writer.append_batch([_enveloppe(2), _enveloppe(3)])           # seconde fermeture, < 30 s après la première
    index = json.loads(writer.manifest_path.read_text(encoding="utf-8"))
    assert len(index["immutable_shards"]) == 2 and index["records_written"] == 4


def test_sans_delai_minimal_rien_ne_change(tmp_path: Path) -> None:
    writer = TickDatasetWriter(tmp_path, flush_every=2)
    writer.append_batch([_enveloppe(0), _enveloppe(1)])
    writer.append_batch([_enveloppe(2), _enveloppe(3)])
    assert _compte_dans_l_index(writer) == 4


def test_le_writer_partitionne_transmet_le_delai_minimal(tmp_path: Path) -> None:
    dataset = PartitionedTickDatasetWriter(tmp_path, flush_every=2, manifest_min_interval_s=30.0)
    dataset.append_batch([_enveloppe(0), _enveloppe(1)])
    (writer,) = dataset._writers.values()
    assert writer.manifest_min_interval_s == 30.0
    dataset.append_batch([_enveloppe(2), _enveloppe(3)])
    assert _compte_dans_l_index(writer) == 2


def test_le_collecteur_natif_espace_ses_index_comme_le_bbo() -> None:
    texte = Path("tools/collecter_native_venues.py").read_text(encoding="utf-8")
    assert "INTERVALLE_MIN_INDEX_S = 30.0" in texte
    assert "manifest_min_interval_s=INTERVALLE_MIN_INDEX_S" in texte
