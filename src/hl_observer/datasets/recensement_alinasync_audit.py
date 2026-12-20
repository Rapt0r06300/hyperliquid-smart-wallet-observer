"""Read-only reconciliation of SAFE catalogs and AlinaSync shard provenance."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections import Counter
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from hl_observer.datasets.alina_unpack_contract import (
    sync_report_matches_alinasync_chain,
    unpack_report_contract,
)
from hl_observer.datasets.coffre_certifie import sniffer_famille
from hl_observer.datasets.flux_compresse import ouvrir_lecture
from hl_observer.datasets.presence_en_ligne import VueEnLigne

INDEX_COFFRE = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"


def _windows_io_path(path: Path) -> Path:
    """Use AlinaSync's canonical Windows extended-path conversion at I/O boundaries."""
    try:
        from tools.restore_alina import _windows_io_path as convert
    except ModuleNotFoundError:
        from restore_alina import _windows_io_path as convert
    return convert(Path(path))


def _identite_stat_fichier(info: os.stat_result) -> tuple[int, int, int, int, int]:
    """Capture enough file metadata to detect a replacement or mutation during a read."""
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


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
        self.online = 0  # tache H : shards retires du disque, en ligne avec le meme SHA
        self._vue_en_ligne: VueEnLigne | None = None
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
                from tools.restore_alina import _safe_component
            except ModuleNotFoundError:
                from restore_alina import _safe_component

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
                f"{self._safe_component(dataset_id)}.jsonl.gz"  # zstd-ok: fragment SAFE d'AlinaSync, jamais converti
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
            # tache H : absent du disque mais en ligne a l'identique (taille + SHA du registre) = present en ligne.
            if self._vue().compte(candidate, sha256=digest, octets=size):
                self.online += 1
                self.matched += 1
                return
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

    def _vue(self) -> VueEnLigne:
        if self._vue_en_ligne is None:
            self._vue_en_ligne = VueEnLigne(self.root)
        return self._vue_en_ligne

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
            **({"shards_en_ligne": self.online, **self._vue().champs_raison()} if self._vue().active else {}),
            "sha_contenu_relu": False,
            "methode": "SHA catalogue + SHA AlinaSync par shard + stat physique stable; aucun rehash du contenu",
        }

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None
            self.cursor = None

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
    actifs_en_ligne = remplacés_en_ligne = 0  # tache H (Grok Bot), fusionnee avec la version locale du 15/12
    vue = VueEnLigne(root)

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
                # tache H : un lien reste un ecart ; absent + inscrit en ligne avec ce SHA et cette taille = en ligne.
                if not lien and vue.compte(candidate, sha256=row.get("sha256"), octets=row.get("octets")):
                    if catégorie == "ACTIF":
                        actifs_en_ligne += 1
                    else:
                        remplacés_en_ligne += 1
                    continue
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
        # tâche H (Grok Bot) : champs « en ligne » seulement s il existe un index en ligne ; sinon rapport inchangé.
        **({"shards_actifs_en_ligne": actifs_en_ligne, "shards_remplacés_en_ligne": remplacés_en_ligne,
            **vue.champs_raison()} if vue.active else {}),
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

def _sha256_fichier(chemin: Path) -> str:
    h = hashlib.sha256()
    with chemin.open("rb") as f:
        for bloc in iter(lambda: f.read(4 << 20), b""):
            h.update(bloc)
    return h.hexdigest()

def _sha256_contenu_gzip(chemin: Path) -> str:
    """Même identité logique que le registre du certificateur : JSONL décompressé."""
    h = hashlib.sha256()
    with ouvrir_lecture(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(4 << 20), b""):
            h.update(bloc)
    return h.hexdigest()

def _sniffer(chemin: Path) -> tuple[str, str] | None:
    try:
        ouvrir = ouvrir_lecture   # gzip, zstd ou clair, reconnus à leurs premiers octets (même lecture que gzip.open / open)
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
