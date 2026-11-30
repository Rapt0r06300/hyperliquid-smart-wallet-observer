#!/usr/bin/env python3
"""Offline, fail-closed AlinaSync SAFE tick-envelope -> Copy-Vault economic view.

This is NOT a quality upgrader. Only AlinaSync-certified, intact, causally
observed records become Copy-Vault inputs. No network, trading or collectors.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.backtesting.copy_vault_book_loader import MAX_TARGET_LAG_MS  # noqa: E402
from hl_observer.collection.userfills_live import parser_message_userfills  # noqa: E402
from hl_observer.collection.portefeuille_compte import construire_portefeuille  # noqa: E402
from hl_observer.normalization.instrument_identity import (  # noqa: E402
    preserve_native_instrument_symbol as canonical_copy_vault_coin,
)


class SafeBridgeError(RuntimeError):
    """A SAFE corpus is absent, inconsistent or unusable for Copy-Vault."""


def _windows_io_path(path: Path) -> Path:
    """Reuse the restore layer's extended-path handling for immutable shard names."""
    try:
        from tools.restore_alina import _windows_io_path as normalize
    except ModuleNotFoundError:
        from restore_alina import _windows_io_path as normalize
    return normalize(Path(path))


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_head_sha(root: Path) -> str | None:
    """Return the exact local HEAD when *root* is a Git checkout.

    Evidence must never guess a SHA.  Temporary fixture roots used by the
    contract tests are intentionally reported as unbound instead.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = result.stdout.strip().lower()
    return sha if result.returncode == 0 and len(sha) == 40 else None


def _read_json_with_digest(path: Path) -> tuple[dict[str, Any], str]:
    """Parse and hash the same immutable byte snapshot of a receipt."""
    if path.is_symlink() or not path.is_file():
        raise SafeBridgeError(f"missing or symlinked evidence: {path}")
    try:
        raw = path.read_bytes()
        result = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise SafeBridgeError(f"invalid evidence: {path}") from exc
    if not isinstance(result, dict):
        raise SafeBridgeError(f"non-object evidence: {path}")
    return result, hashlib.sha256(raw).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise SafeBridgeError(f"missing or symlinked evidence: {path}")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise SafeBridgeError(f"invalid evidence: {path}") from exc
    if not isinstance(result, dict):
        raise SafeBridgeError(f"non-object evidence: {path}")
    return result


def _jsonl_ouvert(archive, plain, *, mode: str):
    """Le JSONL du shard : depuis l extraction si elle existe, sinon EN FLUX depuis l archive.

    POURQUOI (20/11/2026). L extraction complete du corpus SAFE reclame **2,31 To** quand la
    machine en offre 705 Go : `unpack_verified_safe` refuse proprement (« insufficient disk for
    JSONL expansion ... compressed verified corpus preserved ») et le pont restait donc bloque
    pour toujours. Or le sceau `alina.safe_jsonl_proof.v1` porte LES DEUX empreintes -- celle de
    l archive ET celle du JSONL -- donc on peut decompresser a la volee et verifier EXACTEMENT
    les memes preuves, sans ecrire un seul octet. La certification n est pas affaiblie : elle est
    calculee sur le flux au lieu d un fichier.
    """
    if mode == "JSONL":
        if not plain.is_file():
            raise SafeBridgeError(f"verified extracted JSONL disappeared: {plain}")
        return plain.open("rb")
    if mode == "GZIP_STREAM":
        return gzip.open(archive, "rb")
    raise SafeBridgeError(f"unsupported SAFE source read mode: {mode}")


def _safe_paths(recovery: Path, relative: str) -> tuple[Path, Path, Path]:
    parsed = PurePosixPath(relative)
    parts = parsed.parts
    if (
        len(parts) != 4
        or parts[:2] != ("usable", "shards")
        or any(part in {"", ".", ".."} or "\\" in part or ":" in part for part in parts)
        or not parts[3].endswith(".jsonl.gz")
    ):
        raise SafeBridgeError(f"unsafe SAFE registry path: {relative}")
    archive = _windows_io_path(recovery.joinpath(*parts))
    extracted = _windows_io_path(
        recovery / "usable" / "unpacked" / parts[2] / parts[3][:-3]
    )
    seal = _windows_io_path(extracted.with_suffix(".jsonl.alina.json"))
    if any(path.is_symlink() for path in (
        _windows_io_path(recovery / "usable"), archive.parent, archive,
        _windows_io_path(recovery / "usable" / "unpacked"),
        extracted.parent, extracted, seal,
    )):
        raise SafeBridgeError(f"symlinked SAFE input: {relative}")
    return archive, extracted, seal


def _source_record(line: bytes) -> dict[str, Any]:
    try:
        record = json.loads(line)
    except (ValueError, UnicodeError) as exc:
        raise SafeBridgeError("invalid SAFE JSONL frame") from exc
    if not isinstance(record, dict):
        raise SafeBridgeError("non-object SAFE JSONL frame")
    return record


def _raw_envelope(record: dict[str, Any], channel: str) -> tuple[dict[str, Any], int, int]:
    expected_sources = {
        "copy_vault_fills": {"hyperliquid_public_userfills"},
        "copy_vault_snapshot": {
            "hyperliquid_public_userfills",
            "hyperliquid_public_userfills_backfill",
        },
        "copy_vault_l2": {"hyperliquid_public_copy_l2"},
    }[channel]
    provenance = record.get("provenance")
    raw = record.get("raw_payload")
    if (
        record.get("schema_version") != "hypersmart.tick.v1"
        or record.get("channel") != channel
        or record.get("source_id") not in expected_sources
        or record.get("read_only") is not True
        or record.get("real_execution") is not False
        or not isinstance(provenance, dict)
        or provenance.get("access") != "read_only"
        or provenance.get("authenticated") is not False
        or not isinstance(raw, str)
        or hashlib.sha256(raw.encode("utf-8")).hexdigest() != record.get("raw_sha256")
        or type(record.get("received_ts_ms")) is not int
        or type(record.get("exchange_ts_ms")) is not int
    ):
        raise SafeBridgeError("unverifiable or non-public causal Copy-Vault envelope")
    receive = record["received_ts_ms"]
    exchange = record["exchange_ts_ms"]
    if not 0 < exchange <= receive:
        raise SafeBridgeError("Copy-Vault receive/exchange clocks are noncausal")
    try:
        message = json.loads(raw)
    except ValueError as exc:
        raise SafeBridgeError("invalid Copy-Vault raw payload") from exc
    if not isinstance(message, dict):
        raise SafeBridgeError("invalid Copy-Vault raw message")
    return message, receive, exchange


def _fills(record: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    message, receive, exchange = _raw_envelope(record, "copy_vault_fills")
    data = message.get("data")
    vault = str(record.get("instrument") or "").strip().lower()
    if (
        message.get("channel") != "userFills"
        or not isinstance(data, dict)
        or not vault
        or (data.get("user") and str(data["user"]).lower() != vault)
    ):
        raise SafeBridgeError("Copy-Vault fill identity or message mismatch")
    drapeau = data.get("isSnapshot")
    fallback_is_snapshot: bool | None = None
    if drapeau is True:
        return [], len(data.get("fills") or [])
    if drapeau is None:
        # 23/11/2026 -- DRAPEAU ABSENT. Le type officiel est `isSnapshot?: boolean` et le SDK le plus repandu
        # (nktkas) le type `isSnapshot?: true` : seul l'INSTANTANE porte le drapeau, toujours a `true`. Les
        # 29 messages SAFE en direct (01/10 -> 17/10, 35 fills) n'ont pas le champ ; ils etaient TOUS mis en
        # quarantaine, d'ou 0 fill admissible et le NO_GO du labo. On ne devine pas pour autant : l'absence
        # n'est acceptee que si le collecteur, qui a vu la connexion, l'a AUSSI classe `is_snapshot: false`.
        # Absent des deux cotes, ou contradictoire : refus, comme avant.
        resume = record.get("parsed_summary")
        if not isinstance(resume, dict) or resume.get("is_snapshot") is not False:
            raise SafeBridgeError("Copy-Vault fill snapshot flag missing")
        fallback_is_snapshot = False
    elif drapeau is not False:
        raise SafeBridgeError("Copy-Vault fill snapshot flag invalid")
    fills = parser_message_userfills(
        message, vault=vault, received_at_ms=receive,
        receive_mono_ns=record.get("local_monotonic_ns"),
        connection_id=str(record.get("connection_id") or ""),
        fallback_is_snapshot=fallback_is_snapshot,
    )
    if (
        not fills
        or max(int(row["ts_ms"]) for row in fills) != exchange
        or any(row.get("isSnapshot") is not False for row in fills)
    ):
        raise SafeBridgeError("missing fills or mismatched exchange timestamp")
    if any(
        int(row["ts_ms"]) <= 0 or int(row["ts_ms"]) > receive
        or row.get("signe") not in (-1, 1)
        or not math.isfinite(float(row["px"])) or float(row["px"]) <= 0
        or not math.isfinite(float(row["sz"])) or float(row["sz"]) <= 0
        for row in fills
    ):
        raise SafeBridgeError("invalid or noncausal fill event")
    return fills, 0


def _historical_fills(record: dict[str, Any]) -> list[dict[str, Any]]:
    message, receive, exchange = _raw_envelope(record, "copy_vault_snapshot")
    data = message.get("data")
    vault = str(record.get("instrument") or "").strip().lower()
    provenance = record.get("provenance")
    if (
        message.get("channel") != "userFills"
        or not isinstance(data, dict)
        or data.get("isSnapshot") is not True
        or not vault
        or str(data.get("user") or "").lower() != vault
        or not isinstance(data.get("fills"), list)
        or not isinstance(provenance, dict)
    ):
        raise SafeBridgeError("invalid historical Copy-Vault snapshot envelope")
    source_id = str(record.get("source_id") or "")
    if source_id == "hyperliquid_public_userfills_backfill" and (
        provenance.get("historical_only") is not True
        or provenance.get("forward_evidence_allowed") is not False
        or provenance.get("transport") != "https"
    ):
        raise SafeBridgeError("REST fills lack historical-only provenance")
    normalized = parser_message_userfills(
        message,
        vault=vault,
        received_at_ms=receive,
        receive_mono_ns=record.get("local_monotonic_ns"),
        connection_id=str(record.get("connection_id") or ""),
    )
    raw_fills = data["fills"]
    if len(normalized) != len(raw_fills):
        raise SafeBridgeError("historical snapshot contains invalid or incomplete fills")
    if normalized and max(int(row["ts_ms"]) for row in normalized) != exchange:
        raise SafeBridgeError("historical snapshot exchange timestamp mismatch")
    if any(
        int(row["ts_ms"]) <= 0 or int(row["ts_ms"]) > receive
        or row.get("signe") not in (-1, 1)
        or not math.isfinite(float(row["px"])) or float(row["px"]) <= 0
        or not math.isfinite(float(row["sz"])) or float(row["sz"]) <= 0
        for row in normalized
    ):
        raise SafeBridgeError("invalid or noncausal historical fill")
    source = (
        "REST_BACKFILL"
        if source_id == "hyperliquid_public_userfills_backfill"
        else "WS_BOOTSTRAP"
    )
    return [
        {
            **row,
            "source": source,
            "isSnapshot": True,
            "is_snapshot": True,
            "observed_at_ms": None,
            "received_at_ms": receive,
            "source_id": source_id,
            "source_raw_sha256": record.get("raw_sha256"),
            "causal_forward_eligible": False,
        }
        for row in normalized
    ]


def _broad_state_snapshot(record: dict[str, Any]) -> dict[str, Any]:
    """Normalize one SAFE receive-time clearinghouseState for NAV-as-of only."""
    provenance = record.get("provenance")
    summary = record.get("parsed_summary")
    raw = record.get("raw_payload")
    receive = record.get("received_ts_ms")
    monotonic = record.get("local_monotonic_ns")
    if (
        record.get("schema_version") != "hypersmart.tick.v1"
        or record.get("source_id") != "hyperliquid_public_info"
        or record.get("channel") != "copy_vault_broad_state"
        or record.get("instrument") != "*"
        or record.get("event_kind") != "SNAPSHOT"
        or record.get("exchange_ts_ms") is not None
        or record.get("read_only") is not True
        or record.get("real_execution") is not False
        or type(receive) is not int or receive <= 0
        or type(monotonic) is not int or monotonic <= 0
        or not isinstance(provenance, dict)
        or provenance.get("url") != "https://api.hyperliquid.xyz/info"
        or provenance.get("network") != "mainnet"
        or provenance.get("access") != "read_only"
        or provenance.get("transport") != "https"
        or provenance.get("authenticated") is not False
        or provenance.get("request_type") != "clearinghouseState"
        or provenance.get("broad_sweep") is not True
        or provenance.get("timestamp_semantics") != "receive_observation_time_only"
        or type(provenance.get("request_send_wall_ms")) is not int
        or provenance["request_send_wall_ms"] <= 0
        or provenance.get("request_receive_wall_ms") != receive
        or provenance["request_send_wall_ms"] > receive
    ):
        raise SafeBridgeError("broad-state receive-only provenance is incomplete")
    if not isinstance(raw, str) or not raw or hashlib.sha256(raw.encode("utf-8")).hexdigest() != record.get("raw_sha256"):
        raise SafeBridgeError("broad-state raw payload hash mismatch")
    try:
        message = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise SafeBridgeError("invalid broad-state payload") from exc
    if not isinstance(message, dict):
        raise SafeBridgeError("broad-state payload is not an object")
    vault = message.get("vault")
    phase = message.get("phase")
    state = message.get("clearinghouseState")
    if (
        not isinstance(vault, str)
        or re.fullmatch(r"0x[0-9a-fA-F]{40}", vault) is None
        or phase not in {"START", "END"}
        or not isinstance(state, dict)
        or not isinstance(summary, dict)
        or summary.get("vault") != vault.lower()
    ):
        raise SafeBridgeError("broad-state identity or phase mismatch")
    snapshot = construire_portefeuille(
        state,
        user=vault,
        recv_ms=receive,
        source="SAFE_CLEARINGHOUSE_STATE",
    )
    nav = snapshot.get("nav_usd") if isinstance(snapshot, dict) else None
    summary_nav = summary.get("nav_usd")
    if (
        not isinstance(snapshot, dict)
        or isinstance(nav, bool)
        or not isinstance(nav, (int, float))
        or not math.isfinite(float(nav))
        or nav <= 0
        or isinstance(summary_nav, bool)
        or not isinstance(summary_nav, (int, float))
        or not math.isfinite(float(summary_nav))
        or not math.isclose(float(summary_nav), float(nav), rel_tol=1e-12, abs_tol=1e-9)
        or summary.get("phase") != phase
    ):
        raise SafeBridgeError("broad-state NAV or positions are invalid")
    snapshot.update({
        "ts_ms": receive,
        "source_id": record["source_id"],
        "source_phase": phase,
        "timestamp_semantics": "receive_observation_time_only",
        "causal_observation": True,
        "data_origin": "SAFE_VERIFIED",
        "read_only": True,
        "real_execution": False,
    })
    return snapshot


def _levels(side: Any, *, descending: bool) -> list[list[float]]:
    if not isinstance(side, list) or not side:
        raise SafeBridgeError("L2 side has no observed levels")
    output: list[list[float]] = []
    previous: float | None = None
    for entry in side[:5]:
        if not isinstance(entry, dict):
            raise SafeBridgeError("invalid L2 level format")
        try:
            px, sz = float(entry["px"]), float(entry["sz"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SafeBridgeError("invalid L2 price or size") from exc
        if (
            not math.isfinite(px) or not math.isfinite(sz) or px <= 0 or sz <= 0
            or (previous is not None and ((px >= previous) if descending else (px <= previous)))
        ):
            raise SafeBridgeError("nonpositive or unordered L2")
        output.append([px, sz])
        previous = px
    return output


def _book(record: dict[str, Any]) -> dict[str, Any]:
    message, receive, exchange = _raw_envelope(record, "copy_vault_l2")
    data = message.get("data")
    if message.get("channel") != "l2Book" or not isinstance(data, dict):
        raise SafeBridgeError("invalid L2 websocket envelope")
    coin = canonical_copy_vault_coin(record.get("instrument"))
    if (
        not coin or canonical_copy_vault_coin(data.get("coin")) != coin
        or data.get("time") != exchange
        or receive - exchange > MAX_TARGET_LAG_MS
    ):
        raise SafeBridgeError(
            "L2 missing identity, exchange timestamp or replay freshness"
        )
    sides = data.get("levels")
    if not isinstance(sides, list) or len(sides) != 2:
        raise SafeBridgeError("invalid L2 book sides")
    bids, asks = _levels(sides[0], descending=True), _levels(sides[1], descending=False)
    if bids[0][0] >= asks[0][0]:
        raise SafeBridgeError("crossed L2 market")
    capacity = min(
        sum(px * size for px, size in bids),
        sum(px * size for px, size in asks),
    )
    connection_id = record.get("connection_id")
    if connection_id is not None and (
        not isinstance(connection_id, str) or not connection_id.strip()
    ):
        raise SafeBridgeError("invalid L2 connection identity")
    parsed_summary = record.get("parsed_summary")
    summary_epoch = (
        parsed_summary.get("l2_gap_epoch")
        if isinstance(parsed_summary, dict)
        else None
    )
    record_epoch = record.get("l2_gap_epoch")
    if (
        summary_epoch is not None
        and record_epoch is not None
        and summary_epoch != record_epoch
    ):
        raise SafeBridgeError("conflicting L2 gap epoch fields")
    # TickDatasetWriter has carried the epoch inside parsed_summary; the local
    # L2 lane writes it at the record's top level. Preserve either authenticated
    # source field without synthesizing an epoch when older shards omit both.
    gap_epoch = summary_epoch if summary_epoch is not None else record_epoch
    if gap_epoch is not None and (type(gap_epoch) is not int or gap_epoch < 0):
        raise SafeBridgeError("invalid L2 gap epoch")
    result = {
        "schema_version": "hypersmart.copy_vault_l2.v1",
        "coin": coin,
        "bid": bids[0][0],
        "ask": asks[0][0],
        "bids5": bids,
        "asks5": asks,
        "source_bid_levels": len(sides[0]),
        "source_ask_levels": len(sides[1]),
        "capacity_usd": capacity,
        "received_at_ms": receive,
        "exchange_ts_ms": exchange,
        "source": "HYPERLIQUID_L2_WS",
        "data_origin": "REAL_OBSERVED",
        "causal_observation": True,
    }
    if connection_id is not None:
        result["connection_id"] = connection_id
    if gap_epoch is not None:
        result["l2_gap_epoch"] = gap_epoch
    return result


def _safe_registry_rows(
    recovery: Path, catalog_path: Path,
) -> tuple[
    str,
    list[tuple[str, int, str, tuple[int, int, int, int], str | None, str | None]],
    str,
]:
    restore, restore_report_sha256 = _read_json_with_digest(
        recovery / "RESTORE_REPORT.json"
    )
    unpack = _read_json(recovery / "UNPACK_REPORT.json")
    binding = restore.get("catalog_verification")
    classification = restore.get("classification")
    catalog = binding.get("source_index_sha256") if isinstance(binding, dict) else None
    unpack_mode = unpack.get("mode")
    selection_scope = unpack.get("selection_scope")
    unpack_scope = unpack.get("unpack_scope")
    certified_shards = unpack.get("certified_shards")
    unpack_scope_shards = unpack.get("unpack_scope_shards")
    unpacked_shards = unpack.get("unpacked_shards")
    streamable_shards = unpack.get("streamable_shards")
    counts_valid = (
        type(certified_shards) is int and certified_shards > 0
        and type(unpack_scope_shards) is int and 0 < unpack_scope_shards <= certified_shards
        and type(unpacked_shards) is int and 0 <= unpacked_shards <= unpack_scope_shards
        and type(streamable_shards) is int and streamable_shards == unpack_scope_shards
        and selection_scope in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}
        and unpack_scope in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}
        and (
            (unpack_scope == "ALL_SAFE_REPLAYABLE"
             and selection_scope == "ALL_SAFE_REPLAYABLE"
             and unpack_scope_shards == certified_shards)
            or unpack_scope == "COPY_VAULT_ONLY"
        )
    )
    if unpack_mode == "FULL_JSONL":
        unpack_contract_ok = (
            unpack.get("status") == "SAFE_UNPACK_COMPLETE"
            and unpack.get("physical_jsonl_available") is True
            and unpack.get("streamable_gzip_available") is True
            and unpack.get("replay_read_mode") == "JSONL"
            and counts_valid
            and unpacked_shards == unpack_scope_shards
        )
        source_read_mode = "JSONL"
    elif unpack_mode == "SEAL_ONLY":
        unpack_contract_ok = (
            unpack.get("status") == "SAFE_SEAL_CERTIFICATION_COMPLETE"
            and unpack.get("physical_jsonl_available") is False
            and unpack.get("streamable_gzip_available") is True
            and unpack.get("replay_read_mode") == "GZIP_STREAM"
            and counts_valid
            and unpacked_shards < unpack_scope_shards
        )
        source_read_mode = "GZIP_STREAM"
    else:
        unpack_contract_ok = False
        source_read_mode = "UNKNOWN"
    if (
        restore.get("repository") != "Rapt0r06300/hyperliquid-smart-wallet-observer"
        or restore.get("status") != "REPLAY_READY_COMPLETE"
        or not isinstance(classification, dict)
        or classification.get("materialization_complete") is not True
        or classification.get("failures") not in (None, [])
        or not unpack_contract_ok
        or unpack.get("catalog_index_sha256") != catalog
        or unpack.get("restore_report_sha256") != restore_report_sha256
        or not isinstance(catalog, str) or len(catalog) != 64
    ):
        raise SafeBridgeError("AlinaSync SAFE restoration and extraction are not certified")
    active_catalog: dict[str, tuple[int, str, str, str, str]] | None = None
    if unpack.get("unpack_scope") == "COPY_VAULT_ONLY":
        try:
            from tools.unpack_verified_safe import PREFIXE_ACTIF, _catalog_safe_bytes
        except ModuleNotFoundError:
            from unpack_verified_safe import PREFIXE_ACTIF, _catalog_safe_bytes
        selection, _families = _catalog_safe_bytes(
            catalog_path, recovery, catalog, family_prefix=PREFIXE_ACTIF,
            include_metadata=True,
        )
        active_catalog = {}
        for shard, identity in selection.items():
            if len(identity) != 5:
                raise SafeBridgeError("active SAFE catalog row lacks source identity")
            size, sha, dataset_id, family, release_tag = identity
            active_catalog[shard.relative_to(recovery).as_posix()] = (
                int(size), str(sha), str(dataset_id), str(family), str(release_tag),
            )
        if not active_catalog:
            raise SafeBridgeError("active-family catalog selection is empty or ambiguous")
    if (
        catalog_path.is_symlink() or not catalog_path.is_file()
        or _digest(catalog_path) != catalog
    ):
        raise SafeBridgeError("active DATA_INDEX changed; synchronize AlinaSync before research")
    db_path = recovery / "SAFE_SHARDS.sqlite3"
    if db_path.is_symlink() or not db_path.is_file():
        raise SafeBridgeError("missing SAFE_SHARDS registry")
    try:
        # `with sqlite3.connect(...)` ne FERME PAS la connexion : il ne fait que commit/rollback.
        # Verifie le 20/11/2026 sur Python 3.14.2 / sqlite 3.50.4 -- la connexion repond encore
        # apres le bloc. Sous Windows un handle ouvert maintient un verrou sur le .db et ses
        # -wal/-shm, et le contrat exige de gerer << fichiers verrouilles, SQLite actif >>.
        # `closing(...)` ferme pour de vrai. (Gravite faible ici : lecture `mode=ro` dans une
        # fonction courte, donc le compteur de references fermait a la sortie -- mais le piege
        # se declencherait des qu une ligne serait ajoutee apres le bloc.)
        # ATTENTION si on copie ce motif : `with sqlite3.connect(...)` COMMIT en sortie, pas
        # `closing()`. C est sans effet ici (les trois connexions sont en `mode=ro`, il n y a rien
        # a committer) ; sur une connexion en ECRITURE il faut LES DEUX :
        #     with closing(sqlite3.connect(p)) as c, c:   # ferme ET commit
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            metadata = dict(db.execute(
                "SELECT key, value FROM safe_shard_registry_meta "
                "WHERE key IN ('run_status','active_catalog_sha256')"
            ))
            if metadata.get("run_status") != "COMPLETE" or metadata.get("active_catalog_sha256") != catalog:
                raise SafeBridgeError("SAFE registry does not match final catalog")
            query = (
                "SELECT relative_path, bytes, sha256, stat_dev, stat_ino, "
                "stat_mtime_ns, stat_ctime_ns FROM current_safe_shards"
            )
            if active_catalog is None:
                raw = db.execute(query + " ORDER BY relative_path").fetchall()
                registry_count = len(raw)
            else:
                # Verify global parity with an index-only count, then fetch the
                # active shards by the registry's (dataset_id, release_tag) PK.
                # A prior cursor walk materialized/decoded all ~1.8M SAFE rows
                # for the same result; the active branch should only touch the
                # compact active index plus the selected Copy-Vault rows.
                raw = []
                registry_count = int(db.execute(
                    "SELECT COUNT(*) FROM current_safe_shards"
                ).fetchone()[0])
                active_query = query + " WHERE dataset_id=? AND release_tag=?"
                for relative, expected_row in sorted(active_catalog.items()):
                    expected_size, expected_sha, dataset_id, family, release_tag = expected_row
                    row = db.execute(active_query, (dataset_id, release_tag)).fetchone()
                    if row is None:
                        raise SafeBridgeError(f"SAFE catalog shard is absent from registry: {relative}")
                    if (
                        str(row[0]).replace(chr(92), "/") != relative
                        or int(row[1]) != expected_size
                        or str(row[2]).lower() != expected_sha
                    ):
                        raise SafeBridgeError(
                            f"SAFE registry identity differs from catalog: {relative}"
                        )
                    raw.append((*row, dataset_id, family))
    except sqlite3.Error as exc:
        raise SafeBridgeError("unreadable SAFE_SHARDS registry") from exc
    expected = classification.get("usable_shards")
    if (
        type(expected) is not int
        or expected <= 0
        or registry_count != expected
        or (active_catalog is None and len(raw) != expected)
        or type(unpack.get("certified_shards")) is not int
        or unpack.get("certified_shards") != expected
    ):
        raise SafeBridgeError("SAFE archive, extraction and registry shard counts disagree")
    # 23/11/2026 : le deballage se limite aux familles ACTIVES (copy_vault_*) ; le registre complet
    # vient d'etre controle ci-dessus, on ne lit ensuite que ce qui a ete deballe. Avant, le pont
    # parcourait les 1 792 577 shards (deux empreintes chacun) pour en ecarter 99 %.
    expected_scope = len(active_catalog) if active_catalog is not None else expected
    expected_unpack_scope = "COPY_VAULT_ONLY" if active_catalog is not None else "ALL_SAFE_REPLAYABLE"
    if (
        len(raw) != expected_scope
        or unpack_scope != expected_unpack_scope
        or unpack_scope_shards != expected_scope
        or (source_read_mode == "JSONL" and unpacked_shards != expected_scope)
        or (source_read_mode == "GZIP_STREAM" and streamable_shards != expected_scope)
    ):
        raise SafeBridgeError("active-family SAFE shards and their extraction disagree")
    return catalog, [
        (
            str(row[0]), int(row[1]), str(row[2]), tuple(int(v) for v in row[3:7]),
            str(row[7]) if len(row) > 7 else None,
            str(row[8]) if len(row) > 8 else None,
        )
        for row in raw
    ], source_read_mode


def _bind_safe_source(
    row: dict[str, Any], *, catalog_sha256: str, shard_relative_path: str,
    shard_sha256: str, dataset_id: str | None, family: str | None,
    source_record: dict[str, Any], source_line: bytes, line_number: int,
    jsonl_sha256: str,
) -> dict[str, Any]:
    """Bind a normalized row to the exact SAFE catalog shard and source frame."""
    row.update({
        "source_quality_status": "SAFE",
        "source_manifest_verified": True,
        "source_replay_compatible": True,
        "source_catalog_sha256": catalog_sha256,
        "source_shard_sha256": shard_sha256,
        "source_shard_relative_path": shard_relative_path,
        "source_jsonl_sha256": jsonl_sha256,
        "source_frame_number": line_number,
        "source_frame_sha256": hashlib.sha256(source_line).hexdigest(),
        "source_raw_sha256": source_record.get("raw_sha256"),
    })
    if dataset_id:
        row["source_dataset_id"] = dataset_id
    if family:
        row["source_family"] = family
    return row


def _dataset_id_from_safe_path(relative: str) -> str | None:
    """Recover only reversible dataset IDs from AlinaSync's safe archive path."""
    parts = PurePosixPath(relative).parts
    if (
        len(parts) != 4 or parts[:2] != ("usable", "shards")
        or not parts[3].endswith(".jsonl.gz")
    ):
        return None
    candidate = parts[3][:-len(".jsonl.gz")]
    sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", candidate).strip("._")
    if candidate and len(candidate) <= 200 and sanitized == candidate:
        return candidate
    return None


def build_safe_copy_workspace(
    root: Path,
    *,
    recovery_dir: Path | None = None,
    catalog_path: Path | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    git_head_sha = _git_head_sha(root)
    recovery = (
        Path(recovery_dir).resolve()
        if recovery_dir is not None
        else root / "runtime" / "recovery" / "full"
    )
    active_catalog_path = (
        Path(catalog_path).resolve()
        if catalog_path is not None
        else root / "catalog" / "DATA_INDEX.json"
    )
    catalog, registry, reported_read_mode = _safe_registry_rows(
        recovery, active_catalog_path
    )
    parent = root / "runtime" / "research_lab" / "copy_vault_safe"
    if parent.is_symlink():
        raise SafeBridgeError("unsafe Copy-Vault workspace parent")
    parent.mkdir(parents=True, exist_ok=True)
    bridge_schema = "hypersmart.dataset_selection_provenance.v7"
    selection = hashlib.sha256()
    selection.update(bridge_schema.encode("ascii") + b"\0" + catalog.encode("ascii"))
    # A schema change gets a new immutable artifact directory instead of
    # conflicting with a prior result built from the same SAFE inputs.
    stage = Path(tempfile.mkdtemp(prefix=".copy-safe-", dir=parent))
    destination = stage / "runtime" / "data"
    destination.mkdir(parents=True)
    proof_dir = stage / "runtime" / "reports" / "datasets"
    proof_dir.mkdir(parents=True)
    decisions_path = proof_dir / "SAFE_INPUT_DECISIONS.jsonl"
    paths = {
        "copy_vault_fills": destination / "vault_fills_live.jsonl",
        "copy_vault_snapshot": destination / "vault_fills.jsonl",
        "copy_vault_broad_state": destination / "vault_snapshots.jsonl",
        "copy_vault_l2": destination / "copy_vault_l2_tape.jsonl",
    }
    counts = {
        "copy_vault_fills": 0,
        "copy_vault_snapshot": 0,
        "copy_vault_broad_state": 0,
        "snapshot_nav_observations": 0,
        "historical_fill_observations": 0,
        "copy_vault_l2": 0,
        "snapshots_excluded_from_forward": 0,
    }
    inputs: list[dict[str, Any]] = []
    decision_reasons: Counter[str] = Counter()
    decision_totals = {"rows": 0, "quarantined": 0, "scope_excluded": 0}
    source_read_modes: Counter[str] = Counter()
    verified_unpacked_bytes = 0
    verified_streamed_bytes = 0
    total = len(registry)
    processed_shards = 0
    try:
        with (
            paths["copy_vault_fills"].open("w", encoding="utf-8", newline="\n") as fill_out,
            paths["copy_vault_snapshot"].open("w", encoding="utf-8", newline="\n") as history_out,
            paths["copy_vault_broad_state"].open("w", encoding="utf-8", newline="\n") as snapshot_out,
            paths["copy_vault_l2"].open("w", encoding="utf-8", newline="\n") as l2_out,
            decisions_path.open("w", encoding="utf-8", newline="\n") as decisions_out,
        ):
            def record_decision(
                *, decision: str, reason_code: str, reason: str,
                relative: str, archive_sha: str, jsonl_sha: str,
                line_number: int, line: bytes,
            ) -> None:
                decisions_out.write(json.dumps({
                    "schema": "hypersmart.copy_vault_safe_input_decision.v1",
                    "decision": decision,
                    "reason_code": reason_code,
                    "reason": reason,
                    "source_relative_path": relative,
                    "source_archive_sha256": archive_sha,
                    "source_jsonl_sha256": jsonl_sha,
                    "line_number": line_number,
                    "frame_sha256": hashlib.sha256(line).hexdigest(),
                    "frame_bytes": len(line),
                }, sort_keys=True, allow_nan=False) + "\n")
                decision_totals["rows"] += 1
                decision_totals[
                    "quarantined" if decision == "QUARANTINE" else "scope_excluded"
                ] += 1
                decision_reasons[reason_code] += 1

            for i, (
                relative, size, sha, stat_identity, dataset_id, catalog_family,
            ) in enumerate(registry, 1):
                processed_shards = i
                archive, plain, seal_path = _safe_paths(recovery, relative)
                # L extraction (plain) n est plus EXIGEE : le sceau prouve le JSONL, et on sait
                # le recalculer en flux depuis l archive. Elle reste utilisee si presente.
                if not archive.is_file() or not seal_path.is_file():
                    raise SafeBridgeError(f"missing registered SAFE shard: {relative}")
                stat = archive.stat()
                if (
                    (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns) != stat_identity
                    or stat.st_size != size
                ):
                    raise SafeBridgeError(f"registered SAFE shard was modified: {relative}")
                # The report says what the previous unpack selected. This run records
                # what it actually reads, pinned once per shard so appearance or
                # removal of a JSONL cannot silently change the provenance mid-run.
                shard_read_mode = "JSONL" if plain.is_file() else "GZIP_STREAM"
                seal = _read_json(seal_path)
                if (
                    seal.get("schema") != "alina.safe_jsonl_proof.v1"
                    or seal.get("compressed_sha256") != sha
                    or _digest(archive) != sha
                    or not isinstance(seal.get("jsonl_sha256"), str)
                    or re.fullmatch(r"[0-9a-f]{64}", seal["jsonl_sha256"]) is None
                    or type(seal.get("jsonl_bytes")) is not int
                    or seal["jsonl_bytes"] <= 0
                ):
                    raise SafeBridgeError(f"SAFE archive proof mismatch: {relative}")
                plain_stat = plain.stat() if shard_read_mode == "JSONL" else None
                for identity in (relative, sha, str(seal["jsonl_sha256"])):
                    selection.update(identity.encode("utf-8") + b"\0")
                rows = admitted_frames = quarantined_frames = 0
                scope_excluded_frames = admitted_raw_bytes = 0
                jsonl_digest = hashlib.sha256()
                jsonl_bytes = 0
                channel = None
                deferred_source_error = None
                with _jsonl_ouvert(archive, plain, mode=shard_read_mode) as stream:
                    for line_number, line in enumerate(stream, 1):
                        rows += 1
                        jsonl_digest.update(line)
                        jsonl_bytes += len(line)
                        if deferred_source_error is not None:
                            continue
                        try:
                            record = _source_record(line)
                        except SafeBridgeError as exc:
                            deferred_source_error = exc
                            continue
                        record_channel = record.get("channel")
                        if catalog_family and record_channel != catalog_family:
                            deferred_source_error = SafeBridgeError(
                                f"SAFE catalog family/channel mismatch: {relative}"
                            )
                            continue
                        source_dataset_id = dataset_id or _dataset_id_from_safe_path(relative)
                        source_family = catalog_family or str(record_channel or "") or None
                        if rows == 1:
                            channel = record_channel
                        if record_channel != channel:
                            deferred_source_error = SafeBridgeError(
                                f"mixed channel in SAFE shard: {relative}"
                            )
                            continue
                        if record_channel not in paths:
                            record_decision(
                                decision="SCOPE_EXCLUDED",
                                reason_code="CHANNEL_NOT_CONSUMED_BY_ECONOMIC_BRIDGE",
                                reason=f"channel {record_channel!r} is outside this bridge's input contract",
                                relative=relative, archive_sha=sha,
                                jsonl_sha=str(seal["jsonl_sha256"]),
                                line_number=line_number, line=line,
                            )
                            scope_excluded_frames += 1
                            continue
                        if record_channel == "copy_vault_fills":
                            try:
                                normalized, excluded = _fills(record)
                            except SafeBridgeError as exc:
                                record_decision(
                                    decision="QUARANTINE",
                                    reason_code="FILL_REPLAY_CONTRACT_REJECTED",
                                    reason=str(exc),
                                    relative=relative, archive_sha=sha,
                                    jsonl_sha=str(seal["jsonl_sha256"]),
                                    line_number=line_number, line=line,
                                )
                                quarantined_frames += 1
                                continue
                            counts["snapshots_excluded_from_forward"] += excluded
                            for fill in normalized:
                                fill["isSnapshot"] = False
                                fill["is_snapshot"] = False
                                if "closedPnl" in fill:
                                    fill["closed_pnl"] = fill["closedPnl"]
                                _bind_safe_source(
                                    fill, catalog_sha256=catalog,
                                    shard_relative_path=relative, shard_sha256=sha,
                                    dataset_id=source_dataset_id, family=source_family,
                                    source_record=record, source_line=line,
                                    line_number=line_number,
                                    jsonl_sha256=str(seal["jsonl_sha256"]),
                                )
                                fill_out.write(json.dumps(fill, sort_keys=True, allow_nan=False) + "\n")
                            counts[record_channel] += len(normalized)
                        elif record_channel == "copy_vault_snapshot":
                            try:
                                normalized = _historical_fills(record)
                            except SafeBridgeError as exc:
                                record_decision(
                                    decision="QUARANTINE",
                                    reason_code="SNAPSHOT_REPLAY_CONTRACT_REJECTED",
                                    reason=str(exc),
                                    relative=relative, archive_sha=sha,
                                    jsonl_sha=str(seal["jsonl_sha256"]),
                                    line_number=line_number, line=line,
                                )
                                quarantined_frames += 1
                                continue
                            for fill in normalized:
                                _bind_safe_source(
                                    fill, catalog_sha256=catalog,
                                    shard_relative_path=relative, shard_sha256=sha,
                                    dataset_id=source_dataset_id, family=source_family,
                                    source_record=record, source_line=line,
                                    line_number=line_number,
                                    jsonl_sha256=str(seal["jsonl_sha256"]),
                                )
                                history_out.write(json.dumps(fill, sort_keys=True, allow_nan=False) + "\n")
                            counts[record_channel] += 1
                            counts["historical_fill_observations"] += len(normalized)
                        elif record_channel == "copy_vault_broad_state":
                            try:
                                snapshot = _broad_state_snapshot(record)
                            except SafeBridgeError as exc:
                                record_decision(
                                    decision="QUARANTINE",
                                    reason_code="BROAD_STATE_NAV_CONTRACT_REJECTED",
                                    reason=str(exc),
                                    relative=relative, archive_sha=sha,
                                    jsonl_sha=str(seal["jsonl_sha256"]),
                                    line_number=line_number, line=line,
                                )
                                quarantined_frames += 1
                                continue
                            _bind_safe_source(
                                snapshot, catalog_sha256=catalog,
                                shard_relative_path=relative, shard_sha256=sha,
                                dataset_id=source_dataset_id, family=source_family,
                                source_record=record, source_line=line,
                                line_number=line_number,
                                jsonl_sha256=str(seal["jsonl_sha256"]),
                            )
                            snapshot_out.write(
                                json.dumps(snapshot, sort_keys=True, allow_nan=False) + "\n"
                            )
                            counts[record_channel] += 1
                            counts["snapshot_nav_observations"] += 1
                        else:
                            try:
                                book = _book(record)
                            except SafeBridgeError as exc:
                                record_decision(
                                    decision="QUARANTINE",
                                    reason_code="L2_REPLAY_CONTRACT_REJECTED",
                                    reason=str(exc),
                                    relative=relative, archive_sha=sha,
                                    jsonl_sha=str(seal["jsonl_sha256"]),
                                    line_number=line_number, line=line,
                                )
                                quarantined_frames += 1
                                continue
                            _bind_safe_source(
                                book, catalog_sha256=catalog,
                                shard_relative_path=relative, shard_sha256=sha,
                                dataset_id=source_dataset_id, family=source_family,
                                source_record=record, source_line=line,
                                line_number=line_number,
                                jsonl_sha256=str(seal["jsonl_sha256"]),
                            )
                            l2_out.write(json.dumps(book, sort_keys=True, allow_nan=False) + "\n")
                            counts[record_channel] += 1
                        admitted_frames += 1
                        admitted_raw_bytes += len(line)
                if not rows:
                    raise SafeBridgeError(f"empty SAFE shard: {relative}")
                if (jsonl_digest.hexdigest(), jsonl_bytes) != (
                    seal.get("jsonl_sha256"), seal.get("jsonl_bytes")
                ):
                    raise SafeBridgeError(f"SAFE shard byte proof mismatch: {relative}")
                if deferred_source_error is not None:
                    raise deferred_source_error
                archive_after = archive.stat()
                if (
                    (archive_after.st_dev, archive_after.st_ino,
                     archive_after.st_mtime_ns, archive_after.st_ctime_ns) != stat_identity
                    or archive_after.st_size != size
                ):
                    raise SafeBridgeError(f"registered SAFE shard changed during read: {relative}")
                if plain_stat is not None:
                    plain_after = plain.stat()
                    if (
                        (plain_after.st_dev, plain_after.st_ino,
                         plain_after.st_mtime_ns, plain_after.st_ctime_ns)
                        != (plain_stat.st_dev, plain_stat.st_ino,
                            plain_stat.st_mtime_ns, plain_stat.st_ctime_ns)
                        or plain_after.st_size != jsonl_bytes
                    ):
                        raise SafeBridgeError(f"verified extracted JSONL changed during read: {plain}")
                inputs.append({
                    "relative_path": relative, "sha256": sha,
                    "jsonl_sha256": jsonl_digest.hexdigest(), "jsonl_bytes": jsonl_bytes,
                    "read_mode": shard_read_mode,
                    "channel": channel, "frames": rows,
                    "admitted_frames": admitted_frames,
                    "quarantined_frames": quarantined_frames,
                    "scope_excluded_frames": scope_excluded_frames,
                    "admitted_jsonl_bytes": admitted_raw_bytes,
                })
                source_read_modes[shard_read_mode] += 1
                if shard_read_mode == "JSONL":
                    verified_unpacked_bytes += jsonl_bytes
                else:
                    verified_streamed_bytes += jsonl_bytes
                if i % 100 == 0 or i == total:
                    print(
                        f"ALINA_COPY_SAFE_PROGRESS={i}/{total} "
                        f"admitted_shards={sum(bool(row['admitted_frames']) for row in inputs)} "
                        f"quarantined={decision_totals['quarantined']} "
                        f"scope_excluded={decision_totals['scope_excluded']}",
                        flush=True,
                    )
        if not counts["copy_vault_fills"] or not counts["copy_vault_l2"]:
            missing = []
            if not counts["copy_vault_fills"]:
                missing.append("no causal live fills")
            if not counts["copy_vault_l2"]:
                missing.append("no replay-admissible L2")
            raise SafeBridgeError(
                "; ".join(missing)
                + f" (fills={counts['copy_vault_fills']}, L2={counts['copy_vault_l2']}, "
                + f"quarantined={decision_totals['quarantined']}, "
                + f"scope_excluded={decision_totals['scope_excluded']})"
            )
        digest = selection.hexdigest()
        source_read_mode = (
            next(iter(source_read_modes))
            if len(source_read_modes) == 1
            else "MIXED" if source_read_modes else "UNKNOWN"
        )
        outputs = {
            name: {"path": "runtime/data/" + path.name,
                   "sha256": _digest(path), "bytes": path.stat().st_size}
            for name, path in paths.items()
        }
        decisions = {
            "path": "runtime/reports/datasets/SAFE_INPUT_DECISIONS.jsonl",
            "sha256": _digest(decisions_path),
            "bytes": decisions_path.stat().st_size,
            "rows": decision_totals["rows"],
            "quarantined": decision_totals["quarantined"],
            "scope_excluded": decision_totals["scope_excluded"],
            "reasons": dict(sorted(decision_reasons.items())),
        }
        admitted_inputs = [row for row in inputs if row["admitted_frames"]]
        provenance = {
            "schema": bridge_schema,
            "git_sha": git_head_sha,
            "source_kind": (
                "alina-sync-safe-unpacked"
                if source_read_mode == "JSONL"
                else "alina-sync-safe-seals"
                if source_read_mode == "GZIP_STREAM"
                else "alina-sync-safe-mixed"
            ),
            "source_read_mode": source_read_mode,
            "reported_read_mode": reported_read_mode,
            "source_repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
            "catalog_sha256": catalog,
            "selection_digest": digest,
            "selected_files": len(admitted_inputs),
            "verified_safe_input_shards": len(inputs),
            "selected_raw_bytes": sum(row["admitted_jsonl_bytes"] for row in admitted_inputs),
            "verified_unpacked_bytes": verified_unpacked_bytes,
            "verified_streamed_bytes": verified_streamed_bytes,
            "source_read_mode_shards": dict(sorted(source_read_modes.items())),
            "safe_input_shards": inputs,
            "input_decisions": decisions,
            "outputs": outputs,
            "counts": counts,
            "paper_read_only": True,
            "real_execution": False,
            "snapshot_fills_train_only": True,
            "snapshot_fills_excluded_from_forward": True,
            "economic_proof": False,
        }
        provenance_path = proof_dir / "SELECTION_PROVENANCE.json"
        provenance_path.write_text(
            json.dumps(provenance, sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )
        final = parent / digest[:24]
        if final.exists():
            existing = _read_json(final / "runtime" / "reports" / "datasets" / "SELECTION_PROVENANCE.json")
            decision_output = final / decisions["path"]
            if (
                existing != provenance
                or any(_digest(final / row["path"]) != row["sha256"] for row in outputs.values())
                or _digest(decision_output) != decisions["sha256"]
            ):
                raise SafeBridgeError("existing Copy-Vault workspace is inconsistent")
            shutil.rmtree(stage)
        else:
            os.replace(stage, final)
        return {
            "status": "SAFE_COPY_WORKSPACE_READY", "workspace": str(final),
            "catalog_sha256": catalog, "selected_shards": len(admitted_inputs),
            "counts": counts, "outputs": outputs, "input_decisions": decisions,
            "source_read_mode": source_read_mode,
            "reported_read_mode": reported_read_mode,
            "verified_unpacked_bytes": verified_unpacked_bytes,
            "verified_streamed_bytes": verified_streamed_bytes,
            "source_read_mode_shards": dict(sorted(source_read_modes.items())),
            "economic_proof": False,
        }
    except Exception as exc:
        diagnostic_path = None
        try:
            diagnostic_root = parent / "diagnostics"
            diagnostic_root.mkdir(parents=True, exist_ok=True)
            diagnostic_dir = Path(tempfile.mkdtemp(prefix="no-go-", dir=diagnostic_root))
            ledger_copy = diagnostic_dir / "SAFE_INPUT_DECISIONS.jsonl"
            if decisions_path.is_file():
                shutil.copy2(decisions_path, ledger_copy)
                # 21/11/2026 -- MEME CHAMP, MEME SENS. La branche GO ecrit un chemin
                # RELATIF AU DEPOT ("runtime/reports/datasets/SAFE_INPUT_DECISIONS.jsonl")
                # tandis que cette branche n ecrivait que le nom NU. Un lecteur qui resout
                # `path` depuis la racine conclut << fichier absent >> alors que la preuve
                # est bien la : je m y suis fait prendre moi-meme en relisant un NO_GO.
                # Un champ qui signifie deux choses selon la branche est un piege a
                # diagnostic. La conversion est GARDEE : nous sommes DEJA dans le
                # gestionnaire qui ecrit le diagnostic, donc y lever une exception
                # detruirait la seule trace du refus.
                try:
                    chemin_des_decisions = ledger_copy.relative_to(root).as_posix()
                except ValueError:
                    chemin_des_decisions = ledger_copy.as_posix()
                decision_artifact = {
                    "path": chemin_des_decisions,
                    "sha256": _digest(ledger_copy),
                    "bytes": ledger_copy.stat().st_size,
                    "rows": decision_totals["rows"],
                    "quarantined": decision_totals["quarantined"],
                    "scope_excluded": decision_totals["scope_excluded"],
                    "reasons": dict(sorted(decision_reasons.items())),
                }
            else:
                decision_artifact = {
                    "path": None, "sha256": None, "bytes": 0,
                    "rows": 0, "quarantined": 0, "scope_excluded": 0,
                    "reasons": {},
                }
            diagnostic = {
                "schema": "hypersmart.copy_vault_safe_no_go.v1",
                "status": "SAFE_COPY_NO_GO",
                "git_sha": git_head_sha,
                "catalog_sha256": catalog,
                "processed_shards": processed_shards,
                "total_shards": total,
                "verified_safe_input_shards": len(inputs),
                "counts": counts,
                "input_decisions": decision_artifact,
                "error": str(exc),
                "paper_read_only": True,
                "real_execution": False,
                "economic_proof": False,
            }
            temporary = diagnostic_dir / "NO_GO.json.partial"
            diagnostic_path = diagnostic_dir / "NO_GO.json"
            temporary.write_text(
                json.dumps(diagnostic, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
            temporary.replace(diagnostic_path)
        except OSError:
            diagnostic_path = None
        if stage.exists():
            shutil.rmtree(stage)
        if diagnostic_path is not None:
            raise SafeBridgeError(
                f"{exc}; diagnostic={diagnostic_path}"
            ) from exc
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument(
        "--recovery-dir",
        help=(
            "Exact SAFE recovery directory to audit; defaults to "
            "<root>/runtime/recovery/full."
        ),
    )
    parser.add_argument(
        "--catalog-path",
        help=(
            "Exact DATA_INDEX.json bound to --recovery-dir; defaults to "
            "<root>/catalog/DATA_INDEX.json."
        ),
    )
    args = parser.parse_args(argv)
    try:
        result = build_safe_copy_workspace(
            Path(args.root),
            recovery_dir=Path(args.recovery_dir) if args.recovery_dir else None,
            catalog_path=Path(args.catalog_path) if args.catalog_path else None,
        )
    except (SafeBridgeError, OSError, ValueError, TypeError) as exc:
        print(f"SAFE_COPY_NO_GO: {exc}", flush=True)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
