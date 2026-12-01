"""Regression tests for per-shard AlinaSync visibility in the manual certificate scan."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import sqlite3
from pathlib import Path

from hl_observer.datasets import recensement_donnees as R
from tools.restore_alina import _safe_component


def _write_bound_alinasync(root: Path, *, content: bytes = b'{"event":"verified"}\n') -> tuple[Path, str]:
    compressed = gzip.compress(content, mtime=0)
    row = {
        "dataset_id": "dataset-1",
        "release_tag": "release-1",
        "family": "copy_vault_fills",
        "quality_status": "SAFE",
        "replay_compatible": True,
        "validation_allowed": True,
        "asset_verified": True,
        "bytes": len(compressed),
        "sha256": hashlib.sha256(compressed).hexdigest(),
    }
    catalog_path = root / "catalog/DATA_INDEX.json"
    catalog_path.parent.mkdir(parents=True)
    catalog_path.write_text(json.dumps({"schema": "alina.data_index.v2", "shards": [row]}),
                            encoding="utf-8")
    catalog_sha = hashlib.sha256(catalog_path.read_bytes()).hexdigest()

    recovery = root / "runtime/recovery/full"
    recovery.mkdir(parents=True)
    restore = {
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "status": "REPLAY_READY_COMPLETE",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "selection_families": ["copy_vault_fills"],
        "source_inventory_sha256": "c" * 64,
        "catalog_verification": {"source_index_sha256": catalog_sha},
        "classification": {
            "materialization_complete": True,
            "failures": [],
            "usable_shards": 1,
            "usable_bytes": len(compressed),
        },
    }
    (recovery / "RESTORE_REPORT.json").write_text(json.dumps(restore), encoding="utf-8")

    relative = Path("usable/shards") / _safe_component(row["release_tag"]) / (
        f"{_safe_component(row['dataset_id'])}.jsonl.gz"
    )
    shard = recovery / relative
    shard.parent.mkdir(parents=True)
    shard.write_bytes(compressed)
    identity = shard.stat()
    unpacked = recovery / "usable/unpacked/release-1/dataset-1.jsonl"
    unpacked.parent.mkdir(parents=True)
    unpacked.write_bytes(content)
    (unpacked.with_name(unpacked.name + ".alina.json")).write_text(json.dumps({
        "schema": "alina.safe_jsonl_proof.v1",
        "compressed_sha256": row["sha256"],
        "jsonl_sha256": hashlib.sha256(content).hexdigest(),
        "jsonl_bytes": len(content),
    }), encoding="utf-8")

    database = sqlite3.connect(recovery / "SAFE_SHARDS.sqlite3")
    database.executescript(
        """
        CREATE TABLE safe_shards (
            dataset_id TEXT NOT NULL, release_tag TEXT NOT NULL, relative_path TEXT NOT NULL,
            bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, stat_dev TEXT NOT NULL,
            stat_ino TEXT NOT NULL, stat_mtime_ns TEXT NOT NULL, stat_ctime_ns TEXT NOT NULL,
            catalog_sha256 TEXT NOT NULL, validation_owner TEXT NOT NULL,
            quality_status TEXT NOT NULL, replayable INTEGER NOT NULL,
            backtestable INTEGER NOT NULL, catalog_active INTEGER NOT NULL,
            verified_at_ns INTEGER NOT NULL, PRIMARY KEY(dataset_id, release_tag)
        );
        CREATE TABLE safe_shard_registry_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE VIEW current_safe_shards AS SELECT * FROM safe_shards
          WHERE catalog_active=1 AND validation_owner='ALINA_SYNC' AND quality_status='SAFE'
            AND replayable=1 AND backtestable=1;
        """
    )
    database.execute("PRAGMA user_version=3")
    database.execute(
        """INSERT INTO safe_shards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            row["dataset_id"], row["release_tag"], relative.as_posix(), row["bytes"], row["sha256"],
            str(identity.st_dev), str(identity.st_ino), str(identity.st_mtime_ns),
            str(identity.st_ctime_ns), catalog_sha, "ALINA_SYNC", "SAFE", 1, 1, 1, 1,
        ),
    )
    database.executemany(
        "INSERT INTO safe_shard_registry_meta(key, value) VALUES (?, ?)",
        (("run_status", "COMPLETE"), ("active_catalog_sha256", catalog_sha)),
    )
    database.commit()
    database.close()
    return shard, catalog_sha


def _write_unpack_sync_receipts(root: Path, catalog_sha: str) -> dict:
    from hl_observer.datasets.alina_unpack_contract import unpack_report_contract

    recovery = root / "runtime/recovery/full"
    restore_bytes = (recovery / "RESTORE_REPORT.json").read_bytes()
    restore = json.loads(restore_bytes)
    unpack = {
        "schema": "alina.safe_unpack_report.v1",
        "status": "SAFE_UNPACK_COMPLETE", "mode": "FULL_JSONL",
        "selection_scope": "ALL_SAFE_REPLAYABLE",
        "physical_jsonl_available": True, "replay_read_mode": "JSONL",
        "streamable_gzip_available": True, "catalog_index_sha256": catalog_sha,
        "certified_shards": 1, "unpacked_shards": 1,
        "unpack_scope": "ALL_SAFE_REPLAYABLE", "unpack_scope_shards": 1,
        "streamable_shards": 1,
        "restore_report_sha256": hashlib.sha256(restore_bytes).hexdigest(),
    }
    unpack_bytes = json.dumps(unpack).encode("utf-8")
    (recovery / "UNPACK_REPORT.json").write_bytes(unpack_bytes)
    sync = {
        "schema": "alina.main_sync.v1",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "branch": "main", "status": "REPLAY_READY_COMPLETE",
        "restore_report_status": "REPLAY_READY_COMPLETE",
        "restore_report": "RESTORE_REPORT.json",
        "restore_report_sha256": hashlib.sha256(restore_bytes).hexdigest(),
        "source_inventory_sha256": restore["source_inventory_sha256"],
        "catalog_index_sha256": catalog_sha,
        "selection_scope": restore["selection_scope"],
        "safe_replayable_shards": 1, "unpack_requested": True,
        "unpack_report": "UNPACK_REPORT.json",
        "unpack_report_sha256": hashlib.sha256(unpack_bytes).hexdigest(),
        **unpack_report_contract(unpack),
    }
    (recovery / "SYNC_REPORT.json").write_text(json.dumps(sync), encoding="utf-8")
    return {
        "safe_gzip_fichiers": 1,
        "safe_gzip_octets": (recovery / "usable/shards/release-1/dataset-1.jsonl.gz").stat().st_size,
        "safe_gzip_partiels": 0,
        "jsonl_fichiers": 1, "preuves_fichiers": 1,
        "jsonl_sans_preuve": 0, "preuves_sans_jsonl": 0,
        "fichiers_partiels": 0, "preuves_invalides": 0,
        "jsonl_octets_incoherents": 0, "jsonl_sha_differents": 0, "jsonl_sha_erreurs": 0,
    }


def test_certificateur_reconcilie_identite_par_shard_sans_rehash(tmp_path):
    _, catalog_sha = _write_bound_alinasync(tmp_path)

    report = R._auditer_catalogue_safe(tmp_path)

    assert report["statut"] == "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES"
    identity = report["alinasync_identites_par_shard"]
    assert identity["statut"] == "IDENTITES_PAR_SHARD_RECONCILIEES"
    assert identity["shards_catalogue_examines"] == identity["shards_attendus"] == 1
    assert identity["shards_identites_reconciliees"] == 1
    assert identity["sha_contenu_relu"] is False
    physical = _write_unpack_sync_receipts(tmp_path, catalog_sha)
    chain = R._auditer_chaine_alinasync(tmp_path, report, physical)
    assert chain["statut"] == "ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES"


def test_certificateur_detecte_un_shard_remplace_de_meme_taille(tmp_path):
    shard, catalog_sha = _write_bound_alinasync(tmp_path)
    physical = _write_unpack_sync_receipts(tmp_path, catalog_sha)
    before = shard.stat()
    shard.write_bytes(b"X" * before.st_size)
    # Keep the byte count unchanged; a count-and-size-only audit would miss this replacement.
    assert shard.stat().st_size == before.st_size
    os.utime(shard, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))

    report = R._auditer_catalogue_safe(tmp_path)

    identity = report["alinasync_identites_par_shard"]
    assert identity["statut"] == "IDENTITES_PAR_SHARD_NON_RECONCILIEES"
    assert identity["identites_physiques_incoherentes"] == 1
    chain = R._auditer_chaine_alinasync(tmp_path, report, physical)
    assert chain["statut"] == "ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES"
    assert chain["statut_presence_physique"] == "ALINASYNC_LIE_PRESENCE_SEULEMENT"


def test_certificateur_detecte_un_shard_physique_absent(tmp_path):
    shard, _ = _write_bound_alinasync(tmp_path)
    shard.unlink()

    report = R._auditer_catalogue_safe(tmp_path)

    identity = report["alinasync_identites_par_shard"]
    assert identity["statut"] == "IDENTITES_PAR_SHARD_NON_RECONCILIEES"
    assert identity["identites_physiques_incoherentes"] == 1


def test_catalogue_alinasync_nouveau_invalide_ancien_registre(tmp_path):
    _write_bound_alinasync(tmp_path)
    catalog_path = tmp_path / "catalog/DATA_INDEX.json"
    index = json.loads(catalog_path.read_text(encoding="utf-8"))
    index["shards"][0]["description"] = "nouvelle identité de catalogue"
    catalog_path.write_text(json.dumps(index), encoding="utf-8")

    report = R._auditer_catalogue_safe(tmp_path)

    identity = report["alinasync_identites_par_shard"]
    assert identity["statut"] == "REGISTRE_NON_VERIFIABLE"
    assert "lié à un autre catalogue" in identity["raison"]
