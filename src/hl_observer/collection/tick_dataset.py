"""Append-only, replayable storage for market data observed by HyperSmart.

Each record preserves the raw payload and three distinct clocks:

* exchange timestamp: what the venue reported;
* receive timestamp: when HyperSmart received the frame;
* write timestamp: when the frame reached durable local storage.

The format is intentionally JSONL so a damaged line does not invalidate a
whole session. Rotation creates immutable gzip shards and never fabricates or
normalizes market events.
"""
from __future__ import annotations

import bisect
import gzip
import hashlib
import json
import os
import time
import zlib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hl_observer.collection.collecte_fiable import remplacer_avec_reprises
from hl_observer.realtime.feed_quality import FeedEventKind

SCHEMA_VERSION = "hypersmart.tick.v1"

#: 16/12/2026 — le fichier en cours se relit par blocs de 16 Mio, jamais ligne à ligne. Chaque lecture rend le verrou
#: de Python ; le fil principal, occupé à recevoir les ticks, le garde jusqu'à 5 ms : 0,6 Mo/s ligne à ligne contre
#: 23 Mo/s par blocs (mesuré). À la relance du 16/12 : 3,3 Go relus en 16 min, 1 509 772 ticks du BBO jetés.
BLOC_DE_REPRISE = 16 * 1024 * 1024
#: Octets de tête dont l'empreinte, gardée dans le manifeste, prouve que le fichier en cours est toujours le même.
TETE_DU_FICHIER_EN_COURS = 4096


def _windows_io_path(path: Path) -> Path:
    """Use Win32 extended paths before nested shard names approach MAX_PATH."""
    path = Path(path)
    if os.name != "nt":
        return path
    absolute = str(path.absolute())
    # Rotation appends a long timestamped filename and a sidecar suffix.
    # Prefix the directory early enough that the complete leaf stays below
    # the legacy 260-character Win32 limit.
    if absolute.startswith("\\\\?\\") or len(absolute) < 160:
        return path
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def _raw_text(raw_payload: str | bytes | Mapping[str, Any] | list[Any]) -> str:
    if isinstance(raw_payload, bytes):
        return raw_payload.decode("utf-8", errors="replace")
    if isinstance(raw_payload, str):
        return raw_payload
    return json.dumps(
        raw_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _venue_from_source(source_id: str) -> str | None:
    lowered = str(source_id).lower()
    for venue in (
        "hyperliquid", "binance", "bybit", "okx", "bitget", "gate",
        "deribit", "kraken", "coinbase", "htx",
    ):
        if venue in lowered:
            return venue
    return None


@dataclass(slots=True)
class TickEnvelope:
    source_id: str
    channel: str
    instrument: str
    event_kind: FeedEventKind | str
    raw_payload: str | bytes | Mapping[str, Any] | list[Any]
    received_ts_ms: int
    exchange_ts_ms: int | None = None
    local_monotonic_ns: int | None = None
    connection_id: str | None = None
    sequence: int | None = None
    reconnect_count: int = 0
    gap_count: int = 0
    provenance: dict[str, Any] = field(default_factory=dict)
    parsed_summary: dict[str, Any] = field(default_factory=dict)
    written_ts_ms: int | None = None
    venue: str | None = None
    matching_engine_ts_ms: int | None = None
    server_ts_ms: int | None = None
    clock_probe_rtt_ms: float | None = None
    observed_clock_offset_ms: float | None = None
    clock_offset_uncertainty_ms: float | None = None

    def as_record(self, *, written_ts_ms: int) -> dict[str, Any]:
        raw = _raw_text(self.raw_payload)
        provenance = dict(self.provenance)
        summary = dict(self.parsed_summary)
        kind = (
            self.event_kind.value
            if isinstance(self.event_kind, FeedEventKind)
            else str(self.event_kind)
        )
        write_wall_ts_ms = int(
            self.written_ts_ms if self.written_ts_ms is not None else written_ts_ms
        )
        recv_mono_ns = (
            None if self.local_monotonic_ns is None else int(self.local_monotonic_ns)
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "source_id": str(self.source_id),
            "venue": self.venue or provenance.get("venue") or _venue_from_source(self.source_id),
            "channel": str(self.channel),
            "instrument": str(self.instrument),
            "event_kind": kind,
            "exchange_ts_ms": (
                None if self.exchange_ts_ms is None else int(self.exchange_ts_ms)
            ),
            "matching_engine_ts_ms": (
                None
                if self.matching_engine_ts_ms is None
                and summary.get("matching_engine_ts_ms") is None
                else int(
                    self.matching_engine_ts_ms
                    if self.matching_engine_ts_ms is not None
                    else summary["matching_engine_ts_ms"]
                )
            ),
            "server_ts_ms": (
                None
                if self.server_ts_ms is None and summary.get("clock_probe_server_ts_ms") is None
                else int(
                    self.server_ts_ms
                    if self.server_ts_ms is not None
                    else summary["clock_probe_server_ts_ms"]
                )
            ),
            "received_ts_ms": int(self.received_ts_ms),
            "written_ts_ms": write_wall_ts_ms,
            "local_monotonic_ns": recv_mono_ns,
            # Canonical V2 names. Legacy aliases above remain replay-compatible.
            "recv_wall_ts_ms": int(self.received_ts_ms),
            "recv_mono_ns": recv_mono_ns,
            "write_wall_ts_ms": write_wall_ts_ms,
            "connection_id": self.connection_id,
            "sequence": None if self.sequence is None else int(self.sequence),
            "clock_probe_rtt_ms": (
                None
                if self.clock_probe_rtt_ms is None and summary.get("clock_probe_rtt_ms") is None
                else float(
                    self.clock_probe_rtt_ms
                    if self.clock_probe_rtt_ms is not None
                    else summary["clock_probe_rtt_ms"]
                )
            ),
            "observed_clock_offset_ms": (
                None
                if self.observed_clock_offset_ms is None and summary.get("clock_offset_ms") is None
                else float(
                    self.observed_clock_offset_ms
                    if self.observed_clock_offset_ms is not None
                    else summary["clock_offset_ms"]
                )
            ),
            "clock_offset_uncertainty_ms": (
                None
                if self.clock_offset_uncertainty_ms is None
                else float(self.clock_offset_uncertainty_ms)
            ),
            "reconnect_count": int(self.reconnect_count),
            "gap_count": int(self.gap_count),
            "raw_sha256": _sha256(raw),
            "raw_payload": raw,
            "provenance": provenance,
            "parsed_summary": summary,
            "read_only": True,
            "real_execution": False,
        }


#: Suffixe du manifeste d'un morceau : ``<morceau>.manifest.json``.
SUFFIXE_MANIFESTE_DE_MORCEAU = ".manifest.json"


def _emballer_noms(shards: list[str], manifests: list[str]) -> tuple[bytes, bytes | None]:
    """11/12/2026 22:56 — listes de morceaux gardées compactes en mémoire.

    Mesuré : ~235 octets par morceau sous forme de listes Python, soit +780 Mo pour le collecteur des places
    natives (~1 000 partitions de ~10 000 morceaux). Les noms sont joints par NUL (interdit dans tout nom de
    fichier) puis compressés (~27 octets par morceau) ; la liste des manifestes n'est gardée à part que si elle
    n'est pas exactement « morceau + suffixe ». Le déballage rend des listes identiques.
    """
    paquet = zlib.compress("\x00".join(shards).encode("utf-8"), 1)
    deduits = [nom + SUFFIXE_MANIFESTE_DE_MORCEAU for nom in shards]
    if manifests == deduits:
        return paquet, None
    return paquet, zlib.compress("\x00".join(manifests).encode("utf-8"), 1)


def _deballer_liste(paquet: bytes) -> list[str]:
    texte = zlib.decompress(paquet).decode("utf-8")
    return texte.split("\x00") if texte else []


def _deballer_noms(paquet_shards: bytes, paquet_manifests: bytes | None) -> tuple[list[str], list[str]]:
    shards = _deballer_liste(paquet_shards)
    if paquet_manifests is None:
        return shards, [nom + SUFFIXE_MANIFESTE_DE_MORCEAU for nom in shards]
    return shards, _deballer_liste(paquet_manifests)


class TickDatasetWriter:
    """Durable JSONL writer with immutable gzip shard rotation."""

    def __init__(
        self,
        directory: Path | str,
        *,
        stream_name: str = "hyperliquid_market_ticks",
        rotate_bytes: int = 128 * 1024 * 1024,
        flush_every: int = 1,
        manifest_interval_s: float = 0.0,
        manifest_min_interval_s: float = 0.0,
    ) -> None:
        self.directory = _windows_io_path(Path(directory))
        self.directory.mkdir(parents=True, exist_ok=True)
        self.shards_directory = self.directory / "shards"
        self.shards_directory.mkdir(parents=True, exist_ok=True)
        self.stream_name = str(stream_name)
        self.rotate_bytes = max(1, int(rotate_bytes))
        self.flush_every = max(1, int(flush_every))
        self.manifest_interval_s = max(0.0, float(manifest_interval_s))
        # 19/12/2026 — délai minimal entre deux réécritures de l'index HORS fermeture de morceau (0 = aucun).
        # Mesuré : index Bitget de 808 Ko en médiane réécrits toutes les 128 lignes, ≥ 3,5 Mo/s d'index pour
        # 4,25 Mo/s de données (tests/test_tick_dataset_index_espace.py).
        self.manifest_min_interval_s = max(0.0, float(manifest_min_interval_s))
        self._last_manifest_write_ns = 0
        self._cache_morceaux: tuple[int, bytes, bytes | None] | None = None
        self.current_path = self.directory / f"{self.stream_name}.current.jsonl"
        self.manifest_path = self.directory / f"{self.stream_name}.manifest.json"
        self.records_written = 0
        self.bytes_written = 0
        self.shards_written = 0
        self._current_records = 0
        self._records_since_manifest = 0
        self._first_received_ts_ms: int | None = None
        self._last_received_ts_ms: int | None = None
        # 12/12/2026 : pendant un lot, le writer partitionne force ses partitions EN PARALLELE a la fin du lot
        # (300 partitions : 1,1 a 2,6 s en serie contre 0,4 a 0,5 s a 8). Hors lot : forcage immediat, comme avant.
        self._fsync_differe = False
        self._fsync_en_attente = False
        # 19/12/2026 : heure (monotone) de la PREMIERE écriture pas encore forcée ; le writer partitionné ne force
        # qu'à partir d'un délai (``forcage_min_s``), voir tests/test_tick_dataset_forcage_espace.py.
        self._en_attente_depuis_ns = 0
        self._index_du = False
        # 16/12/2026 : taille et tête du fichier en cours (gardées dans le manifeste : une relance ne relit que la
        # fin) ; une ligne coupée à l'arrêt est terminée avant la première écriture, jamais collée à la suivante.
        self._current_bytes = 0
        self._tete = b""
        self._ligne_a_terminer = False
        # 19/12/2026 : l'index n'est lu et décodé qu'UNE fois au démarrage (jusqu'à ~800 Ko par partition, 542
        # partitions pour le BBO), pour la reprise du fichier en cours puis celle de la liste ; rien ne le garde après.
        self._index_lu: Any = False
        self._reprendre_le_fichier_en_cours()
        self._reprendre_la_liste_de_l_index()
        self._index_lu = False

    def _index_au_demarrage(self) -> Any:
        """L'index de la partition tel qu'il est sur le disque au démarrage (None s'il est absent ou illisible)."""
        if self._index_lu is False:
            try:
                self._index_lu = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._index_lu = None
        return self._index_lu

    def _reprendre_la_liste_de_l_index(self) -> None:
        """19/12/2026 — à la relance, la liste des morceaux est reprise de l'index si le dossier porte encore l'heure
        pour laquelle l'index la déclare exacte (``index_dossier_mtime_ns``, écrite seulement depuis une liste gardée
        au repos). Mesuré : relance du BBO, ~250 dossiers relus hors cache, 509 424 ticks jetés en 6 min. Au moindre
        doute (pas d'heure, autre heure, listes mal formées ou mal classées) : rien n'est repris, tout sera relu."""
        heure = self._heure_du_dossier_ns()
        meta = self._index_au_demarrage()
        if not isinstance(meta, dict) or heure is None:
            return
        promise = meta.get("index_dossier_mtime_ns")
        if type(promise) is not int or promise != heure:
            return
        shards, manifests = meta.get("immutable_shards"), meta.get("immutable_shard_manifests")
        casse = os.path.normcase
        for liste in (shards, manifests):
            if not isinstance(liste, list) or any(type(nom) is not str or not nom for nom in liste):
                return
            if any(casse(a) > casse(b) for a, b in zip(liste, liste[1:], strict=False)):
                return
        self._cache_morceaux = (heure, *_emballer_noms(list(shards), list(manifests)))

    def _reprendre_le_fichier_en_cours(self) -> None:
        """8/12/2026 — un collecteur relancé reprend le fichier en cours resté plein (l'ancien processus a été coupé
        avant de fermer son morceau) et écrit à sa suite. Le compte et les bornes vivaient seulement EN MÉMOIRE : le
        manifeste du morceau ne déclarait que les lignes du nouveau processus (mesuré : 33 553 morceaux refusés
        ``METADATA_INVALID``, de vrais ticks uniques). Ils repartent désormais de ce que contient déjà le fichier.

        16/12/2026 — relu par blocs (``BLOC_DE_REPRISE``) et, quand le manifeste le prouve (``_point_de_reprise``),
        seulement APRÈS le point qu'il garde. Mêmes lignes comptées qu'avant ; une ligne qui n'est pas de l'UTF-8 est
        sautée comme une ligne illisible au lieu de faire tomber l'écrivain."""
        try:
            if not self.current_path.is_file():
                return
            taille = self.current_path.stat().st_size
            if taille == 0:
                return
            with self.current_path.open("rb") as handle:
                tete = handle.read(min(TETE_DU_FICHIER_EN_COURS, taille))
                point = self._point_de_reprise(handle, taille, tete)
                debut = 0
                if point is not None:
                    debut, self._current_records, self._first_received_ts_ms, self._last_received_ts_ms = point
                handle.seek(debut)
                dernier_octet = self._compter_les_lignes(handle)
                self._current_bytes = handle.tell()
            self._tete = tete
            self._ligne_a_terminer = dernier_octet not in (b"", b"\n", b"\r")
        except OSError:
            return

    def _point_de_reprise(self, handle: Any, taille: int, tete: bytes) -> tuple[int, int, int | None, int | None] | None:
        """(octets, lignes, première, dernière réception) gardés par le manifeste, s'ils décrivent PROUVABLEMENT le
        début de ce même fichier : même empreinte de tête, fichier au moins aussi long, coupure sur une fin de ligne.
        Au moindre doute (ancien manifeste, illisible, fichier tourné puis regrossi, écritures perdues) : None, et
        tout est relu."""
        meta = self._index_au_demarrage()
        if not isinstance(meta, dict):
            return None
        octets, lignes = meta.get("current_bytes"), meta.get("current_records")
        premier, dernier = meta.get("first_received_ts_ms"), meta.get("last_received_ts_ms")
        if type(octets) is not int or type(lignes) is not int or not 0 < octets <= taille or lignes < 0:
            return None
        if any(x is not None and type(x) is not int for x in (premier, dernier)):
            return None
        if (lignes == 0) != (premier is None) or (premier is None) != (dernier is None):
            return None
        empreinte = hashlib.sha256(tete[:min(TETE_DU_FICHIER_EN_COURS, octets)]).hexdigest()
        if meta.get("current_head_sha256") != empreinte:
            return None
        handle.seek(octets - 1)
        if handle.read(1) != b"\n":
            return None
        return octets, lignes, premier, dernier

    def _compter_les_lignes(self, handle: Any) -> bytes:
        """Compte, depuis la position de ``handle`` jusqu'à la fin, les lignes qui portent une réception entière,
        comme la lecture ligne à ligne d'avant (fins de ligne ``\\n``, ``\\r\\n`` et ``\\r``), mais par blocs.
        Rend le dernier octet lu (vide si rien n'a été lu)."""
        reste = b""
        dernier_octet = b""
        while bloc := handle.read(BLOC_DE_REPRISE):
            dernier_octet = bloc[-1:]
            avant, coupe, reste = (reste + bloc).rpartition(b"\n")
            if coupe:
                self._compter_le_bloc(avant)
        if reste:
            self._compter_le_bloc(reste)
        return dernier_octet

    def _compter_le_bloc(self, contenu: bytes) -> None:
        n, premier, dernier = self._current_records, self._first_received_ts_ms, self._last_received_ts_ms
        for ligne in contenu.split(b"\n"):
            for morceau in (ligne.split(b"\r") if b"\r" in ligne else (ligne,)):
                try:
                    record = json.loads(morceau.decode("utf-8"))
                except (TypeError, ValueError):
                    continue
                received = record.get("received_ts_ms") if isinstance(record, dict) else None
                if type(received) is not int:
                    continue
                n += 1
                premier = received if premier is None or received < premier else premier
                dernier = received if dernier is None or received > dernier else dernier
        self._current_records, self._first_received_ts_ms, self._last_received_ts_ms = n, premier, dernier

    def append(self, envelope: TickEnvelope) -> int:
        return self.append_batch((envelope,))

    def append_batch(self, envelopes: Iterable[TickEnvelope]) -> int:
        result = self._append_batch(envelopes, retain_records=False)
        assert isinstance(result, int)
        return result

    def append_batch_records(self, envelopes: Iterable[TickEnvelope]) -> list[dict[str, Any]]:
        """Persist a batch and return the exact records that reached disk.

        Returning the durable records lets the canonical-event stage reference
        the real write timestamp instead of inventing an approximate one.
        """
        result = self._append_batch(envelopes, retain_records=True)
        assert isinstance(result, list)
        return result

    def _append_batch(
        self,
        envelopes: Iterable[TickEnvelope],
        *,
        retain_records: bool,
    ) -> list[dict[str, Any]] | int:
        batch = list(envelopes)
        if not batch:
            return [] if retain_records else 0
        written_ts_ms = int(time.time() * 1000)
        records: list[dict[str, Any]] | None = [] if retain_records else None
        lines: list[str] = []
        for envelope in batch:
            record = envelope.as_record(written_ts_ms=written_ts_ms)
            if records is not None:
                records.append(record)
            received_ts = int(record["received_ts_ms"])
            self._first_received_ts_ms = (
                received_ts
                if self._first_received_ts_ms is None
                else min(self._first_received_ts_ms, received_ts)
            )
            self._last_received_ts_ms = (
                received_ts
                if self._last_received_ts_ms is None
                else max(self._last_received_ts_ms, received_ts)
            )
            lines.append(
                json.dumps(
                    record,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                )
                + "\n"
            )

        encoded = ("\n" if self._ligne_a_terminer else "") + "".join(lines)
        with self.current_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(encoded)
            handle.flush()
            if self._fsync_differe:
                if not self._fsync_en_attente:
                    self._en_attente_depuis_ns = time.monotonic_ns()
                self._fsync_en_attente = True
            else:
                os.fsync(handle.fileno())
        self._ligne_a_terminer = False
        octets = encoded.encode("utf-8")
        if len(self._tete) < TETE_DU_FICHIER_EN_COURS:
            self._tete = (self._tete + octets[:TETE_DU_FICHIER_EN_COURS])[:TETE_DU_FICHIER_EN_COURS]
        self._current_bytes += len(octets)
        count = len(batch)
        self.records_written += count
        self._current_records += count
        self._records_since_manifest += count
        self.bytes_written += len(octets)
        if self.current_path.stat().st_size >= self.rotate_bytes:
            self.rotate()
        else:
            now_ns = time.monotonic_ns()
            interval_due = (
                self.manifest_interval_s > 0
                and now_ns - self._last_manifest_write_ns
                >= int(self.manifest_interval_s * 1_000_000_000)
            )
            assez_espace = (
                self.manifest_min_interval_s <= 0
                or now_ns - self._last_manifest_write_ns >= int(self.manifest_min_interval_s * 1_000_000_000)
            )
            if assez_espace and (
                self._records_since_manifest >= self.flush_every
                or (
                    self.manifest_interval_s > 0
                    and not self.manifest_path.is_file()
                )
                or interval_due
            ):
                if self._fsync_differe:
                    self._index_du = True       # ecrit a la fin du lot, APRES le forcage des donnees
                else:
                    self._write_manifest()
                    self._records_since_manifest = 0
        return records if records is not None else count

    def _sync_en_attente(self) -> None:
        """Force sur le disque ce qui a ete ecrit sans forcage. FlushFileBuffers (Windows) comme fsync (POSIX)
        vident tout le cache du FICHIER, quel que soit le descripteur qui l'a ecrit."""
        if not self._fsync_en_attente:
            return
        with self.current_path.open("r+b") as handle:
            os.fsync(handle.fileno())
        self._fsync_en_attente = False

    def _ecrire_l_index_s_il_est_du(self) -> None:
        if self._index_du:
            self._write_manifest()
            self._records_since_manifest = 0

    def rotate(self) -> Path | None:
        self._sync_en_attente()                 # jamais de morceau immuable tire de donnees non forcees
        if not self.current_path.exists() or self.current_path.stat().st_size == 0:
            return None
        connus_avant = self._morceaux_si_inchanges()
        if connus_avant is None:
            # 11/12/2026 22:27 — une partition calme n'atteint jamais flush_every entre deux fermetures : sa liste,
            # relue juste après sa propre fermeture (dossier « pas au repos »), n'était jamais gardée et chaque
            # fermeture relisait tout le dossier (lots natifs bloqués 37 à 51 s toutes les 5 min). On lit le
            # dossier AVANT d'y poser les fichiers : il est au repos depuis la fermeture précédente.
            relues = self._morceaux_immuables()
            cache = self._cache_morceaux
            connus_avant = relues if cache is not None and self._heure_du_dossier_ns() == cache[0] else None
        timestamp_ns = time.time_ns()
        first = self._first_received_ts_ms or 0
        last = self._last_received_ts_ms or first
        name = f"{self.stream_name}.{first}-{last}.{timestamp_ns}.jsonl.gz"
        final_path = self.shards_directory / name
        temporary_path = final_path.with_suffix(final_path.suffix + ".tmp")
        with self.current_path.open("rb") as source, gzip.open(temporary_path, "wb") as target:
            while chunk := source.read(1024 * 1024):
                target.write(chunk)
        remplacer_avec_reprises(temporary_path, final_path)
        shard_manifest = {
            "schema_version": "alina.tick_shard_manifest.v2",
            "stream_name": self.stream_name,
            "file_name": final_path.name,
            "sha256": _sha256_file(final_path),
            "bytes": final_path.stat().st_size,
            "event_count": self._current_records,
            "first_received_ts_ms": self._first_received_ts_ms,
            "last_received_ts_ms": self._last_received_ts_ms,
            "read_only": True,
            "real_execution": False,
        }
        sidecar = final_path.with_name(final_path.name + ".manifest.json")
        temporary_sidecar = sidecar.with_suffix(sidecar.suffix + ".tmp")
        temporary_sidecar.write_text(
            json.dumps(shard_manifest, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        remplacer_avec_reprises(temporary_sidecar, sidecar)

        self.current_path.write_text("", encoding="utf-8")
        listes = self._suivre_la_rotation(connus_avant, final_path.name, sidecar.name)
        self.shards_written += 1
        self._current_records = 0
        self._first_received_ts_ms = None
        self._last_received_ts_ms = None
        self._current_bytes = 0
        self._tete = b""
        self._ligne_a_terminer = False
        self._write_manifest(listes)
        self._records_since_manifest = 0
        return final_path

    def iter_records(self) -> Iterator[dict[str, Any]]:
        paths: list[Path] = sorted(self.shards_directory.glob(f"{self.stream_name}.*.jsonl.gz"))
        for path in paths:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                yield from self._iter_handle(handle)
        if self.current_path.exists():
            with self.current_path.open(encoding="utf-8") as handle:
                yield from self._iter_handle(handle)

    @staticmethod
    def _iter_handle(handle: Iterable[str]) -> Iterator[dict[str, Any]]:
        for line in handle:
            try:
                record = json.loads(line)
            except (TypeError, ValueError):
                continue
            if isinstance(record, dict) and record.get("schema_version") == SCHEMA_VERSION:
                yield record

    def stats(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "stream_name": self.stream_name,
            "manifest_interval_s": self.manifest_interval_s,
            "current_path": str(self.current_path),
            "shards_directory": str(self.shards_directory),
            "records_written": self.records_written,
            "bytes_written": self.bytes_written,
            "shards_written": self.shards_written,
            "current_records": self._current_records,
            "first_received_ts_ms": self._first_received_ts_ms,
            "last_received_ts_ms": self._last_received_ts_ms,
            "read_only": True,
            "real_execution": False,
        }

    #: Un dossier n'est cru « au repos » que s'il a été relu au moins 2 s après sa dernière modification :
    #: toute modification postérieure porte alors une heure différente de celle gardée en mémoire.
    MARGE_REPOS_DOSSIER_NS = 2_000_000_000

    def _morceaux_immuables(self) -> tuple[list[str], list[str]]:
        """11/12/2026 — les listes du manifeste, relues seulement si le dossier des morceaux a changé.

        Mesuré : un dossier de 17 132 fichiers coûte ~140 ms à relire, et chaque manifeste le relisait deux
        fois ; avec 249 partitions BBO réécrites toutes les 5 s, l'écrivain ne suivait plus et la file jetait
        72 % des ticks BBO (97 % pour les places natives). Le résultat est identique à la relecture complète :
        l'heure de modification du dossier change dès qu'un morceau y est posé, renommé ou retiré, par ce
        processus ou par un autre ; une relecture trop proche de cette heure n'est pas gardée.
        """
        try:
            modifie_ns = self.shards_directory.stat().st_mtime_ns
        except OSError:
            modifie_ns = None
        cache = self._cache_morceaux
        if cache is not None and modifie_ns is not None and cache[0] == modifie_ns:
            return _deballer_noms(cache[1], cache[2])
        relu_ns = time.time_ns()
        shards, manifests = self._lire_les_morceaux()
        au_repos = modifie_ns is not None and relu_ns - modifie_ns >= self.MARGE_REPOS_DOSSIER_NS
        self._cache_morceaux = (modifie_ns, *_emballer_noms(shards, manifests)) if au_repos else None
        return shards, manifests

    def _lire_les_morceaux(self) -> tuple[list[str], list[str]]:
        """12/12/2026 - UNE lecture du dossier au lieu de deux ``glob`` (memes listes, meme ordre, meme casse).

        Mesure du 12/12 13:20 : au redemarrage du natif, chaque reecriture d'index relisait deux fois son dossier
        de morceaux (~18 000 fichiers, 1 011 partitions) ; l'ecrivain bloque, 1,17 M de ticks jetes en 9 min.
        Equivalence verrouillee par tests/test_tick_dataset_fsync_groupe.py contre l'ancienne relecture.
        """
        casse = os.path.normcase                       # glob est insensible a la casse sous Windows seulement
        prefixe = casse(f"{self.stream_name}.")
        fin_morceau, fin_manifeste = casse(".jsonl.gz"), casse(".jsonl.gz.manifest.json")
        shards: list[str] = []
        manifests: list[str] = []
        try:
            with os.scandir(self.shards_directory) as entrees:
                for entree in entrees:
                    nom = casse(entree.name)
                    if not nom.startswith(prefixe):
                        continue
                    reste = nom[len(prefixe):]             # « ticks.*.jsonl.gz » : le debut et la fin ne se chevauchent pas
                    if reste.endswith(fin_morceau):
                        shards.append(entree.name)
                    elif reste.endswith(fin_manifeste):
                        manifests.append(entree.name)
        except OSError:
            return [], []                              # comme glob : un dossier illisible ne donne rien
        shards.sort(key=casse)
        manifests.sort(key=casse)
        return shards, manifests

    def _morceaux_si_inchanges(self) -> tuple[list[str], list[str]] | None:
        """Les listes gardées en mémoire si le dossier n'a pas bougé depuis, sinon None."""
        cache = self._cache_morceaux
        if cache is None:
            return None
        if self._heure_du_dossier_ns() != cache[0]:
            return None
        return _deballer_noms(cache[1], cache[2])

    def _heure_du_dossier_ns(self) -> int | None:
        try:
            return self.shards_directory.stat().st_mtime_ns
        except OSError:
            return None

    def _suivre_la_rotation(
        self,
        connus_avant: tuple[list[str], list[str]] | None,
        shard: str,
        sidecar: str,
    ) -> tuple[list[str], list[str]] | None:
        """11/12/2026 — après une fermeture, les listes connues reçoivent les deux noms posés.

        Mesuré en direct : un lot de 3 532 ticks des places natives bloqué 126 s, parce qu'à chaque
        changement de connexion chaque partition fermait son morceau puis relisait tout son dossier, souvent
        hors cache (~0,5 s pour 15 000 fichiers). Seul cet écrivain pose des fichiers dans son dossier ; si
        le dossier avait changé avant la fermeture (liste inconnue), la relecture complète reprend.
        Les noms sont classés exactement comme ``sorted()`` classe les chemins du dossier.
        """
        if connus_avant is None:
            self._cache_morceaux = None
            return None
        modifie_ns = self._heure_du_dossier_ns()
        if modifie_ns is None:
            self._cache_morceaux = None
            return None
        shards, manifests = list(connus_avant[0]), list(connus_avant[1])
        for liste, nom in ((shards, shard), (manifests, sidecar)):
            cle = self.shards_directory / nom
            position = bisect.bisect_left(liste, cle, key=lambda autre: self.shards_directory / autre)
            if position == len(liste) or liste[position] != nom:
                liste.insert(position, nom)
        self._cache_morceaux = (modifie_ns, *_emballer_noms(shards, manifests))
        return shards, manifests

    def _write_manifest(self, listes: tuple[list[str], list[str]] | None = None) -> None:
        self._sync_en_attente()                 # l'index ne compte jamais plus que les donnees forcees
        shards, manifests = listes if listes is not None else self._morceaux_immuables()
        # 19/12/2026 : l'heure du dossier pour laquelle ces listes sont exactes. Invariant (tous les chemins qui
        # donnent ``listes`` : ``_morceaux_immuables`` et ``_suivre_la_rotation``) : quand une liste est gardée en
        # mémoire, les listes rendues SONT celles-là ; on ne la promet que si le dossier n'a pas bougé depuis.
        # Verrouillé par tests/test_tick_dataset_index_amorce.py (comparaison à une relecture complète).
        cache = self._cache_morceaux
        exacte = cache[0] if cache is not None and cache[0] == self._heure_du_dossier_ns() else None
        payload = {
            **self.stats(),
            "current_bytes": self._current_bytes,
            "current_head_sha256": hashlib.sha256(self._tete).hexdigest(),
            "updated_at_ms": int(time.time() * 1000),
            "immutable_shards": shards,
            "immutable_shard_manifests": manifests,
            "index_dossier_mtime_ns": exacte,
        }
        temporary = self.manifest_path.with_suffix(self.manifest_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        remplacer_avec_reprises(temporary, self.manifest_path)
        self._last_manifest_write_ns = time.monotonic_ns()
        self._index_du = False


__all__ = ["SCHEMA_VERSION", "TickDatasetWriter", "TickEnvelope"]
