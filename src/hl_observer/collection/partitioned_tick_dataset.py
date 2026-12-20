"""Partition replay evidence by source/channel/instrument without changing TickEnvelope."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import queue
import re
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

from hl_observer.collection.tick_dataset import TickDatasetWriter, TickEnvelope
from hl_observer.ops.echec_silencieux import noter as _noter_echec

#: 11/12/2026 — lecture d'avance des dossiers de morceaux (voir _prechauffer_le_dossier).
_FILS_DE_PRECHAUFFAGE = 4
_file_de_prechauffage: queue.SimpleQueue[Path] | None = None
_verrou_de_prechauffage = threading.Lock()

#: 12/12/2026 - partitions forcees sur le disque en meme temps a la fin d'un lot. Mesure du 12/12 12:44 sur ce
#: disque, 300 partitions : 1,1 a 2,6 s une par une, 0,4 a 0,5 s a 8. Le lot ne rend la main qu'apres le dernier.
#: 12/12 17:35 - enfant Bitget : ecrivain occupe 86 %, dont 55 % a attendre ces forcages ; disque charge, 250
#: forcages = 354 ms en mediane a 8, 91 ms a 32, 70 ms a 64 (128 : pire cas degrade). Meme garantie.
FSYNC_PARALLELES = 64


def _en_parallele(travaux: list[Any]) -> list[Any]:
    """Lance des travaux independants (une partition chacun) a FSYNC_PARALLELES a la fois ; rend leurs resultats
    dans l'ordre des travaux, apres le dernier, et fait remonter la premiere erreur."""
    if len(travaux) == 1:
        return [travaux[0]()]
    if not travaux:
        return []
    with ThreadPoolExecutor(max_workers=min(FSYNC_PARALLELES, len(travaux)), thread_name_prefix="lot") as pool:
        taches = [pool.submit(travail) for travail in travaux]
    return [tache.result() for tache in taches]


def _lire_le_dossier(dossier: Path) -> None:
    try:
        with os.scandir(dossier) as entrees:
            for _ in entrees:
                pass
    except OSError as exc:
        # 13/12/2026 : même effet (la lecture d'avance n'est qu'un confort), mais l'échec est COMPTÉ (cliquet).
        _noter_echec("collection/partitioned_tick_dataset.py:prechauffage", exc)


def _prechauffer_en_fond(file: queue.SimpleQueue[Path]) -> None:
    while True:
        dossier = file.get()
        # Une lecture d'avance ratée ne coûte qu'une relecture plus lente.
        with contextlib.suppress(Exception):
            _lire_le_dossier(dossier)


def _prechauffer_le_dossier(dossier: Path) -> None:
    """11/12/2026 23:30 — lit d'avance, en tâche de fond, le dossier de morceaux d'une nouvelle partition.

    Mesuré : au démarrage, chaque partition relit une première fois son dossier hors cache (~0,5 s pour
    15 000 fichiers) ; ~1 000 partitions = ~9 min de ticks des places natives jetés à chaque relance. Cette
    lecture ne sert qu'à remplir le cache du système : elle ne touche à aucun état de l'écrivain, et ses fils
    (démons, partagés par tout le processus) ne retiennent jamais l'arrêt.
    """
    global _file_de_prechauffage
    with _verrou_de_prechauffage:
        if _file_de_prechauffage is None:
            _file_de_prechauffage = queue.SimpleQueue()
            for rang in range(_FILS_DE_PRECHAUFFAGE):
                threading.Thread(
                    target=_prechauffer_en_fond,
                    args=(_file_de_prechauffage,),
                    name=f"prechauffage-morceaux-{rang}",
                    daemon=True,
                ).start()
        file = _file_de_prechauffage
    file.put(dossier)

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_NATIVE_L2_SOURCES = frozenset(
    {"bybit_public_ws", "okx_public_ws", "gate_public_ws", "bitget_public_ws"}
)
_PREDECESSOR_FIELDS = {
    "okx_public_ws": "prev_sequence",
    "bitget_public_ws": "prev_sequence",
    "gate_public_ws": "first_update_id",
}


def _component(value: object) -> str:
    raw_value = str(value or "")
    raw = raw_value.strip()
    if not raw:
        return "unknown"
    clean = _SAFE.sub("_", raw).strip("._") or "unknown"
    if clean == raw_value:
        return clean
    # Lossy sanitisation must never alias two real exchange identifiers onto the
    # same on-disk partition (for example multiple Unicode Bitget symbols -> USDT).
    suffix = hashlib.sha256(raw_value.encode("utf-8")).hexdigest()[:12]
    return f"{clean}-{suffix}"


class PartitionedTickDatasetWriter:
    """Write immutable tick shards in replay-selectable partitions.

    One partition owns exactly one source/channel/instrument tuple. The original
    TickEnvelope and raw payload remain unchanged.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        rotate_bytes: int = 128 * 1024 * 1024,
        flush_every: int = 1,
        manifest_interval_s: float = 0.0,
        manifest_min_interval_s: float = 0.0,
        forcage_min_s: float = 0.0,
    ) -> None:
        self.root = Path(root)
        self.rotate_bytes = max(1, int(rotate_bytes))
        self.flush_every = max(1, int(flush_every))
        self.manifest_interval_s = max(0.0, float(manifest_interval_s))
        self.manifest_min_interval_s = max(0.0, float(manifest_min_interval_s))   # 19/12/2026, voir TickDatasetWriter
        # 19/12/2026 : délai minimal avant de forcer une partition sur le disque (0 = à chaque lot, comme avant).
        # Toujours forcée avant son index et avant sa fermeture. Voir tests/test_tick_dataset_forcage_espace.py.
        self.forcage_min_s = max(0.0, float(forcage_min_s))
        self._forcage_min_ns = int(self.forcage_min_s * 1_000_000_000)
        self._en_attente: dict[tuple[str, str, str], TickDatasetWriter] = {}
        self._writers: dict[tuple[str, str, str], TickDatasetWriter] = {}
        self._path_owners: dict[str, tuple[str, str, str]] = {}
        self._last_connection: dict[tuple[str, str, str], str | None] = {}
        # Track exchange-authenticated L2 predecessor evidence per partition.
        # A genuine subsequent full snapshot can seal the damaged interval,
        # allowing later clean frames to be recovered as a separate shard.
        self._last_l2_sequence: dict[tuple[str, str, str], int] = {}
        self._last_l2_fingerprint: dict[tuple[str, str, str], str] = {}
        self._l2_gap_pending: set[tuple[str, str, str]] = set()
        # Only a genuine exchange snapshot anchors a recoverable L2 prefix.
        self._l2_snapshot_seen: set[tuple[str, str, str]] = set()

    def _key(self, envelope: TickEnvelope) -> tuple[str, str, str]:
        return (
            str(envelope.source_id),
            str(envelope.channel),
            str(envelope.instrument),
        )

    def _writer(self, envelope: TickEnvelope) -> TickDatasetWriter:
        key = self._key(envelope)
        writer = self._writers.get(key)
        if writer is not None:
            return writer
        directory = self._partition_directory(envelope)
        # Windows paths are case-insensitive, while logical venue identifiers
        # need not be. Refuse aliases instead of letting separate writers share
        # and corrupt the same current file.
        path_identity = str(directory.resolve(strict=False)).casefold()
        path_owner = self._path_owners.get(path_identity)
        if path_owner is not None and path_owner != key:
            raise ValueError(
                f"partition path collision: {path_owner!r} and {key!r}"
            )
        writer = TickDatasetWriter(
            directory,
            stream_name="ticks",
            rotate_bytes=self.rotate_bytes,
            flush_every=self.flush_every,
            manifest_interval_s=self.manifest_interval_s,
            manifest_min_interval_s=self.manifest_min_interval_s,
        )
        self._path_owners[path_identity] = key
        self._writers[key] = writer
        if writer._cache_morceaux is None:      # 19/12/2026 : liste reprise de l'index = dossier inutile à relire
            _prechauffer_le_dossier(writer.shards_directory)
        return writer

    def _partition_directory(self, envelope: TickEnvelope) -> Path:
        source, channel, instrument = self._key(envelope)
        return (
            self.root
            / _component(source)
            / _component(channel)
            / _component(instrument)
        )

    @staticmethod
    def _event_kind(envelope: TickEnvelope) -> str:
        value = getattr(envelope.event_kind, "value", envelope.event_kind)
        return value.strip().upper() if isinstance(value, str) else ""

    @staticmethod
    def _l2_fingerprint(envelope: TickEnvelope) -> str:
        payload = json.dumps(
            envelope.raw_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _mark_l2_desync(
        envelope: TickEnvelope,
        *,
        reason: str,
        expected_sequence: int | None,
    ) -> None:
        summary = envelope.parsed_summary
        summary = dict(summary) if isinstance(summary, Mapping) else {}
        envelope.parsed_summary = {
            **summary,
            "quality": "DESYNC",
            "sequence_gap_detected": True,
            "expected_prev_sequence": expected_sequence,
            "desync_reason": reason,
            "sequence_conflict": reason == "CONFLICTING_DUPLICATE_SEQUENCE",
        }

    @staticmethod
    def _valid_native_snapshot(envelope: TickEnvelope) -> bool:
        summary = envelope.parsed_summary
        raw = envelope.raw_payload
        if isinstance(raw, (str, bytes, bytearray)):
            # 12/12/2026 : le collecteur natif garde le contenu en TEXTE JSON canonique avant sa file
            # (tools/collecter_native_venues.py, _prepare_queue_envelope). Exiger un dictionnaire rendait TOUT
            # instantane natif invalide (carnets marques DESYNC depuis le 11/12). Un texte vaut un objet JSON non
            # vide, rien de moins.
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                return False
        return (
            PartitionedTickDatasetWriter._event_kind(envelope) == "SNAPSHOT"
            and type(envelope.sequence) is int
            and envelope.sequence >= 0
            and isinstance(raw, Mapping)
            and bool(raw)
            and isinstance(summary, Mapping)
            and summary.get("depth_curve_replay_ready") is True
            and type(summary.get("bid_levels")) is int
            and summary["bid_levels"] > 0
            and type(summary.get("ask_levels")) is int
            and summary["ask_levels"] > 0
        )

    def append(self, envelope: TickEnvelope) -> int:
        # Route single events through the same reconnect-epoch barriers as
        # batch ingestion. Direct writer.append silently merged connections.
        return self.append_batch((envelope,))

    def append_batch(self, envelopes: Iterable[TickEnvelope]) -> int:
        result = self._append_batch(envelopes, retain_records=False)
        assert isinstance(result, int)
        return result

    def append_batch_records(self, envelopes: Iterable[TickEnvelope]) -> list[dict[str, Any]]:
        result = self._append_batch(envelopes, retain_records=True)
        assert isinstance(result, list)
        return result

    def _append_batch(
        self,
        envelopes: Iterable[TickEnvelope],
        *,
        retain_records: bool,
    ) -> list[dict[str, Any]] | int:
        """Le lot ecrit chaque partition, puis les force TOUTES sur le disque en parallele, puis reecrit leurs index.

        Memes garanties qu'avant (12/12/2026) : rien n'est rendu avant que toutes les donnees du lot soient forcees ;
        une partition est forcee avant d'etre fermee en morceau et avant que son index soit reecrit.
        """
        lot: list[tuple[tuple[str, str, str], TickDatasetWriter]] = []
        self._lot_en_cours = lot
        try:
            resultat = self._append_batch_differe(envelopes, retain_records=retain_records)
        except BaseException:
            self._lot_en_cours = None
            with contextlib.suppress(Exception):
                self._terminer_le_lot(lot)
            raise
        self._lot_en_cours = None
        self._terminer_le_lot(lot)
        return resultat

    def _differer(self, key: tuple[str, str, str], writer: TickDatasetWriter) -> None:
        lot = getattr(self, "_lot_en_cours", None)
        if lot is not None and not writer._fsync_differe:
            writer._fsync_differe = True
            lot.append((key, writer))

    def _terminer_le_lot(self, lot: list[tuple[tuple[str, str, str], TickDatasetWriter]]) -> None:
        for key, writer in lot:
            writer._fsync_differe = False
            if writer._fsync_en_attente:
                self._en_attente[key] = writer
        # 19/12/2026 : sont forcées les partitions (du lot ou d'un lot précédent) dont la première écriture non
        # forcée a au moins ``forcage_min_s``, et celles dont l'index est dû. Délai nul : tout, comme avant.
        maintenant = time.monotonic_ns()
        a_forcer = [
            (key, writer) for key, writer in self._en_attente.items()
            if writer._fsync_en_attente
            and (writer._index_du or maintenant - writer._en_attente_depuis_ns >= self._forcage_min_ns)
        ]
        try:
            _en_parallele([writer._sync_en_attente for _key, writer in a_forcer])
        except BaseException:
            # Comme un echec d'ecriture durable avant : la frontiere des octets est incertaine pour le carnet natif.
            for key, writer in a_forcer:
                if writer._fsync_en_attente and key[1] == "l2Book" and key[0] in _NATIVE_L2_SOURCES:
                    self._l2_gap_pending.add(key)
                    self._l2_snapshot_seen.discard(key)
            raise
        finally:
            for key in [key for key, writer in self._en_attente.items() if not writer._fsync_en_attente]:
                del self._en_attente[key]
        # Les index dus, APRES le forcage de toutes les donnees, eux aussi en parallele (12/12/2026 13:20).
        _en_parallele([writer._ecrire_l_index_s_il_est_du for _key, writer in lot if writer._index_du])

    def _append_batch_differe(
        self,
        envelopes: Iterable[TickEnvelope],
        *,
        retain_records: bool,
    ) -> list[dict[str, Any]] | int:
        batch = list(envelopes)
        if not batch:
            return [] if retain_records else 0
        grouped: dict[tuple[str, str, str], list[tuple[int, TickEnvelope]]] = defaultdict(list)
        for index, envelope in enumerate(batch):
            grouped[self._key(envelope)].append((index, envelope))

        output: list[dict[str, Any] | None] | None = (
            [None] * len(batch) if retain_records else None
        )
        def ecrire_la_partition(
            key: tuple[str, str, str],
            rows: list[tuple[int, TickEnvelope]],
            writer: TickDatasetWriter,
        ) -> int:
            # 12/12/2026 17:45 - une partition du lot, du debut a la fin, dans son propre fil. Mesure en direct sur
            # l'enfant Bitget : a chaque fin de session, ~250 partitions tournent dans le MEME lot ; chaque rotation
            # attend le disque (forcage, renommages, index) et elles passaient l'une apres l'autre (lot de 7 613
            # ticks bloque 44 s, 25 000 ticks jetes a 17:33:45). Les partitions ne partagent rien (fichiers, etat
            # du carnet par cle) : meme logique, meme ordre DANS chaque partition, 64 partitions a la fois.
            # Equivalence verrouillee par tests/test_tick_dataset_fsync_groupe.py (1 a la fois contre 64).
            persisted_count = 0
            # A reconnect defines a new causal epoch. Never let one immutable
            # shard span two websocket connection_ids.
            chunks: list[list[tuple[int, TickEnvelope]]] = []
            current: list[tuple[int, TickEnvelope]] = []
            current_connection: str | None | object = object()
            for row in rows:
                connection = (
                    str(row[1].connection_id)
                    if row[1].connection_id is not None
                    else None
                )
                if current and connection != current_connection:
                    chunks.append(current)
                    current = []
                current.append(row)
                current_connection = connection
            if current:
                chunks.append(current)

            for chunk in chunks:
                connection = (
                    str(chunk[0][1].connection_id)
                    if chunk[0][1].connection_id is not None
                    else None
                )
                previous = self._last_connection.get(key)
                native_l2_partition = (
                    key[1] == "l2Book" and key[0] in _NATIVE_L2_SOURCES
                )
                connection_changed = key in self._last_connection and connection != previous
                if connection_changed:
                    writer.rotate()
                    self._last_l2_sequence.pop(key, None)
                    self._last_l2_fingerprint.pop(key, None)
                    self._l2_snapshot_seen.discard(key)
                    if native_l2_partition:
                        self._l2_gap_pending.add(key)
                self._last_connection[key] = connection
                if native_l2_partition and key not in self._l2_snapshot_seen:
                    # A process restart or new connection has no in-memory
                    # proof that the persisted stream ends on a valid base.
                    self._l2_gap_pending.add(key)

                checkpoint = (
                    self._last_l2_sequence.get(key),
                    self._last_l2_fingerprint.get(key),
                    key in self._l2_gap_pending,
                    key in self._l2_snapshot_seen,
                )

                # Seal a snapshot-anchored clean prefix BEFORE the first
                # provably broken delta, then isolate damaged frames until
                # an authentic snapshot starts a new causal epoch. Never
                # synthesize lost exchange deltas.
                buffered: list[tuple[int, TickEnvelope]] = []
                def flush_segment(
                    buffered: list[tuple[int, TickEnvelope]] = buffered,
                    writer: PartitionedTickDatasetWriter = writer,
                    output: list[dict[str, object]] | None = output,
                ) -> None:
                    nonlocal persisted_count
                    if not buffered:
                        return
                    expected_count = len(buffered)
                    segment = (envelope for _index, envelope in buffered)
                    if output is None:
                        persisted = writer.append_batch(segment)
                        if persisted != expected_count:
                            raise RuntimeError(
                                "partition writer failed to persist the full segment"
                            )
                    else:
                        persisted = writer.append_batch_records(segment)
                        if len(persisted) != expected_count:
                            raise RuntimeError(
                                "partition writer failed to persist the full segment"
                            )
                        for (index, _envelope), record in zip(
                            buffered, persisted, strict=True
                        ):
                            output[index] = record
                    persisted_count += expected_count
                    buffered.clear()

                try:
                    for indexed in chunk:
                        envelope = indexed[1]
                        if native_l2_partition:
                            summary = envelope.parsed_summary
                            summary = dict(summary) if isinstance(summary, Mapping) else {}
                            seq = envelope.sequence
                            before = self._last_l2_sequence.get(key)
                            is_snapshot = self._event_kind(envelope) == "SNAPSHOT"

                            if is_snapshot:
                                if not self._valid_native_snapshot(envelope):
                                    self._mark_l2_desync(
                                        envelope,
                                        reason="INVALID_OR_UNPROVEN_SNAPSHOT",
                                        expected_sequence=before,
                                    )
                                    self._l2_gap_pending.add(key)
                                    self._l2_snapshot_seen.discard(key)
                                else:
                                    fingerprint = self._l2_fingerprint(envelope)
                                    if (
                                        before is not None
                                        and key not in self._l2_gap_pending
                                        and seq == before
                                    ):
                                        if self._last_l2_fingerprint.get(key) == fingerprint:
                                            continue
                                        self._mark_l2_desync(
                                            envelope,
                                            reason="CONFLICTING_DUPLICATE_SEQUENCE",
                                            expected_sequence=before,
                                        )
                                        self._l2_gap_pending.add(key)
                                        self._l2_snapshot_seen.discard(key)
                                    elif (
                                        before is not None
                                        and key not in self._l2_gap_pending
                                        and seq < before
                                    ):
                                        self._mark_l2_desync(
                                            envelope,
                                            reason="SEQUENCE_REGRESSION",
                                            expected_sequence=before,
                                        )
                                        self._l2_gap_pending.add(key)
                                        self._l2_snapshot_seen.discard(key)
                                    else:
                                        if key in self._l2_gap_pending:
                                            flush_segment()
                                            writer.rotate()
                                        self._l2_gap_pending.discard(key)
                                        self._last_l2_sequence[key] = seq
                                        self._last_l2_fingerprint[key] = fingerprint
                                        self._l2_snapshot_seen.add(key)
                            else:
                                fingerprint = self._l2_fingerprint(envelope)
                                predecessor_field = _PREDECESSOR_FIELDS.get(key[0])
                                predecessor = (
                                    summary.get(predecessor_field)
                                    if predecessor_field
                                    else None
                                )
                                malformed = type(seq) is not int or seq < 0
                                if predecessor_field is not None:
                                    malformed = malformed or type(predecessor) is not int
                                reason = (
                                    "INVALID_SEQUENCE_OR_PREDECESSOR" if malformed else ""
                                )

                                if not reason and before is not None and type(seq) is int:
                                    if seq == before:
                                        if self._last_l2_fingerprint.get(key) == fingerprint:
                                            continue
                                        reason = "CONFLICTING_DUPLICATE_SEQUENCE"
                                    elif seq < before:
                                        reason = "SEQUENCE_REGRESSION"
                                    elif (
                                        predecessor_field == "prev_sequence"
                                        and predecessor != before
                                    ):
                                        reason = "PREDECESSOR_MISMATCH"
                                    elif predecessor_field == "first_update_id" and (
                                        predecessor > before + 1 or seq < before + 1
                                    ):
                                        reason = "UPDATE_RANGE_GAP"

                                if key in self._l2_gap_pending or key not in self._l2_snapshot_seen:
                                    reason = reason or "SNAPSHOT_REQUIRED_AFTER_GAP"

                                if reason:
                                    if (
                                        key not in self._l2_gap_pending
                                        and key in self._l2_snapshot_seen
                                    ):
                                        flush_segment()
                                        writer.rotate()
                                    self._mark_l2_desync(
                                        envelope,
                                        reason=reason,
                                        expected_sequence=before,
                                    )
                                    self._l2_gap_pending.add(key)
                                    self._l2_snapshot_seen.discard(key)
                                    self._last_l2_sequence.pop(key, None)
                                    self._last_l2_fingerprint.pop(key, None)
                                else:
                                    self._last_l2_sequence[key] = seq
                                    self._last_l2_fingerprint[key] = fingerprint
                        buffered.append(indexed)
                    flush_segment()
                except Exception:
                    sequence, fingerprint, was_pending, had_snapshot = checkpoint
                    if sequence is None:
                        self._last_l2_sequence.pop(key, None)
                    else:
                        self._last_l2_sequence[key] = sequence
                    if fingerprint is None:
                        self._last_l2_fingerprint.pop(key, None)
                    else:
                        self._last_l2_fingerprint[key] = fingerprint
                    if was_pending:
                        self._l2_gap_pending.add(key)
                    else:
                        self._l2_gap_pending.discard(key)
                    if native_l2_partition:
                        # A failed durable write leaves the byte frontier
                        # uncertain. Require a proven snapshot before resuming.
                        self._l2_gap_pending.add(key)
                        self._l2_snapshot_seen.discard(key)
                    elif had_snapshot:
                        self._l2_snapshot_seen.add(key)
                    raise
            return persisted_count

        # Ecrivains crees et mis en attente de forcage ICI, un par un, dans l'ordre du lot : la garde contre deux
        # partitions sur le meme chemin (casse Windows) reste deterministe et refuse AVANT toute ecriture.
        partitions: list[tuple[tuple[str, str, str], list[tuple[int, TickEnvelope]], TickDatasetWriter]] = []
        for key, rows in grouped.items():
            writer = self._writer(rows[0][1])
            self._differer(key, writer)
            partitions.append((key, rows, writer))
        persisted_count = sum(_en_parallele([partial(ecrire_la_partition, *partition) for partition in partitions]))

        if output is None:
            return persisted_count
        return [record for record in output if record is not None]

    def rotate_all(self) -> list[Path]:
        """Return EVERY sealed shard, including automatic size/reconnect rotations.

        TickDatasetWriter can seal files internally while append_batch_records
        is writing. The old implementation returned only the final rotate()
        result, omitting earlier durable gzip assets from the publish bundle.
        Do not use in-memory counters as a surrogate for on-disk evidence.
        """
        shards: set[Path] = set()
        for writer in self._writers.values():
            writer.rotate()
            shards.update(
                writer.shards_directory.glob(f"{writer.stream_name}.*.jsonl.gz")
            )
        return sorted(shards)

    def stats(self, *, include_partitions: bool = True) -> dict[str, Any]:
        """Return exact writer counters, optionally omitting high-cardinality detail.

        Persistent heartbeat files are polled frequently and should not repeat a
        full per-instrument map. Callers needing the full diagnostic inventory
        keep the default; compact callers still receive the exact aggregate
        counters and partition count.
        """
        partitions: dict[str, dict[str, Any]] = {}
        if include_partitions:
            for key, writer in sorted(self._writers.items()):
                row = writer.stats()
                identity = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
                partitions[identity] = row
            records_written = sum(
                int(row["records_written"]) for row in partitions.values()
            )
            bytes_written = sum(
                int(row["bytes_written"]) for row in partitions.values()
            )
        else:
            records_written = sum(
                int(writer.records_written) for writer in self._writers.values()
            )
            bytes_written = sum(
                int(writer.bytes_written) for writer in self._writers.values()
            )
        partition_count = len(self._writers)
        result = {
            "partitions": partitions,
            "partition_count": partition_count,
            "records_written": records_written,
            "bytes_written": bytes_written,
            "partition_details_included": include_partitions,
            "read_only": True,
            "real_execution": False,
        }
        if not include_partitions:
            result.pop("partitions")
        return result


__all__ = ["PartitionedTickDatasetWriter"]
