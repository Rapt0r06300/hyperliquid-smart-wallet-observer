"""Recensement du projet, des magasins physiques et de toutes les partitions SAFE.

Demande de l'opérateur (23/11/2026) : « le certificateur n'oublie aucune donnée dans l'ensemble du dossier du
projet », avec un scan rapide. Ce module ne réutilise PAS la découverte du certificateur (``collecter_fichiers``) :
une couverture mesurée par l'outil qu'elle juge serait de 100 % par construction.

Méthode :
1. Une table de ZONES, apprise de l'inventaire réel du 23/11 : chaque dossier de données y a sa règle.
   Les magasins de données sont ensuite parcourus physiquement et leurs fichiers/octets comptés ; le coffre LOCAL
   est rapproché de tous ses shards indexés, et chaque partition du catalogue SAFE est relue et vérifiée en flux.
   Seuls les environnements logiciels (venv, Python embarqué, VCS) restent exclus.
2. Tout fichier de données hors de ces arbres reçoit un verdict :
   ``SCELLE`` (le coffre en détient tout), ``EN_COURS`` (ruban vivant, la fin attend le passage suivant),
   ``A_SCELLER`` (zone de collecte, famille connue, rien au coffre), ``EXTERNE_VALIDE`` / ``EXTERNE_NON_MANIFESTE``,
   ``PAR_CONCEPTION`` (dérivé, rapport, quarantaine, journal… avec son motif) ou ``INCONNU``.
3. Le pourcentage principal concerne les zones classifiées. Une couverture globale de 100 % exige en plus une
   preuve d'exhaustivité et d'intégrité de chaque magasin ; compter ses fichiers ou lire un reçu ne suffit pas.
Lecture seule : ce module n'écrit que son rapport. Les ``A_SCELLER`` sont rendus au certificateur, qui les scelle.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
import zlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from hl_observer.datasets.alina_unpack_contract import (
    sync_report_matches_alinasync_chain,
    unpack_report_contract,
)
from hl_observer.datasets.coffre_certifie import detecter_famille, motif_non_certifie, sniffer_famille
from hl_observer.ops.echec_silencieux import noter as _noter_echec

EXTENSIONS_DONNEES = (
    ".jsonl", ".jsonl.gz", ".ndjson", ".json", ".json.gz", ".csv", ".csv.gz",
    ".parquet", ".parquet.gz", ".lz4", ".zst", ".npz", ".npy", ".feather", ".arrow",
    ".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm", ".tar", ".tar.gz", ".zip",
    ".avro", ".orc", ".msgpack", ".pkl", ".pickle", ".bin",
)
SUFFIXES_CONTROLE = (".idx.json", ".alina.json")
NOMS_CONTROLE = {
    "coffre_index.json", "collection_metrics.json", "couverture_projet.json", "data_index.json",
    "data_metrics.json", "data_quality_registry.json", "local_index.json", "manifeste.json",
    "market_ticks_index.json", "preuves_scellement.json", "replay_compatibility.json",
    "replay_compatibility_reasons.json", "restore_preflight.json", "restore_report.json",
    "rattrapage_progression.json", "sources_traitees.json", "sync_report.json", "unpack_report.json",
}
RAPPORT = Path("runtime") / "coffre_certifie" / "COUVERTURE_PROJET.json"
ETAT_COFFRE = Path("runtime") / "coffre_certifie" / "SOURCES_TRAITEES.json"
INDEX_COFFRE = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
PREUVES = Path("runtime") / "coffre_certifie" / "PREUVES_SCELLEMENT.json"


class _AuditRegistreAlinaSync:
    """Reconcile every selected SAFE catalog row to AlinaSync's immutable shard registry.

    The registry is read-only here. Its SHA was checked by AlinaSync while downloading each
    shard; matching the recorded file identity detects replacements or edits without reading
    133+ GB again. This deliberately does not claim a fresh content rehash.
    """

    def __init__(self, root: Path, catalog_sha256: str) -> None:
        self.root = root
        self.catalog_sha256 = catalog_sha256
        self.connection: sqlite3.Connection | None = None
        self.cursor: sqlite3.Cursor | None = None
        self.scope: str | None = None
        self.families: set[str] = set()
        self.expected_shards: int | None = None
        self.expected_bytes: int | None = None
        self.checked = 0
        self.matched = 0
        self.checked_bytes = 0
        self.missing = 0
        self.registry_mismatches = 0
        self.physical_mismatches = 0
        self.examples: list[str] = []
        self.reason = ""
        self._safe_component: Callable[[str], str] | None = None
        self._windows_io_path: Callable[[Path], Path] | None = None
        self._open()

    def _fail(self, reason: str) -> None:
        self.reason = reason
        if self.connection is not None:
            self.connection.close()
            self.connection = None
            self.cursor = None

    def _open(self) -> None:
        recovery = self.root / "runtime/recovery/full"
        restore_path = recovery / "RESTORE_REPORT.json"
        database_path = recovery / "SAFE_SHARDS.sqlite3"
        try:
            for path in (self.root / "runtime", self.root / "runtime/recovery", recovery,
                         restore_path, database_path):
                if path.is_symlink():
                    raise OSError("chemin AlinaSync symbolique")
            if not restore_path.is_file() or not database_path.is_file():
                raise OSError("reçu de restauration ou registre SAFE absent")
            restore = json.loads(restore_path.read_text(encoding="utf-8"))
            if not isinstance(restore, dict):
                raise ValueError("reçu de restauration invalide")
            classification = restore.get("classification")
            classification = classification if isinstance(classification, dict) else {}
            verification = restore.get("catalog_verification")
            verification = verification if isinstance(verification, dict) else {}
            if (restore.get("repository") != "Rapt0r06300/hyperliquid-smart-wallet-observer"
                    or restore.get("status") != "REPLAY_READY_COMPLETE"
                    or classification.get("materialization_complete") is not True
                    or classification.get("failures") not in (None, [])
                    or verification.get("source_index_sha256") != self.catalog_sha256):
                raise ValueError("reçu absent, incomplet ou lié à un autre catalogue")
            scope = restore.get("selection_scope")
            if scope not in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}:
                raise ValueError("portée AlinaSync inconnue")
            families = restore.get("selection_families", [])
            if not isinstance(families, list) or any(not isinstance(x, str) or not x for x in families):
                raise ValueError("familles de sélection invalides")
            expected_shards = classification.get("usable_shards")
            expected_bytes = classification.get("usable_bytes")
            if (type(expected_shards) is not int or expected_shards <= 0
                    or type(expected_bytes) is not int or expected_bytes <= 0):
                raise ValueError("compteurs SAFE absents ou invalides")
            # Reuse the exact canonical path sanitizer used by the restore writer.
            try:
                from tools.restore_alina import _safe_component, _windows_io_path
            except ModuleNotFoundError:
                from restore_alina import _safe_component, _windows_io_path

            uri = database_path.resolve().as_uri() + "?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=1.0)
            self.connection = connection
            self.cursor = connection.cursor()
            connection.execute("PRAGMA query_only=ON")
            if connection.execute("PRAGMA user_version").fetchone()[0] != 3:
                raise ValueError("version du registre SAFE non prise en charge")
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(safe_shards)")}
            required = {
                "dataset_id", "release_tag", "relative_path", "bytes", "sha256",
                "stat_dev", "stat_ino", "stat_mtime_ns", "stat_ctime_ns",
                "catalog_sha256", "validation_owner", "quality_status", "replayable",
                "backtestable", "catalog_active",
            }
            if not required.issubset(columns):
                raise ValueError("schéma du registre SAFE incomplet")
            metadata = dict(connection.execute(
                "SELECT key, value FROM safe_shard_registry_meta"
            ))
            if (metadata.get("run_status") != "COMPLETE"
                    or metadata.get("active_catalog_sha256") != self.catalog_sha256):
                raise ValueError("registre SAFE incomplet ou lié à un autre catalogue")
            view = connection.execute(
                "SELECT type FROM sqlite_master WHERE name='current_safe_shards'"
            ).fetchone()
            if not view or view[0] != "view":
                raise ValueError("vue des shards SAFE courants absente")
            registry_count, registry_bytes = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM current_safe_shards"
            ).fetchone()
            if (registry_count != expected_shards or registry_bytes != expected_bytes):
                raise ValueError("compteurs du registre différents du reçu de restauration")
            self.scope = scope
            self.families = set(families)
            self.expected_shards = expected_shards
            self.expected_bytes = expected_bytes
            self._safe_component = _safe_component
            self._windows_io_path = _windows_io_path
        except (OSError, sqlite3.Error, UnicodeError, ValueError, TypeError, ImportError) as exc:
            self._fail(f"{type(exc).__name__}: {exc}")

    @property
    def available(self) -> bool:
        return self.cursor is not None

    def check_catalog_row(self, row: dict[str, Any]) -> None:
        if not self.available:
            return
        family = row.get("family")
        if (row.get("quality_status") != "SAFE" or row.get("replay_compatible") is not True
                or row.get("validation_allowed") is False or row.get("asset_verified") is False):
            return
        family = str(family or "")
        if self.scope == "COPY_VAULT_ONLY" and not family.startswith("copy_vault_"):
            return
        if self.families and family not in self.families:
            return

        self.checked += 1
        dataset_id = row.get("dataset_id")
        release_tag = row.get("release_tag")
        size = row.get("bytes")
        digest = str(row.get("sha256") or "").lower()
        if (not isinstance(dataset_id, str) or not dataset_id
                or not isinstance(release_tag, str) or not release_tag
                or type(size) is not int or size <= 0
                or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
            self.registry_mismatches += 1
            self._sample(str(dataset_id or "<identité invalide>"))
            return
        self.checked_bytes += size
        try:
            record = self.cursor.execute(
                """SELECT relative_path, bytes, sha256, stat_dev, stat_ino,
                          stat_mtime_ns, stat_ctime_ns, catalog_sha256,
                          validation_owner, quality_status, replayable,
                          backtestable, catalog_active
                     FROM current_safe_shards WHERE dataset_id=? AND release_tag=?""",
                (dataset_id, release_tag),
            ).fetchone()
        except sqlite3.Error as exc:
            self._fail(f"lecture du registre impossible: {type(exc).__name__}")
            return
        if record is None:
            self.missing += 1
            self._sample(dataset_id)
            return

        try:
            expected_relative = Path("usable/shards") / self._safe_component(release_tag) / (
                f"{self._safe_component(dataset_id)}.jsonl.gz"
            )
            relative = Path(str(record[0]))
            if (relative != expected_relative or relative.is_absolute()
                    or ".." in relative.parts or record[1:3] != (size, digest)
                    or record[7:] != (
                        self.catalog_sha256, "ALINA_SYNC", "SAFE", 1, 1, 1,
                    )):
                self.registry_mismatches += 1
                self._sample(dataset_id)
                return
            recovery = self.root / "runtime/recovery/full"
            candidate = recovery / relative
            cursor_path = recovery
            for segment in relative.parts:
                cursor_path = cursor_path / segment
                if cursor_path.is_symlink():
                    raise OSError("shard physique symbolique")
            physical = os.lstat(self._windows_io_path(candidate))
            if not stat.S_ISREG(physical.st_mode):
                raise OSError("shard physique non régulier")
            stat_record = (
                str(physical.st_dev), str(physical.st_ino),
                str(physical.st_mtime_ns), str(physical.st_ctime_ns),
            )
            if (physical.st_size != size or stat_record != tuple(str(x) for x in record[3:7])):
                self.physical_mismatches += 1
                self._sample(dataset_id)
            else:
                self.matched += 1
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            self.physical_mismatches += 1
            self._sample(f"{dataset_id} ({type(exc).__name__})")

    def _sample(self, value: str) -> None:
        if len(self.examples) < 20:
            self.examples.append(value)

    def report(self) -> dict[str, Any]:
        if self.connection is None:
            return {
                "statut": "REGISTRE_NON_VERIFIABLE",
                "raison": self.reason or "registre AlinaSync indisponible",
                "sha_contenu_relu": False,
            }
        try:
            metadata = dict(self.connection.execute(
                "SELECT key, value FROM safe_shard_registry_meta"
            ))
        except sqlite3.Error as exc:
            self._fail(f"relecture finale du registre impossible: {type(exc).__name__}")
            return self.report()
        if (metadata.get("run_status") != "COMPLETE"
                or metadata.get("active_catalog_sha256") != self.catalog_sha256):
            self._fail("registre AlinaSync modifié ou relancé pendant le recensement")
            return self.report()
        parity_ok = (
            self.checked == self.expected_shards
            and self.checked_bytes == self.expected_bytes
            and self.matched == self.expected_shards
        )
        ok = (parity_ok and self.missing == 0 and self.registry_mismatches == 0
              and self.physical_mismatches == 0)
        return {
            "statut": "IDENTITES_PAR_SHARD_RECONCILIEES" if ok else "IDENTITES_PAR_SHARD_NON_RECONCILIEES",
            "raison": "" if ok else "catalogue, registre SAFE ou identité physique en désaccord",
            "selection_scope": self.scope,
            "shards_catalogue_examines": self.checked,
            "shards_identites_reconciliees": self.matched,
            "octets_catalogue_verifies": self.checked_bytes,
            "shards_attendus": self.expected_shards,
            "octets_attendus": self.expected_bytes,
            "shards_absents_du_registre": self.missing,
            "identites_registre_incoherentes": self.registry_mismatches,
            "identites_physiques_incoherentes": self.physical_mismatches,
            "exemples": self.examples,
            "sha_contenu_relu": False,
            "methode": "SHA catalogue + SHA AlinaSync par shard + stat physique stable; aucun rehash du contenu",
        }

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None
            self.cursor = None


@dataclass(frozen=True)
class Zone:
    motif: str          # préfixe de chemin relatif (posix), « * » = un segment quelconque
    genre: str          # COLLECTE | MAGASIN | EXTERNE | DERIVE | QUARANTAINE | JOURNAL | DOC | ENVIRONNEMENT
    pourquoi: str


#: Ordre = priorité (le motif le plus spécifique d'abord). Apprise de l'inventaire du 23/11 ; un dossier absent de
#: cette table qui contient des données sort en INCONNU : c'est ainsi qu'on apprend une règle, jamais en silence.
ZONES: tuple[Zone, ...] = (
    Zone("runtime/data/market_ticks", "MAGASIN", "magasin de ticks auto-manifesté (tools/verifier_store_ticks.py)"),
    Zone("runtime/coffre_certifie/local", "MAGASIN", "le coffre lui-même (shards scellés, SHA-256 à l'index)"),
    Zone("runtime/coffre_certifie/quarantine", "QUARANTAINE", "lignes écartées par le certificateur, avec raison"),
    Zone("runtime/coffre_certifie", "JOURNAL", "journaux et états du certificateur (CERTIF_JOURNAL…)"),
    Zone("runtime/recovery", "MAGASIN", "copies de restauration SAFE (AlinaSync)"),
    Zone("runtime/sauvegardes", "MAGASIN", "sauvegardes du catalogue"),
    Zone("runtime/research_lab/copy_vault_safe", "MAGASIN", "corpus SAFE déballé pour le labo (vérifié au déballage)"),
    Zone("runtime/research_lab/archives", "COLLECTE", "archives de microstructure : preuve individuelle requise"),
    Zone("datasets", "MAGASIN", "jeux SAFE / rejetés / quarantaine du pipeline SAFE"),
    Zone("catalog", "MAGASIN", "catalogue SAFE (campagnes, Git est la source)"),
    Zone("runtime/research_lab/data/goal2_cache", "DERIVE", "caches de recherche calculés depuis le coffre"),
    Zone("runtime/research_lab/data/decouverte_cache", "DERIVE",
         "table des decisions du moteur de decouverte, recalculee depuis le coffre (cle = SHA des shards lus)"),
    Zone("runtime/research_lab/data/copiabilite_cache", "DERIVE",
         "caches du labo (fills, demi-écarts, mids, funding) recalculés depuis le coffre, clés = SHA-256 des shards"),
    Zone("runtime/data/sessions", "DERIVE", "sessions de démonstration portables (fixtures de fumée)"),
    Zone("runtime/history/ironflow", "EXTERNE", "source externe brute, listée et vérifiée dans MANIFESTE.json"),
    Zone("runtime/history/tardis", "EXTERNE", "source externe brute, listée et vérifiée dans MANIFESTE.json"),
    Zone("runtime/history/hydromancer", "EXTERNE", "source externe brute (Reservoir HF), listée dans MANIFESTE.json"),
    Zone("runtime/archive/*", "COLLECTE", "rubans des sessions archivées à l'arrêt des collecteurs"),
    Zone("runtime/data", "COLLECTE", "rubans des collecteurs (vivants)"),
    Zone("runtime/history", "COLLECTE", "rubans des backfills (vivants) et rubans externes de transit"),
    Zone("runtime/research_lab/data", "COLLECTE", "microstructure et caches du labo"),
    Zone("runtime/reports", "DERIVE", "rapports et sorties calculées du labo"),
    Zone("runtime/labo_*", "DERIVE", "espaces de travail du labo (tranches)"),
    Zone("runtime/replay", "DERIVE", "rejeux calculés"),
    Zone("runtime/codex_research", "DERIVE", "recherches calculées"),
    Zone("runtime/research", "DERIVE", "recherches calculées"),
    Zone("runtime/research_lab", "DERIVE", "registres et sorties du labo de recherche"),
    Zone("runtime/roadmap", "DERIVE", "feuille de route et ses sauvegardes"),
    Zone("runtime/models", "DERIVE", "modèles entraînés"),
    Zone("runtime/auto_amelioration", "DERIVE", "apprentissage du moteur : résultats calculés par fill"),
    Zone("runtime/ml", "DERIVE", "apprentissage"),
    Zone("runtime/learning", "DERIVE", "apprentissage"),
    Zone("runtime/cvprobe*", "DERIVE", "sondes ponctuelles"),
    Zone("runtime/logs", "JOURNAL", "journaux"),
    Zone("logs", "JOURNAL", "journaux"),
    Zone("docs", "DOC", "documentation"),
    Zone("config", "DOC", "configuration"),
    Zone("data", "DOC", "données d'exemple versionnées"),
    Zone("tests", "DOC", "jeux de test"),
    Zone("runtime/clean-test-venv", "ENVIRONNEMENT", "environnement Python de test"),
    Zone("tools/python", "ENVIRONNEMENT", "Python embarqué"),
    Zone(".venv", "ENVIRONNEMENT", "environnement Python"),
    Zone("venv", "ENVIRONNEMENT", "environnement Python"),
    Zone(".git", "ENVIRONNEMENT", "dépôt Git"),
    Zone("node_modules", "ENVIRONNEMENT", "dépendances"),
)
#: fichiers de FONCTIONNEMENT des collecteurs, posés dans une zone de collecte : des plans, pas des observations
OPERATIONNELS = {
    "poll_cadence_plan.ndjson": "plan de cadence du sondage des leaders (slots_userfills)",
    "userfills_pages.ndjson": "affectation des vaults aux pages du sondage (slots_userfills)",
    # 27/11/2026 : registre APPEND-ONLY des essais du labo (pre-enregistrement + resultat, alimente le N du DSR) ;
    # ecrit par experimental/registre_essais.py, chemin historique dans runtime/data. Ce n'est pas une collecte.
    "registre_essais.jsonl": "registre append-only des essais du labo (N du Deflated Sharpe Ratio)",
}
#: 11/11/2026 12:20:45 (heure de Paris) -- commit 391efb93b1a3 : depuis, `tools/archiver_tapes.py` ne déplace un ruban
#: dans `runtime/archive/session_<horodate locale>` QUE si l'état du coffre connaît exactement son contenu (SHA-256
#: du fichier entier). Une session postérieure est donc scellée PAR CONSTRUCTION, même quand l'état ne garde plus
#: la trace (8 préfixes par chemin). Antérieure et sans trace : « A_PROUVER », jamais rescellée à l'aveugle.
REGLE_ARCHIVEUR_DEPUIS = "20261111_122045"

#: segments élagués où qu'ils soient
ELAGUES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", "site-packages"}
NON_PARCOURUS = {"MAGASIN", "ENVIRONNEMENT"}
# Ces reçus aident à poursuivre la vérification, mais leur présence ne prouve ni que tous les fichiers du magasin
# figurent au manifeste, ni que leurs octets physiques sont actuellement intègres.
PREUVES_INDICATIVES_MAGASINS = {
    "runtime/data/market_ticks": "runtime/coffre_certifie/MARKET_TICKS_INDEX.json",
    "runtime/coffre_certifie/local": "runtime/coffre_certifie/LOCAL_INDEX.json",
    "runtime/recovery": "runtime/recovery/full/RESTORE_REPORT.json",
    "runtime/research_lab/copy_vault_safe": "runtime/recovery/full/UNPACK_REPORT.json",
    "datasets": "catalog/DATA_INDEX.json",
    "catalog": "catalog/DATA_INDEX.json",
}


def _statuts_recus_magasins(root: Path) -> dict[str, str]:
    """Lit les reçus existants sans transformer un inventaire en preuve physique globale."""
    chemin = root / "runtime/coffre_certifie/COFFRE_INDEX.json"
    try:
        if chemin.is_symlink():
            return {}
        index = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(index, dict) or not isinstance(index.get("tiers"), dict):
        return {}
    tiers = index["tiers"]
    safe = tiers.get("SAFE_CLOUD") if isinstance(tiers.get("SAFE_CLOUD"), dict) else {}
    alinasync = safe.get("alinasync") if isinstance(safe.get("alinasync"), dict) else {}
    catalogue = root / "catalog/DATA_INDEX.json"
    try:
        if catalogue.is_symlink():
            raise OSError("catalogue externe au projet")
        sha_actif = hashlib.sha256(catalogue.read_bytes()).hexdigest()
    except OSError:
        sha_actif = None
    catalogue_courant = (
        sha_actif is not None
        and safe.get("catalog_sha256") == sha_actif
        and safe.get("catalogue_statut") == "PARTITIONS_VERIFIEES"
    )
    catalogue_statut = "RACINE_CATALOGUE_LIEE_SELON_RECU" if catalogue_courant else "CATALOGUE_NON_PROUVE_COURANT"
    statuts = {"catalog": catalogue_statut, "datasets": catalogue_statut}
    for magasin, cle in (("runtime/recovery", "restauration"),
                         ("runtime/research_lab/copy_vault_safe", "decompression")):
        recu = alinasync.get(cle)
        statuts[magasin] = str(recu.get("statut") or "RECU_INCONNU") if isinstance(recu, dict) else "RECU_ABSENT"
    ticks = tiers.get("MARKET_TICKS_STORE")
    if isinstance(ticks, dict):
        if ticks.get("anomalies"):
            statuts["runtime/data/market_ticks"] = "ANOMALIES_DANS_LE_RECU"
        elif ticks.get("complet") is True:
            statuts["runtime/data/market_ticks"] = "VERIFIE_SELON_RECU"
        else:
            statuts["runtime/data/market_ticks"] = "VERIFICATION_PARTIELLE"
    statuts["runtime/coffre_certifie/local"] = (
        "INDEX_PRESENT_SANS_EXHAUSTIVITE"
        if isinstance(tiers.get("LOCAL"), dict) and (root / INDEX_COFFRE).is_file()
        and not (root / INDEX_COFFRE).is_symlink() else "RECU_ABSENT"
    )
    return statuts


def _auditer_catalogue_safe(
    root: Path, progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Consume the complete SAFE catalog stream, checking every partition and global identity.

    The partition iterator verifies each partition's size and SHA-256, the global digest,
    row counts, and unique dataset IDs. It yields rows one at a time so the 1.8M-row catalog
    is not materialized in RAM. Any exception leaves the catalog explicitly unverified.
    """
    path = root / "catalog/DATA_INDEX.json"
    if path.is_symlink() or not path.is_file():
        return {"statut": "CATALOGUE_ABSENT_OU_NON_SÛR", "lignes_vérifiées": 0}
    audit_registre: _AuditRegistreAlinaSync | None = None
    try:
        sha_catalogue_initial = _sha256_fichier(path)
        root_index = json.loads(path.read_text(encoding="utf-8"))
        expected_rows = root_index.get("shard_count") if isinstance(root_index, dict) else None
        descriptors = root_index.get("partitions") if isinstance(root_index, dict) else None
        expected_parts = len(descriptors) if isinstance(descriptors, list) else 0
        bytes_expected = sum(int(d.get("bytes") or 0) for d in descriptors if isinstance(d, dict)) \
            if isinstance(descriptors, list) else 0
        statuses: Counter[str] = Counter()
        families: Counter[str] = Counter()
        rows = 0
        last_progress = 0
        if (expected_rows is None and isinstance(root_index, dict)
                and isinstance(root_index.get("shards"), list)):
            expected_rows = len(root_index["shards"])
        audit_registre = _AuditRegistreAlinaSync(root, sha_catalogue_initial)

        def on_partition(done: int, total: int) -> None:
            nonlocal last_progress
            last_progress = done
            if progress_callback is not None:
                progress_callback({"stage": "CATALOGUE_SAFE", "partitions_faites": done,
                                   "partitions_total": total, "lignes_vérifiées": rows})

        from hl_observer.dataset.partitioned_data_index import iter_index_rows

        for row in iter_index_rows(path, progress_callback=on_partition):
            rows += 1
            statuses[str(row.get("quality_status") or "INCONNU")] += 1
            families[str(row.get("family") or "INCONNUE")] += 1
            audit_registre.check_catalog_row(row)
        if rows != expected_rows:
            raise ValueError("CATALOGUE_PARITY_ROW_COUNT")
        if _sha256_fichier(path) != sha_catalogue_initial:
            raise ValueError("DATA_INDEX_CHANGED_DURING_PHYSICAL_AUDIT")
        return {
            "statut": "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES",
            "sha256_data_index": sha_catalogue_initial,
            "partitions_vérifiées": last_progress if expected_parts else 0,
            "partitions_déclarées": expected_parts,
            "octets_partitions_déclarés": bytes_expected,
            "lignes_vérifiées": rows,
            "lignes_déclarées": expected_rows,
            "qualité": dict(sorted(statuses.items())),
            "familles": dict(sorted(families.items())),
            "alinasync_identites_par_shard": audit_registre.report(),
        }
    except Exception as exc:  # The audit records an explicit blocker; it never trusts a partial iterator.
        return {"statut": "ÉCHEC_VÉRIFICATION_CATALOGUE", "lignes_vérifiées": locals().get("rows", 0),
                "partitions_vérifiées": locals().get("last_progress", 0),
                "erreur": f"{type(exc).__name__}: {exc}"}
    finally:
        if audit_registre is not None:
            audit_registre.close()


def _auditer_index_local(
    root: Path, chemins_physiques: set[str], *, verifier_sha: bool, max_listes: int,
) -> dict[str, Any]:
    """Compare every current/retired LOCAL_INDEX reference to physical shards, without mutation."""
    index_path = root / INDEX_COFFRE
    if index_path.is_symlink() or not index_path.is_file():
        return {"statut": "INDEX_LOCAL_ABSENT_OU_NON_SÛR", "shards_actifs": 0,
                "shards_remplacés": 0, "shards_physiques": len(chemins_physiques)}
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
        actifs = index.get("shards")
        remplacés = index.get("shards_remplaces", [])
        if not isinstance(actifs, list) or not isinstance(remplacés, list):
            raise ValueError("LOCAL_INDEX_INVALID_SHARDS")
    except (OSError, ValueError, TypeError) as exc:
        return {"statut": "INDEX_LOCAL_ILLISIBLE", "erreur": f"{type(exc).__name__}: {exc}",
                "shards_physiques": len(chemins_physiques)}

    attendus: dict[str, tuple[str, dict[str, Any]]] = {}
    references_doubles: list[str] = []
    references_invalides: list[str] = []
    references_doubles_count = references_invalides_count = 0
    exemples_absents: list[str] = []
    exemples_tailles: list[str] = []
    exemples_sha: list[str] = []
    erreurs_lecture = 0
    hashes_verifies = 0
    actifs_absents = remplacés_absents = tailles_différentes = sha_différents = sha_absents = 0

    for catégorie, rows in (("ACTIF", actifs), ("REMPLACÉ", remplacés)):
        for row in rows:
            if not isinstance(row, dict):
                references_invalides_count += 1
                references_invalides.append("<entrée non objet>")
                continue
            relatif = str(row.get("shard") or "").replace("\\", "/")
            chemin_relatif = PurePosixPath(relatif)
            if (not relatif or chemin_relatif.is_absolute() or ".." in chemin_relatif.parts
                    or not relatif.startswith("runtime/coffre_certifie/local/shards/")):
                references_invalides_count += 1
                if len(references_invalides) < max_listes:
                    references_invalides.append(relatif or "<chemin absent>")
                continue
            if relatif in attendus:
                references_doubles_count += 1
                if len(references_doubles) < max_listes:
                    references_doubles.append(relatif)
                continue
            attendus[relatif] = (catégorie, row)
            candidate = root.joinpath(*chemin_relatif.parts)
            try:
                # Refuse every symlink component, including a final shard symlink.
                courant = root
                lien = False
                for segment in chemin_relatif.parts:
                    courant = courant / segment
                    if courant.is_symlink():
                        lien = True
                        break
                st = candidate.stat(follow_symlinks=False) if not lien else None
                if lien or st is None or not candidate.is_file():
                    raise FileNotFoundError("shard absent ou lien symbolique")
            except OSError:
                if catégorie == "ACTIF":
                    actifs_absents += 1
                    if len(exemples_absents) < max_listes:
                        exemples_absents.append(relatif)
                else:
                    remplacés_absents += 1
                continue
            taille = row.get("octets")
            if isinstance(taille, bool) or not isinstance(taille, int) or st.st_size != taille:
                tailles_différentes += 1
                if len(exemples_tailles) < max_listes:
                    exemples_tailles.append(relatif)
            if verifier_sha:
                attendu_sha = row.get("sha256")
                try:
                    if not isinstance(attendu_sha, str) or len(attendu_sha) != 64:
                        sha_absents += 1
                    elif _sha256_fichier(candidate) != attendu_sha.lower():
                        sha_différents += 1
                        if len(exemples_sha) < max_listes:
                            exemples_sha.append(relatif)
                    else:
                        hashes_verifies += 1
                except OSError:
                    erreurs_lecture += 1

    extra = sorted(chemins_physiques - set(attendus))
    blockers = actifs_absents + tailles_différentes + sha_différents + sha_absents + erreurs_lecture \
        + references_invalides_count + references_doubles_count + len(extra)
    if blockers:
        statut = "ÉCARTS_PHYSIQUES_DÉTECTÉS"
    elif verifier_sha:
        statut = "PARITÉ_ET_SHA_VÉRIFIÉS"
    else:
        statut = "PARITÉ_ET_TAILLES_OK_SHA_NON_RELUS"
    return {
        "statut": statut,
        "shards_actifs": len(actifs),
        "shards_remplacés": len(remplacés),
        "shards_physiques": len(chemins_physiques),
        "shards_actifs_absents": actifs_absents,
        "shards_remplacés_absents": remplacés_absents,
        "tailles_différentes": tailles_différentes,
        "sha_vérifiés": hashes_verifies,
        "sha_différents": sha_différents,
        "sha_absents": sha_absents,
        "références_invalides": references_invalides_count,
        "références_dupliquées": references_doubles_count,
        "exemples_références_invalides": references_invalides[:max_listes],
        "exemples_références_dupliquées": references_doubles[:max_listes],
        "shards_physiques_non_indexés": len(extra),
        "erreurs_lecture": erreurs_lecture,
        "exemples_absents": exemples_absents,
        "exemples_tailles_différentes": exemples_tailles,
        "exemples_sha_différents": exemples_sha,
        "exemples_non_indexés": extra[:max_listes],
        "sha_relus": verifier_sha,
    }


def _auditer_chaine_alinasync(
    root: Path, catalogue_safe: dict[str, Any], physical: dict[str, Any],
) -> dict[str, Any]:
    """Réconcilie les reçus AlinaSync, leur SHA catalogue et la présence des sorties JSONL.

    Le scan physique vérifie les chemins, comptes, tailles et paires de reçus mais ne relit pas
    133 Gio de contenu. Un reçu cohérent reste donc une preuve de matérialisation, pas un rehash.
    """
    result: dict[str, Any] = {
        "statut": "ALINASYNC_NON_VERIFIE",
        "sha_catalogue_actif": catalogue_safe.get("sha256_data_index"),
        "sorties_physiques": physical,
        "verification_contenu_sha": (
            physical.get("jsonl_sha_rehash_demande") is True
            and type(physical.get("jsonl_fichiers")) is int
            and physical.get("jsonl_fichiers", 0) > 0
            and physical.get("jsonl_sha_verifies") == physical.get("jsonl_fichiers")
            and physical.get("jsonl_sha_differents", 0) == 0
            and physical.get("jsonl_sha_erreurs", 0) == 0
        ),
    }
    expected_catalog = catalogue_safe.get("sha256_data_index")
    if catalogue_safe.get("statut") != "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES" \
            or not isinstance(expected_catalog, str):
        result["raison"] = "catalogue SAFE courant non entièrement vérifié"
        return result
    recovery = root / "runtime/recovery/full"

    def read_receipt(name: str) -> tuple[dict[str, Any], bytes]:
        path = recovery / name
        if path.is_symlink() or not path.is_file():
            raise OSError(f"reçu absent ou symbolique: {name}")
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"reçu non objet: {name}")
        return payload, raw

    try:
        restore, restore_bytes = read_receipt("RESTORE_REPORT.json")
        unpack, unpack_bytes = read_receipt("UNPACK_REPORT.json")
        sync, sync_bytes = read_receipt("SYNC_REPORT.json")
    except (OSError, UnicodeError, ValueError) as exc:
        result["raison"] = f"reçus AlinaSync illisibles: {type(exc).__name__}"
        return result
    restore_sha = hashlib.sha256(restore_bytes).hexdigest()
    unpack_sha = hashlib.sha256(unpack_bytes).hexdigest()
    sync_sha = hashlib.sha256(sync_bytes).hexdigest()
    binding = restore.get("catalog_verification")
    classification = restore.get("classification")
    restore_catalog = binding.get("source_index_sha256") if isinstance(binding, dict) else None
    result.update({
        "sha256_restore_report": restore_sha,
        "sha256_unpack_report": unpack_sha,
        "sha256_sync_report": sync_sha,
        "sha_catalogue_restore": restore_catalog,
        "sha256_restore_lie_dans_unpack": unpack.get("restore_report_sha256"),
        "mode": unpack.get("mode"),
        "scope_unpack": unpack.get("unpack_scope"),
        "shards_catalogue_certifies": classification.get("usable_shards")
            if isinstance(classification, dict) else None,
        "octets_catalogue_certifies": classification.get("usable_bytes")
            if isinstance(classification, dict) else None,
        "shards_safe_gzip_physiques": physical.get("safe_gzip_fichiers"),
        "octets_safe_gzip_physiques": physical.get("safe_gzip_octets"),
        "shards_safe_gzip_partiels": physical.get("safe_gzip_partiels"),
        "shards_unpack_rapportes": unpack.get("unpacked_shards"),
        "shards_scope_unpack_rapportes": unpack.get("unpack_scope_shards"),
        "shards_streamables_rapportes": unpack.get("streamable_shards"),
        "unpack_complete": False,
        "unpack_scope_complete": False,
    })
    if (restore.get("repository") != "Rapt0r06300/hyperliquid-smart-wallet-observer"
            or restore.get("status") != "REPLAY_READY_COMPLETE"
            or not isinstance(classification, dict)
            or classification.get("materialization_complete") is not True
            or classification.get("failures") not in (None, [])
            or restore_catalog != expected_catalog):
        result.update(statut="ALINASYNC_RESTAURATION_PERIMEE_OU_INCOMPLETE",
                      raison="reçu restauration absent de la version SAFE active ou non complet")
        return result
    expected_shards = classification.get("usable_shards")
    expected_bytes = classification.get("usable_bytes")
    physical_shards = physical.get("safe_gzip_fichiers")
    physical_bytes = physical.get("safe_gzip_octets")
    if (
        type(expected_shards) is not int or expected_shards < 0
        or type(expected_bytes) is not int or expected_bytes < 0
        or physical_shards != expected_shards
        or physical_bytes != expected_bytes
        or physical.get("safe_gzip_partiels", 0) != 0
    ):
        result.update(
            statut="ALINASYNC_SHARDS_PHYSIQUES_NON_RECONCILIES",
            raison=("nombre/octets des shards SAFE compressés présents ou fichiers partiels "
                    "incohérents avec la restauration"),
        )
        return result
    unpack_contract = unpack_report_contract(unpack)
    result["unpack_complete"] = unpack_contract["unpack_complete"] is True
    result["unpack_scope_complete"] = unpack_contract["unpack_scope_complete"] is True
    if unpack.get("restore_report_sha256") != restore_sha:
        result.update(statut="ALINASYNC_CHAINE_DE_RECUS_ROMPUE",
                      raison="UNPACK_REPORT ne référence pas les octets exacts du RESTORE_REPORT")
        return result
    if (unpack.get("catalog_index_sha256") != expected_catalog
            or unpack_contract["unpack_certified_shards"] != classification.get("usable_shards")
            or unpack_contract["unpack_selection_scope"] != restore.get("selection_scope")):
        result.update(statut="ALINASYNC_CHAINE_DE_RECUS_ROMPUE",
                      raison="catalogue ou nombre de shards différent entre restauration et extraction")
        return result
    mode = unpack.get("mode")
    count = unpack_contract["unpack_unpacked_shards"]
    scope_count = unpack_contract["unpack_scope_shards"]
    streamable_count = unpack_contract["unpack_streamable_shards"]
    if unpack_contract["unpack_certified"] is not True:
        result.update(statut="ALINASYNC_CONTRAT_EXTRACTION_INVALIDE",
                      raison="mode, portée, compteurs ou état physique/streaming incohérents")
        return result
    sync_chain_ok = sync_report_matches_alinasync_chain(
        sync,
        restore,
        unpack,
        restore_sha256=restore_sha,
        unpack_sha256=unpack_sha,
        catalog_sha256=expected_catalog,
    )
    if not sync_chain_ok:
        result.update(
            statut="ALINASYNC_CHAINE_DE_RECUS_ROMPUE",
            raison="SYNC_REPORT absent, périmé ou incohérent avec RESTORE/UNPACK",
        )
        return result
    if mode == "FULL_JSONL":
        mode_ok = unpack_contract["unpack_scope_complete"] is True
        physical_ok = (
            physical.get("jsonl_fichiers") == count
            and count == scope_count
            and physical.get("preuves_fichiers") == streamable_count
            and physical.get("jsonl_sans_preuve") == 0
            and physical.get("preuves_sans_jsonl") == 0
            and physical.get("fichiers_partiels") == 0
            and physical.get("preuves_invalides", 0) == 0
            and physical.get("jsonl_octets_incoherents", 0) == 0
            and physical.get("jsonl_sha_differents", 0) == 0
            and physical.get("jsonl_sha_erreurs", 0) == 0
        )
        if mode_ok and physical_ok:
            result.update(statut="ALINASYNC_LIE_PRESENCE_SEULEMENT",
                          raison=("reçus alignés, comptes/octets SAFE GZIP et paires JSONL/preuves cohérents; "
                                  "identité SAFE par shard et SHA du contenu non rehashés"))
        else:
            result.update(statut="ALINASYNC_SORTIES_PHYSIQUES_NON_RECONCILIEES",
                          raison="contrat FULL_JSONL ou comptes JSONL/reçus physiques incohérents")
    elif mode == "SEAL_ONLY":
        mode_ok = (unpack.get("status") == "SAFE_SEAL_CERTIFICATION_COMPLETE"
                   and unpack.get("physical_jsonl_available") is False
                   and unpack.get("replay_read_mode") == "GZIP_STREAM")
        physical_ok = (
            physical.get("jsonl_fichiers") == count
            and physical.get("fichiers_partiels") == 0
            and physical.get("preuves_fichiers") == streamable_count
            and physical.get("jsonl_sans_preuve") == 0
            and physical.get("preuves_sans_jsonl") == streamable_count - count
            and physical.get("preuves_invalides", 0) == 0
        )
        if mode_ok and physical_ok:
            result.update(statut="ALINASYNC_LIE_GZIP_EN_FLUX",
                          raison=("SEAL_ONLY conforme; comptes/octets SAFE GZIP cohérents, "
                                  "identité par shard non rehashée"))
        else:
            result.update(statut="ALINASYNC_SORTIES_PHYSIQUES_NON_RECONCILIEES",
                          raison="contrat SEAL_ONLY contredit par la présence physique")
    else:
        result.update(statut="ALINASYNC_CONTRAT_EXTRACTION_INVALIDE",
                      raison="mode d'extraction inconnu")
    shard_identity = catalogue_safe.get("alinasync_identites_par_shard")
    result["reconciliation_identites_par_shard"] = shard_identity
    presence_status = result.get("statut")
    if presence_status in {"ALINASYNC_LIE_PRESENCE_SEULEMENT", "ALINASYNC_LIE_GZIP_EN_FLUX"}:
        result["statut_presence_physique"] = presence_status
        if (isinstance(shard_identity, dict)
                and shard_identity.get("statut") == "IDENTITES_PAR_SHARD_RECONCILIEES"):
            result.update(
                statut="ALINASYNC_IDENTITES_PAR_SHARD_RECONCILIEES",
                raison=("chaîne de reçus courante; chaque shard SAFE du catalogue est lié au registre "
                        "AlinaSync et à son identité physique; SHA du contenu non rehashée pendant ce scan"),
            )
        else:
            detail = (
                str(shard_identity.get("raison") or shard_identity.get("statut") or "audit absent")
                if isinstance(shard_identity, dict) else "audit d'identité par shard absent"
            )
            result.update(
                statut="ALINASYNC_IDENTITES_PAR_SHARD_NON_VERIFIEES",
                raison=(f"reçus et présence physique cohérents ({presence_status}), "
                        f"mais identité de chaque shard non prouvée: {detail}"),
            )
    return result


def _auditer_magasins_physiques(
    root: Path, magasins: dict[str, dict[str, Any]], *, verifier_sha: bool,
    max_listes: int, progress_callback: Callable[[dict[str, Any]], None] | None,
) -> int:
    """Enumerate every physical file in known data stores and reconcile the LOCAL shard index."""
    erreurs = 0
    dernier_signal = time.monotonic()
    for rel, info in magasins.items():
        base = root / rel
        inventaire = {"statut": "PARCOURS_PHYSIQUE_COMPLET", "dossiers": 0, "fichiers": 0,
                      "octets": 0, "fichiers_donnees": 0, "octets_donnees": 0,
                      "liens_symboliques_non_suivis": 0, "exemples_liens_symboliques": [],
                      "erreurs_parcours": 0, "exemples_erreurs": []}
        chemins_local: set[str] = set()
        unpacked_root = root / "runtime/recovery/full/usable/unpacked"
        unpacked_jsonl: set[str] = set()
        unpacked_proofs: set[str] = set()
        unpacked_jsonl_bytes = 0
        unpacked_partials = 0
        unpacked_invalid_proofs = 0
        unpacked_size_mismatches = 0
        unpacked_hash_mismatches = 0
        unpacked_hash_errors = 0
        unpacked_hash_verified = 0
        safe_gzip_shards = 0
        safe_gzip_bytes = 0
        safe_gzip_partials = 0
        if base.is_symlink() or not base.is_dir():
            inventaire.update(statut="MAGASIN_ABSENT_OU_NON_SÛR", erreurs_parcours=1)
            erreurs += 1
        else:
            pile = [base]
            while pile:
                dossier = pile.pop()
                inventaire["dossiers"] += 1
                try:
                    with os.scandir(dossier) as entries:
                        for entry in entries:
                            try:
                                if entry.is_symlink():
                                    inventaire["liens_symboliques_non_suivis"] += 1
                                    if len(inventaire["exemples_liens_symboliques"]) < max_listes:
                                        inventaire["exemples_liens_symboliques"].append(
                                            Path(entry.path).relative_to(root).as_posix())
                                elif entry.is_dir(follow_symlinks=False):
                                    pile.append(Path(entry.path))
                                elif entry.is_file(follow_symlinks=False):
                                    st = entry.stat(follow_symlinks=False)
                                    inventaire["fichiers"] += 1
                                    inventaire["octets"] += st.st_size
                                    if est_donnee(entry.name):
                                        inventaire["fichiers_donnees"] += 1
                                        inventaire["octets_donnees"] += st.st_size
                                    if (rel == "runtime/coffre_certifie/local"
                                            and entry.name.lower().endswith(".jsonl.gz")
                                            and "shards" in Path(entry.path).parts):
                                        chemins_local.add(Path(entry.path).relative_to(root).as_posix())
                                    if rel == "runtime/recovery":
                                        safe_shards_root = root / "runtime/recovery/full/usable/shards"
                                        try:
                                            safe_shard_relative = Path(entry.path).relative_to(
                                                safe_shards_root
                                            ).as_posix()
                                        except ValueError as exc:
                                            _noter_echec("datasets/recensement_donnees.py:relatif_hors_racine_1", exc)   # 30/11 : avalee mais COMPTEE
                                        else:
                                            if safe_shard_relative.lower().endswith(".jsonl.gz"):
                                                safe_gzip_shards += 1
                                                safe_gzip_bytes += st.st_size
                                            elif safe_shard_relative.lower().endswith(".partial"):
                                                safe_gzip_partials += 1
                                        try:
                                            unpack_relative = Path(entry.path).relative_to(unpacked_root).as_posix()
                                        except ValueError as exc:
                                            _noter_echec("datasets/recensement_donnees.py:relatif_hors_racine_2", exc)   # 30/11 : avalee mais COMPTEE
                                        else:
                                            lower_name = unpack_relative.lower()
                                            if lower_name.endswith(".jsonl.alina.json"):
                                                unpacked_proofs.add(unpack_relative[:-len(".alina.json")])
                                                proof_path = Path(entry.path)
                                                try:
                                                    proof_before = entry.stat(follow_symlinks=False)
                                                    proof_bytes = proof_path.read_bytes()
                                                    proof_after = os.stat(entry.path, follow_symlinks=False)
                                                    proof = json.loads(proof_bytes.decode("utf-8"))
                                                    digest_fields_ok = (
                                                        isinstance(proof, dict)
                                                        and proof.get("schema") == "alina.safe_jsonl_proof.v1"
                                                        and all(
                                                            isinstance(proof.get(key), str)
                                                            and re.fullmatch(r"[0-9a-f]{64}", proof[key]) is not None
                                                            for key in ("compressed_sha256", "jsonl_sha256")
                                                        )
                                                        and type(proof.get("jsonl_bytes")) is int
                                                        and proof["jsonl_bytes"] > 0
                                                        and (proof_before.st_size, proof_before.st_mtime_ns)
                                                            == (proof_after.st_size, proof_after.st_mtime_ns)
                                                    )
                                                    if not digest_fields_ok:
                                                        unpacked_invalid_proofs += 1
                                                    else:
                                                        paired_jsonl = proof_path.with_name(
                                                            proof_path.name[:-len(".alina.json")]
                                                        )
                                                        if paired_jsonl.is_symlink():
                                                            unpacked_invalid_proofs += 1
                                                        elif paired_jsonl.is_file():
                                                            before = paired_jsonl.stat()
                                                            if before.st_size != proof["jsonl_bytes"]:
                                                                unpacked_size_mismatches += 1
                                                            if verifier_sha:
                                                                try:
                                                                    observed_sha = _sha256_fichier(paired_jsonl)
                                                                    after = paired_jsonl.stat()
                                                                    if (before.st_size, before.st_mtime_ns) != (
                                                                        after.st_size, after.st_mtime_ns
                                                                    ):
                                                                        unpacked_hash_errors += 1
                                                                    elif observed_sha != proof["jsonl_sha256"]:
                                                                        unpacked_hash_mismatches += 1
                                                                    else:
                                                                        unpacked_hash_verified += 1
                                                                except OSError:
                                                                    unpacked_hash_errors += 1
                                                except (OSError, UnicodeError, ValueError, TypeError):
                                                    unpacked_invalid_proofs += 1
                                            elif lower_name.endswith(".jsonl"):
                                                unpacked_jsonl.add(unpack_relative)
                                                unpacked_jsonl_bytes += st.st_size
                                            elif lower_name.endswith(".partial"):
                                                unpacked_partials += 1
                            except OSError:
                                inventaire["erreurs_parcours"] += 1
                                if len(inventaire["exemples_erreurs"]) < max_listes:
                                    inventaire["exemples_erreurs"].append(
                                        Path(entry.path).relative_to(root).as_posix())
                            if progress_callback is not None and time.monotonic() - dernier_signal >= 1.0:
                                progress_callback({"stage": "PARCOURS_MAGASINS", "magasin": rel,
                                                   "dossiers": inventaire["dossiers"],
                                                   "fichiers": inventaire["fichiers"],
                                                   "chemin": Path(entry.path).relative_to(root).as_posix()})
                                dernier_signal = time.monotonic()
                except OSError:
                    inventaire["erreurs_parcours"] += 1
                    if len(inventaire["exemples_erreurs"]) < max_listes:
                        inventaire["exemples_erreurs"].append(
                            dossier.relative_to(root).as_posix())
                if progress_callback is not None and time.monotonic() - dernier_signal >= 1.0:
                    progress_callback({"stage": "PARCOURS_MAGASINS", "magasin": rel,
                                       "dossiers": inventaire["dossiers"],
                                       "fichiers": inventaire["fichiers"]})
                    dernier_signal = time.monotonic()
            if inventaire["erreurs_parcours"] or inventaire["liens_symboliques_non_suivis"]:
                inventaire["statut"] = "PARCOURS_INCOMPLET_OU_LIENS_NON_SUIVIS"
                erreurs += inventaire["erreurs_parcours"] + inventaire["liens_symboliques_non_suivis"]
        if rel == "runtime/coffre_certifie/local":
            inventaire["réconciliation_local_index"] = _auditer_index_local(
                root, chemins_local, verifier_sha=verifier_sha, max_listes=max_listes)
        if rel == "runtime/recovery":
            inventaire["sorties_alinasync"] = {
                "statut": "PRESENCE_SEULEMENT_CONTENU_NON_REHASHÉ",
                "safe_gzip_fichiers": safe_gzip_shards,
                "safe_gzip_octets": safe_gzip_bytes,
                "safe_gzip_partiels": safe_gzip_partials,
                "jsonl_fichiers": len(unpacked_jsonl),
                "jsonl_octets": unpacked_jsonl_bytes,
                "preuves_fichiers": len(unpacked_proofs),
                "jsonl_sans_preuve": len(unpacked_jsonl - unpacked_proofs),
                "preuves_sans_jsonl": len(unpacked_proofs - unpacked_jsonl),
                "fichiers_partiels": unpacked_partials,
                "preuves_invalides": unpacked_invalid_proofs,
                "jsonl_octets_incoherents": unpacked_size_mismatches,
                "jsonl_sha_differents": unpacked_hash_mismatches,
                "jsonl_sha_erreurs": unpacked_hash_errors,
                "jsonl_sha_verifies": unpacked_hash_verified,
                "jsonl_sha_rehash_demande": bool(verifier_sha),
            }
            erreurs += (unpacked_invalid_proofs + unpacked_size_mismatches
                        + unpacked_hash_mismatches + unpacked_hash_errors)
        info["inventaire_physique"] = inventaire
    return erreurs
#: verdicts qui empêchent les 100 %
BLOQUANTS = ("INCONNU", "A_SCELLER", "A_PROUVER", "EN_COURS", "EXTERNE_NON_MANIFESTE")


def _correspond(rel: str, motif: str) -> bool:
    a, b = rel.split("/"), motif.split("/")
    if len(a) < len(b):
        return False
    for x, m in zip(a, b, strict=False):
        if m == "*":
            continue
        if m.endswith("*"):
            if not x.startswith(m[:-1]):
                return False
        elif x != m:
            return False
    return True


def zone_de(rel: str) -> Zone | None:
    for z in ZONES:
        if _correspond(rel, z.motif):
            return z
    return None


def est_donnee(nom: str) -> bool:
    n = nom.lower()
    return not est_fichier_controle(n) and any(n.endswith(e) for e in EXTENSIONS_DONNEES)


def est_fichier_controle(nom: str) -> bool:
    """Recognize sidecars/catalog receipts separately from market-data payloads."""
    n = nom.lower()
    return n in NOMS_CONTROLE or any(n.endswith(suffix) for suffix in SUFFIXES_CONTROLE)


def _cle(rel: str) -> str:
    return rel.replace("\\", "/").lower()


def _tronc(nom: str) -> str:
    import re
    base = nom[:-3] if nom.endswith(".gz") else nom
    base = base[:-6] if base.endswith(".jsonl") else base
    return re.sub(r"_\d{10,}$", "", base)


class Coffre:
    """Ce que le certificateur dit avoir scellé : clés exactes et préfixes connus par ruban logique."""

    def __init__(self, root: Path) -> None:
        try:
            etat = json.loads((root / ETAT_COFFRE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            etat = {}
        self.par_cle = {_cle(k): v for k, v in etat.items() if isinstance(v, dict)}
        self.prefixes: dict[str, set[tuple[int, str]]] = {}
        for k, v in self.par_cle.items():
            ens = self.prefixes.setdefault(_tronc(PurePosixPath(k).name), set())
            if v.get("prefixe_octets") and v.get("prefixe_sha256"):
                ens.add((int(v["prefixe_octets"]), str(v["prefixe_sha256"])))
            for p in v.get("prefixes_precedents") or []:
                if isinstance(p, list) and len(p) == 2 and p[0] and p[1]:
                    ens.add((int(p[0]), str(p[1])))


def _sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with chemin.open("rb") as f:
        for bloc in iter(lambda: f.read(4 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def _sha256_contenu_gzip(chemin: Path) -> str:
    """Même identité logique que le registre du certificateur : JSONL décompressé."""
    h = hashlib.sha256()
    with gzip.open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(4 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def verdict_scellement(chemin: Path, rel: str, taille: int, coffre: Coffre, *, verifier_sha: bool) -> tuple[str, str]:
    """(verdict, détail) d'un ruban de collecte au regard de l'état du certificateur."""
    e = coffre.par_cle.get(_cle(rel))
    nom = chemin.name
    if nom.endswith(".gz"):
        idx = chemin.with_name(nom + ".idx.json")
        if idx.is_file():
            try:
                d = json.loads(idx.read_text(encoding="utf-8"))
                empreinte = str(d["sha256_clair"])
                if (int(d["taille_clair"]), empreinte) in coffre.prefixes.get(_tronc(nom), set()) and \
                        int(d["octets_archive"]) == taille:
                    if not verifier_sha:
                        return "SCELLE_SELON_INDEX", "index lié à un préfixe scellé ; contenu actuel non relu"
                    if _sha256_contenu_gzip(chemin) == empreinte:
                        return "SCELLE", "archive compressée : SHA-256 du JSONL vérifié"
                    return "A_PROUVER", "archive modifiée depuis son index"
            except (OSError, EOFError, ValueError, KeyError, zlib.error) as exc:
                _noter_echec("datasets/recensement_donnees.py:coffre_prefix", exc)
        if e and int(e.get("taille", -1)) == taille:
            attendu = e.get("sha256")
            if isinstance(attendu, str) and len(attendu) == 64:
                if not verifier_sha:
                    return "SCELLE_SELON_ETAT", "état du certificateur lié à ce fichier ; contenu actuel non relu"
                try:
                    if _sha256_contenu_gzip(chemin) == attendu:
                        return "SCELLE", "archive scellée : SHA-256 du JSONL vérifié"
                except (OSError, EOFError, ValueError, zlib.error) as exc:
                    _noter_echec("datasets/recensement_donnees.py:archive_illisible", exc)   # 30/11 : avalee mais COMPTEE
            return "A_PROUVER", "taille identique à l'état, SHA-256 du contenu absent ou différent"
        if e:
            return "EN_COURS", "archive modifiée depuis son scellement"
        if coffre.prefixes.get(_tronc(nom)):
            # 23/11/2026 : une ROTATION dont le ruban vivant a été scellé au fil de l'eau. Son contenu est sans doute
            # déjà au coffre, mais l'état n'en garde plus la preuve (8 préfixes par chemin). La sceller en entier
            # créerait des doublons : elle se PROUVE par identité, elle ne se scelle pas à l'aveugle.
            return "A_PROUVER", "rotation d'un ruban scellé au fil de l'eau ; preuve d'état périmée"
        return "A_SCELLER", "archive jamais scellée"
    if e:
        scelle = int(e.get("prefixe_octets") or e.get("taille") or 0)
        if scelle > taille:
            return "A_PROUVER", "ruban raccourci depuis son scellement ; contenu actuel inconnu"
        if scelle == taille:
            attendu = (e.get("prefixe_sha256") if e.get("prefixe_octets") == taille
                       else e.get("sha256") if e.get("taille") == taille else None)
            if not isinstance(attendu, str) or len(attendu) != 64:
                return "A_PROUVER", "empreinte du contenu scellé absente ou invalide"
            if not verifier_sha:
                return "SCELLE_SELON_ETAT", "état lié au ruban ; contenu actuel non relu"
            try:
                if _sha256_fichier(chemin) == attendu:
                    return "SCELLE", "SHA-256 du ruban courant vérifié"
            except OSError as exc:
                _noter_echec("datasets/recensement_donnees.py:ruban_illisible", exc)   # 30/11 : avalee mais COMPTEE
            return "A_PROUVER", "contenu courant absent, illisible ou différent de l'état"
        return "EN_COURS", f"{taille - scelle:,} octets attendent le prochain passage"
    connus = {n for n, _ in coffre.prefixes.get(_tronc(nom), set())}
    if taille in connus:
        if not verifier_sha:
            return "SCELLE_SELON_ETAT", "longueur d'un préfixe scellé ; empreinte non relue"
        sha = _sha256_fichier(chemin)
        if (taille, sha) in coffre.prefixes.get(_tronc(nom), set()):
            return "SCELLE", "contenu identique à un préfixe scellé (ruban déplacé)"
    return "A_SCELLER", "aucune trace au coffre"


def _verdict_de_la_preuve(preuves: dict, shards_au_coffre: set[str], rel: str, entree_os: Any,
                          verdict: str, detail: str) -> tuple[str, str]:
    """Un « à prouver » devient SCELLE si ``tools/prouver_scellement.py`` l'a prouvé par identité, sur CE contenu
    (taille et date inchangées), et que ses lignes absentes, s'il y en avait, sont au coffre."""
    p = preuves.get(rel)
    if not isinstance(p, dict):
        return verdict, detail
    try:
        st = entree_os.stat()
    except OSError:
        return verdict, detail
    if p.get("taille") != st.st_size or p.get("mtime_ns") != st.st_mtime_ns:
        return verdict, "preuve périmée : le fichier a changé depuis"
    ruban = p.get("ruban_des_absentes")
    if ruban and ruban.replace(".gz", "").replace(".jsonl", "") + ".jsonl.gz" not in shards_au_coffre:
        return verdict, f"prouvé ; ses {p.get('absentes_versees')} ligne(s) absente(s) attendent leur scellement"
    return "SCELLE_SELON_PREUVE", (f"prouvé par identité au passage : {p.get('presentes')} ligne(s) déjà au coffre"
                                  + (f", {p.get('absentes_versees')} absente(s) versée(s)" if ruban else ""))


def _sniffer(chemin: Path) -> tuple[str, str] | None:
    try:
        ouvrir = gzip.open if chemin.name.endswith(".gz") else open
        with ouvrir(chemin, "rt", encoding="utf-8", errors="replace") as f:
            for ligne in f:
                if ligne.strip():
                    return sniffer_famille(json.loads(ligne))
    except (OSError, ValueError, EOFError):
        return None
    return None


def _manifeste_externe(root: Path, dossier: str) -> dict[str, Any]:
    try:
        return json.loads((root / dossier / "MANIFESTE.json").read_text(encoding="utf-8")).get("fichiers", {})
    except (OSError, ValueError, AttributeError):
        return {}


def recenser(root: Path, *, verifier_sha: bool = False, max_listes: int = 200,
             progress_callback: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Parcourt le projet et rend la couverture. Ne modifie rien."""
    root = Path(root).resolve()
    t0 = time.time()
    coffre = Coffre(root)
    manifestes = {z.motif: _manifeste_externe(root, z.motif) for z in ZONES if z.genre == "EXTERNE"}
    try:
        preuves = json.loads((root / PREUVES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        preuves = {}
    try:
        index = json.loads((root / INDEX_COFFRE).read_text(encoding="utf-8"))
        shards_au_coffre = {PurePosixPath(str(s.get("shard"))).name.split("__", 1)[-1]
                            for s in index.get("shards", []) if isinstance(s, dict)}
    except (OSError, ValueError, AttributeError):
        shards_au_coffre = set()
    totaux: dict[str, list[int]] = {}
    zones_vues: dict[str, dict[str, Any]] = {}
    listes: dict[str, list[dict[str, Any]]] = {"INCONNU": [], "A_SCELLER": [], "A_PROUVER": [],
                                               "EXTERNE_NON_MANIFESTE": []}
    a_sceller: list[dict[str, Any]] = []
    a_prouver_gz: list[dict[str, Any]] = []
    non_parcourus: dict[str, str] = {}
    erreurs_parcours: list[dict[str, str]] = []
    erreurs_parcours_count = 0
    liens_symboliques_non_suivis = 0
    echantillons_liens_symboliques: list[str] = []
    fichiers_de_controle = 0
    octets_de_controle = 0
    echantillons_de_controle: list[str] = []
    fichiers_vus = dossiers_vus = entrees_vues = 0
    dernier_signal_projet = time.monotonic()
    if progress_callback is not None:
        progress_callback({"stage": "PARCOURS_PROJET", "dossiers_vus": 0, "entrees_vues": 0,
                           "fichiers_de_donnees": 0, "fichiers_de_controle": 0, "chemin": "."})

    def noter_erreur_parcours(rel: str, operation: str, exc: OSError) -> None:
        nonlocal erreurs_parcours_count
        erreurs_parcours_count += 1
        if len(erreurs_parcours) < max_listes:
            erreurs_parcours.append({
                "path": rel or ".",
                "operation": operation,
                "error": type(exc).__name__,
            })

    class ParcoursDossier:
        """Stream one directory and convert I/O failures into an incomplete scan."""

        def __init__(self, path: Path, rel: str):
            self.path = path
            self.rel = rel
            self.it = None

        def __enter__(self):
            try:
                self.it = os.scandir(self.path)
            except OSError as exc:
                noter_erreur_parcours(self.rel, "ouvrir_dossier", exc)
            return self

        def __iter__(self):
            return self

        def __next__(self):
            if self.it is None:
                raise StopIteration
            try:
                return next(self.it)
            except StopIteration:
                raise
            except OSError as exc:
                noter_erreur_parcours(self.rel, "iterer_dossier", exc)
                try:
                    self.it.close()
                except OSError as fermeture:
                    noter_erreur_parcours(self.rel, "fermer_dossier", fermeture)
                self.it = None
                raise StopIteration from exc

        def __exit__(self, *_):
            if self.it is not None:
                try:
                    self.it.close()
                except OSError as exc:
                    noter_erreur_parcours(self.rel, "fermer_dossier", exc)
                self.it = None
            return False

    def noter(verdict: str, rel: str, taille: int, zone: str, detail: str, famille: str | None = None) -> None:
        t = totaux.setdefault(verdict, [0, 0])
        t[0] += 1
        t[1] += taille
        zv = zones_vues.setdefault(zone, {"fichiers": 0, "octets": 0, "verdicts": {}})
        zv["fichiers"] += 1
        zv["octets"] += taille
        zv["verdicts"][verdict] = zv["verdicts"].get(verdict, 0) + 1
        if verdict in listes and len(listes[verdict]) < max_listes:
            listes[verdict].append({"fichier": rel, "octets": taille, "detail": detail, "famille": famille})
        if verdict == "A_SCELLER" and famille:
            a_sceller.append({"fichier": rel, "famille": famille[0], "source": famille[1]})
        if verdict == "A_PROUVER" and famille and rel.endswith(".gz"):
            # le certificateur sait prouver une archive .gz lui-même (identités du coffre préchargées sur sa période)
            a_prouver_gz.append({"fichier": rel, "famille": famille[0], "source": famille[1]})

    pile = [""]
    while pile:
        rel_d = pile.pop()
        dossiers_vus += 1
        with ParcoursDossier(root / rel_d if rel_d else root, rel_d) as it:
            for e in it:
                entrees_vues += 1
                maintenant = time.monotonic()
                if progress_callback is not None and maintenant - dernier_signal_projet >= 1.0:
                    progress_callback({"stage": "PARCOURS_PROJET", "dossiers_vus": dossiers_vus,
                                       "entrees_vues": entrees_vues,
                                       "fichiers_de_donnees": fichiers_vus,
                                       "fichiers_de_controle": fichiers_de_controle,
                                       "liens_symboliques_non_suivis": liens_symboliques_non_suivis,
                                       "chemin": rel_d or "."})
                    dernier_signal_projet = maintenant
                rel = f"{rel_d}/{e.name}" if rel_d else e.name
                try:
                    if e.is_symlink():
                        liens_symboliques_non_suivis += 1
                        if len(echantillons_liens_symboliques) < max_listes:
                            echantillons_liens_symboliques.append(rel)
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name in ELAGUES:
                            continue
                        z = zone_de(rel)
                        if z is not None and z.genre in NON_PARCOURUS and _correspond(rel, z.motif) and \
                                len(rel.split("/")) == len(z.motif.split("/")):
                            non_parcourus[rel] = f"{z.genre} : {z.pourquoi}"
                            continue
                        pile.append(rel)
                        continue
                    if not e.is_file(follow_symlinks=False):
                        continue
                    taille = e.stat().st_size
                    if est_fichier_controle(e.name):
                        fichiers_de_controle += 1
                        octets_de_controle += taille
                        if len(echantillons_de_controle) < max_listes:
                            echantillons_de_controle.append(rel)
                        continue
                    if not est_donnee(e.name):
                        continue
                    fichiers_vus += 1
                except OSError as exc:
                    noter_erreur_parcours(rel, "inspecter_entree", exc)
                    continue
                z = zone_de(rel)
                nom_zone = z.motif if z else "(aucune règle)"
                if z is None:
                    noter("INCONNU", rel, taille, nom_zone, "dossier sans règle de recensement")
                elif z.genre == "EXTERNE":
                    sous = rel[len(z.motif) + 1:]
                    m = manifestes.get(z.motif, {}).get(sous)
                    if m:
                        noter("EXTERNE_VALIDE" if m.get("statut") == "EXTERNAL_VALIDATED" else "PAR_CONCEPTION",
                              rel, taille, nom_zone, str(m.get("statut")))
                    else:
                        noter("EXTERNE_NON_MANIFESTE", rel, taille, nom_zone, "fichier absent du manifeste")
                elif taille == 0:
                    noter("VIDE", rel, taille, nom_zone, "fichier vide : rien à certifier")
                elif z.genre == "COLLECTE" and e.name in OPERATIONNELS:
                    noter("PAR_CONCEPTION", rel, taille, nom_zone, f"OPERATIONNEL : {OPERATIONNELS[e.name]}")
                elif z.genre == "COLLECTE":
                    motif = motif_non_certifie(e.name)
                    fam = detecter_famille(e.name) or (None if motif else _sniffer(Path(e.path)))
                    if fam is None:
                        noter("PAR_CONCEPTION" if motif else "INCONNU", rel, taille, nom_zone,
                              motif or "zone de collecte, famille non reconnue (ni par le nom, ni par le contenu)")
                    else:
                        v, detail = verdict_scellement(Path(e.path), rel, taille, coffre, verifier_sha=verifier_sha)
                        session = rel.split("/")[2] if rel.startswith("runtime/archive/session_") else ""
                        # la garantie de l'archiveur prime sur la règle des rotations : une session archivée (même
                        # compressée) n'est PAS une rotation d'un ruban vivant
                        if v in ("A_SCELLER", "A_PROUVER") and session:
                            if session[len("session_"):] >= REGLE_ARCHIVEUR_DEPUIS:
                                v, detail = "SCELLE_SELON_ARCHIVEUR", (
                                    "garanti à l'archivage par la règle du 11/11/2026 ; contenu actuel non relu")
                            else:
                                v, detail = "A_PROUVER", "session antérieure à la règle de l'archiveur, sans trace d'état"
                        if v == "A_PROUVER":
                            v, detail = _verdict_de_la_preuve(preuves, shards_au_coffre, rel, e, v, detail)
                        noter(v, rel, taille, nom_zone, detail, fam)
                else:
                    noter("PAR_CONCEPTION", rel, taille, nom_zone, f"{z.genre} : {z.pourquoi}")
    bloquants = sum(totaux.get(v, [0])[0] for v in BLOQUANTS)
    n = sum(t[0] for t in totaux.values())
    parcours_complet = erreurs_parcours_count == 0 and liens_symboliques_non_suivis == 0
    couverture_parcours = (
        round(100.0 * (n - bloquants) / n, 4)
        if parcours_complet and n else (0.0 if parcours_complet else None)
    )
    parcours_certifie = parcours_complet and n > 0 and bloquants == 0
    preuves_non_relues = sum(totaux.get(v, [0])[0] for v in (
        "SCELLE_SELON_INDEX", "SCELLE_SELON_ETAT", "SCELLE_SELON_PREUVE", "SCELLE_SELON_ARCHIVEUR"))
    statuts_recus = _statuts_recus_magasins(root) if non_parcourus else {}
    magasins = {}
    for rel in sorted(non_parcourus):
        if not non_parcourus[rel].startswith("MAGASIN :"):
            continue
        preuve = PREUVES_INDICATIVES_MAGASINS.get(rel)
        magasins[rel] = {
            "statut": "EXHAUSTIVITE_NON_PROUVEE",
            "recu_statut": statuts_recus.get(rel, "RECU_ABSENT"),
            "preuve_indicative": preuve,
            "preuve_presente": bool(preuve and not (root / preuve).is_symlink() and (root / preuve).is_file()),
            "motif": non_parcourus[rel],
        }
    erreurs_magasins = _auditer_magasins_physiques(
        root, magasins, verifier_sha=verifier_sha, max_listes=max_listes,
        progress_callback=progress_callback)
    catalogue_safe = _auditer_catalogue_safe(root, progress_callback=progress_callback)
    unpacked_physical = (magasins.get("runtime/recovery", {}).get("inventaire_physique", {})
                         .get("sorties_alinasync", {}))
    alinasync = _auditer_chaine_alinasync(root, catalogue_safe, unpacked_physical)
    audits_locaux = (magasins.get("runtime/coffre_certifie/local", {})
                     .get("inventaire_physique", {}).get("réconciliation_local_index", {}))
    integrite_magasins_ok = (
        erreurs_magasins == 0
        and not magasins
        and catalogue_safe.get("statut") == "TOUTES_PARTITIONS_ET_IDENTITES_VERIFIEES"
        and audits_locaux.get("statut") == "PARITÉ_ET_SHA_VÉRIFIÉS"
    )
    return {
        "schema": "hypersmart.recensement_donnees.v2", "genere_ms": int(time.time() * 1000),
        "duree_s": round(time.time() - t0, 1), "dossiers_parcourus": dossiers_vus,
        "entrees_parcourues": entrees_vues, "fichiers_de_donnees": n,
        "complet": parcours_complet,
        "couverture_pct": couverture_parcours,
        "perimetre_couverture_pct": "fichiers de données; reçus et sidecars comptés séparément",
        "cent_pour_cent_parcours": parcours_certifie,
        "cent_pour_cent": parcours_certifie and integrite_magasins_ok and preuves_non_relues == 0,
        "couverture_globale_pct": (couverture_parcours
                                    if parcours_certifie and integrite_magasins_ok and preuves_non_relues == 0
                                    else None),
        "preuves_non_relues": preuves_non_relues,
        "magasins_non_verifies": magasins,
        "erreurs_audit_magasins": erreurs_magasins,
        "catalogue_safe": catalogue_safe,
        "alinasync": alinasync,
        "erreurs_parcours": {"count": erreurs_parcours_count, "samples": erreurs_parcours},
        "liens_symboliques_non_suivis": liens_symboliques_non_suivis,
        "echantillons_liens_symboliques": echantillons_liens_symboliques,
        "fichiers_de_controle": fichiers_de_controle,
        "octets_de_controle": octets_de_controle,
        "echantillons_de_controle": echantillons_de_controle,
        "totaux": {k: {"fichiers": v[0], "octets": v[1]} for k, v in sorted(totaux.items())},
        "zones": dict(sorted(zones_vues.items(), key=lambda kv: -kv[1]["octets"])),
        "non_parcourus": non_parcourus, "listes": listes, "a_sceller": a_sceller, "a_prouver_gz": a_prouver_gz,
    }


def ecrire_rapport(root: Path, rapport: dict[str, Any]) -> Path:
    chemin = Path(root) / RAPPORT
    chemin.parent.mkdir(parents=True, exist_ok=True)
    # Chaque passe possède son propre temporaire : deux certificateurs ne doivent jamais écrire dans le même .tmp.
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=chemin.parent,
                                         prefix=chemin.name + ".", suffix=".tmp", delete=False) as flux:
            tmp = Path(flux.name)
            json.dump(rapport, flux, ensure_ascii=False, indent=1)
            flux.flush()
            os.fsync(flux.fileno())
        for i in range(8):
            try:
                os.replace(tmp, chemin)
                break
            except PermissionError:
                if i == 7:
                    raise
                time.sleep(0.25 * (i + 1))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return chemin


__all__ = ["ZONES", "Zone", "zone_de", "est_donnee", "recenser", "ecrire_rapport", "verdict_scellement", "Coffre"]
