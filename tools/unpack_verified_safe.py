#!/usr/bin/env python3
"""Optional fail-closed expansion of an already SHA-certified SAFE corpus.

Invoked only by ALINA_SYNC_COMPLETE after RESTORE_REPORT proves exact SAFE
materialization. Never touches GitHub, private keys, trading, or unselected assets.
"""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import time
import zlib
from pathlib import Path
from typing import Any

CANONICAL_REPOSITORY = "Rapt0r06300/hyperliquid-smart-wallet-observer"
RESERVE_BYTES = 1024 ** 3
MAX_SINGLE_FILE_BYTES = (1 << 32) - 1
MAX_JSONL_RECORD_BYTES = 64 * 1024 * 1024


def _windows_io_path(path: Path) -> Path:
    """Reuse the restore layer's extended-path handling for every corpus file."""
    try:
        from tools.restore_alina import _windows_io_path as normalize
    except ModuleNotFoundError:
        from restore_alina import _windows_io_path as normalize
    return normalize(Path(path))


class SafeUnpackError(RuntimeError):
    pass


def _hash(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def _json_atomic(path: Path, value: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".partial")
    if path.is_symlink() or tmp.is_symlink():
        raise SafeUnpackError(f"unsafe output symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _catalog_safe_bytes(
    index_path: Path,
    destination: Path,
    digest: str,
    *,
    family_prefix: str | None = None,
    include_metadata: bool = False,
) -> tuple[dict[Path, tuple[Any, ...]], list[str]]:
    """Re-derive the selected gzip identities from the SHA-bound catalog."""
    if index_path.is_symlink() or not index_path.is_file():
        raise SafeUnpackError("canonical catalog missing or symlinked")
    if _hash(index_path) != digest:
        raise SafeUnpackError("canonical DATA_INDEX changed after SAFE restoration")
    try:
        from tools.partitioned_data_index import select_index_rows
        from tools.restore_alina import _safe_component
    except ModuleNotFoundError:
        from partitioned_data_index import select_index_rows
        from restore_alina import _safe_component
    try:
        _metadata, rows = select_index_rows(
            index_path,
            lambda row: (
                row.get("quality_status") == "SAFE"
                and (
                    family_prefix is None
                    or str(row.get("family") or "").startswith(family_prefix)
                )
            ),
        )
    except (ValueError, OSError, TypeError) as exc:
        raise SafeUnpackError(f"canonical catalog partition verification failed: {exc}") from exc
    if _hash(index_path) != digest:
        raise SafeUnpackError("canonical DATA_INDEX changed during SAFE selection")
    expected: dict[Path, tuple[Any, ...]] = {}
    families: set[str] = set()
    for row in rows:
        if (row.get("replay_compatible") is not True
                or row.get("validation_allowed") is False
                or row.get("asset_verified") is False):
            raise SafeUnpackError("SAFE catalog row is not replay-admissible")
        sha = str(row.get("sha256") or "").lower()
        size = row.get("bytes")
        tag = str(row.get("release_tag") or "")
        ident = str(row.get("dataset_id") or "")
        if (not tag or not ident or type(size) is not int or size <= 0
                or re.fullmatch(r"[0-9a-f]{64}", sha) is None):
            raise SafeUnpackError("SAFE catalog row has no valid compressed byte identity")
        path = (
            destination / "usable" / "shards" / _safe_component(tag)
            / (_safe_component(ident) + ".jsonl.gz")
        )
        if path in expected:
            raise SafeUnpackError(f"duplicated SAFE shard output path: {path}")
        expected[path] = (
            (size, sha, ident, str(row.get("family") or ""), tag)
            if include_metadata else (size, sha)
        )
        families.add(str(row.get("family") or ""))
    return expected, sorted(families)


VAR_SCEAUX_SEULS = "ALINA_SAFE_SEAL_ONLY"
# 23/11/2026 -- PERIMETRE DU DEBALLAGE. La restauration certifie TOUT le corpus SAFE (1 792 577 shards,
# 18 familles) ; mais CopyVault est la SEULE famille active (AGENTS.md : les autres sont
# DISABLED_BY_SCOPE) et le seul lecteur du deballage est le pont CopyVault. Deballer les 1 777 000
# autres shards coutait des HEURES (mesure : 7 Mo/s, 523 ouvertures de fichier par seconde, ~6 h)
# pour un resultat que personne ne lit. Le deballage se limite donc aux familles `copy_vault_*` ;
# la restauration et ses controles d'integrite restent COMPLETS. `ALINA_DEBALLER_TOUTES_FAMILLES=1`
# retablit l'ancien comportement.
VAR_TOUTES_FAMILLES = "ALINA_DEBALLER_TOUTES_FAMILLES"
PREFIXE_ACTIF = "copy_vault_"


def prefixe_de_deballage(demande: str | None = "auto") -> str | None:
    if demande != "auto":
        return demande
    return None if os.environ.get(VAR_TOUTES_FAMILLES, "").strip() == "1" else PREFIXE_ACTIF


def _sceaux_seuls(demande=None) -> bool:
    """Mode SCEAU SEUL : prouver chaque shard sans ecrire le JSONL de 2,31 To.

    POURQUOI (20/11/2026). L extraction complete reclame 2 541 100 634 405 octets quand la
    machine en offre 756 833 452 032 : elle ne peut PAS aboutir ici, et le pont Copy-Vault
    exigeant `SAFE_UNPACK_COMPLETE`, 1 792 577 shards restaient invisibles au labo pour
    toujours. Ce mode garde TOUTES les verifications -- taille annoncee, validite JSON de
    chaque ligne, saut de ligne final, re-controle du SHA de l archive -- et ecrit le meme
    sceau `alina.safe_jsonl_proof.v1`. Il n omet QUE l ecriture du JSONL, que le pont sait
    desormais relire en flux depuis l archive. Cout disque : ~200 octets par shard au lieu
    de 1,4 Mo, soit ~360 Mo au total.
    """
    if demande is not None:
        return bool(demande)
    brut = os.environ.get(VAR_SCEAUX_SEULS, "").strip().lower()
    return brut in {"1", "true", "oui", "on", "yes"}


def expand_safe_corpus(
    destination: Path, *, catalog_sha256: str, catalog_path: Path,
    seal_only: bool | None = None, famille_prefixe: str | None = "auto",
) -> dict:
    sceaux_seuls = _sceaux_seuls(seal_only)
    prefixe = prefixe_de_deballage(famille_prefixe)
    destination_display = Path(destination).resolve()
    destination = _windows_io_path(destination_display)
    catalog_path = _windows_io_path(Path(catalog_path).absolute())
    # All paths derived from destination now retain the extended Windows
    # prefix, including deeply nested immutable Release and dataset names.
    # Invalidate any prior success before every validation, including missing
    # or mismatched RESTORE_REPORT/catalog. No stale green report may survive.
    _json_atomic(destination / "UNPACK_REPORT.json", {
        "schema": "alina.safe_unpack_report.v1",
        "mode": "SEAL_ONLY" if sceaux_seuls else "FULL_JSONL",
        "status": "UNPACK_IN_PROGRESS_NOT_CERTIFIED",
        "catalog_index_sha256": catalog_sha256,
    })
    certificate = destination / "RESTORE_REPORT.json"
    if certificate.is_symlink() or not certificate.is_file():
        raise SafeUnpackError("missing verified RESTORE_REPORT.json")
    restore_report_bytes = certificate.read_bytes()
    try:
        restored = json.loads(restore_report_bytes.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise SafeUnpackError("invalid RESTORE_REPORT.json") from exc
    restore_report_sha256 = hashlib.sha256(restore_report_bytes).hexdigest()
    classification = restored.get("classification")
    binding = restored.get("catalog_verification")
    selection_scope = str(
        restored.get("selection_scope")
        or (binding.get("selection_scope") if isinstance(binding, dict) else "")
        or "ALL_SAFE_REPLAYABLE"
    )
    if (restored.get("status") != "REPLAY_READY_COMPLETE"
            or restored.get("repository") != CANONICAL_REPOSITORY
            or not isinstance(classification, dict)
            or classification.get("materialization_complete") is not True
            or not isinstance(binding, dict)
            or binding.get("source_index_sha256") != catalog_sha256):
        raise SafeUnpackError("compressed SAFE corpus is not certified for this catalog")
    expected = classification.get("usable_shards")
    if type(expected) is not int or expected <= 0:
        raise SafeUnpackError("no certified SAFE shards to unpack")
    if selection_scope not in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}:
        raise SafeUnpackError("unsupported SAFE restoration scope")
    srcroot = destination / "usable" / "shards"
    outroot = destination / "usable" / "unpacked"
    if any(x.is_symlink() for x in (destination / "usable", srcroot, outroot)):
        raise SafeUnpackError("symlinked SAFE data root")
    expected_gz, catalog_families = _catalog_safe_bytes(
        Path(catalog_path), destination, catalog_sha256,
        family_prefix="copy_vault_" if selection_scope == "COPY_VAULT_ONLY" else None,
    )
    declared_families = restored.get("selection_families")
    if declared_families is None and isinstance(binding, dict):
        declared_families = binding.get("selection_families")
    if declared_families is not None and declared_families != catalog_families:
        raise SafeUnpackError("restore report SAFE family scope does not match canonical catalog")
    if len(expected_gz) != expected:
        raise SafeUnpackError(
            f"certified SAFE catalog count mismatch: {len(expected_gz)} != {expected}"
        )
    sources = sorted(expected_gz)
    if len(sources) != expected:
        raise SafeUnpackError(f"SAFE gzip count mismatch: {len(sources)} != {expected}")
    # Le corpus ENTIER vient d'etre contre-verifie contre la restauration (comptes + familles) ;
    # on ne deballe ensuite que le perimetre actif. Rien n'est deplace ni supprime ailleurs.
    unpack_scope = selection_scope
    if prefixe is not None and selection_scope == "ALL_SAFE_REPLAYABLE":
        selection, _familles = _catalog_safe_bytes(
            Path(catalog_path), destination, catalog_sha256, family_prefix=prefixe,
        )
        if any(s not in expected_gz for s in selection):
            raise SafeUnpackError("active-family SAFE selection is not a subset of the certified corpus")
    else:
        selection = {}
    # Sans aucune famille active dans le corpus, rien a restreindre : deballage complet (ancien comportement).
    if selection:
        sources = sorted(selection)
        unpack_scope = "COPY_VAULT_ONLY"
        print(f"ALINA_UNPACK_SCOPE=COPY_VAULT_ONLY shards={len(sources)}/{expected} "
              f"(familles actives seulement ; restauration complete et verifiee)", file=sys.stderr, flush=True)
    planned = []
    selected_targets: set[Path] = set()
    reused = 0
    physical_jsonl_shards = 0
    quarantined_unsealed = 0
    required_bytes = 0
    # UN ECRAN FIGE NE DIT PAS S IL TRAVAILLE (demande de l operateur, 20/11/2026).
    # Cette planification re-hache les 133 Go d archives AVANT la premiere ligne de sortie :
    # mesure du jour, plus de 30 minutes de silence complet, pendant lesquelles il est
    # impossible de distinguer « ca verifie » de « c est plante ». On a passe la nuit sur
    # cette ambiguite. Un battement regulier coute trois lignes et la supprime.
    _total_a_planifier = len(sources)
    _plan_started_at = time.monotonic()
    _last_plan_report_at = _plan_started_at
    _plan_report_interval = max(1, (_total_a_planifier + 99) // 100)
    for _rang, source in enumerate(sources, 1):
        _now = time.monotonic()
        _deja_verifies = _rang - 1
        if (
            _rang == 1
            or _deja_verifies % _plan_report_interval == 0
            or _now - _last_plan_report_at >= 5.0
        ):
            _ecoule = max(0.0, _now - _plan_started_at)
            _debit = _deja_verifies / _ecoule if _ecoule > 0 else 0.0
            _eta = (
                f"{(_total_a_planifier - _deja_verifies) / _debit:.0f}"
                if _debit > 0 else "INCONNU"
            )
            print(
                f"ALINA_UNPACK_PLANNING verified={_deja_verifies}/{_total_a_planifier} "
                f"next={_rang} elapsed_s={_ecoule:.1f} "
                f"rate_shards_s={_debit:.2f} eta_est_s={_eta} "
                f"already_verified={reused}",
                file=sys.stderr, flush=True,
            )
            _last_plan_report_at = _now
        if source.is_symlink() or source.parent.is_symlink() or not source.is_file():
            raise SafeUnpackError(f"unsafe source: {source}")
        catalog_identity = expected_gz.get(source)
        if catalog_identity is None:
            raise SafeUnpackError(f"non-SAFE gzip in usable corpus: {source}")
        expected_size, expected_sha = catalog_identity
        if source.stat().st_size != expected_size:
            raise SafeUnpackError(f"SAFE gzip size changed: {source}")
        compressed_sha = _hash(source)
        if compressed_sha != expected_sha:
            raise SafeUnpackError(f"SAFE gzip SHA-256 changed after restore: {source}")
        directory = outroot / source.parent.name
        if directory.is_symlink():
            raise SafeUnpackError(f"symlinked unpack directory: {directory}")
        target = directory / source.name[:-3]
        seal = target.with_suffix(".jsonl.alina.json")
        selected_targets.add(target)
        if target.is_symlink() or seal.is_symlink():
            raise SafeUnpackError(f"symlinked unpack target: {target}")
        existing_seal_verified = False
        existing_seal_only = False
        # MODE SCEAU SEUL : le sceau existe SANS son JSONL, et c est normal -- c est tout
        # l interet. Les controles ci-dessous supposent les deux ensemble ; appliques tels
        # quels, ils mettraient le sceau en QUARANTAINE, donc detruiraient la preuve.
        # La reprise se fait alors sur le sceau seul : il lie le SHA de l archive au SHA du
        # JSONL, et le pont re-verifie LES DEUX a la lecture.
        # UN SCEAU VALIDE, SEUL, EST UNE PREUVE -- PAS UNE CORRUPTION.
        # La regle ci-dessous ne depend PAS du mode, et c est voulu : la bascule automatique
        # en sceau seul se decide APRES la planification (elle a besoin de `required_bytes`),
        # donc un `if sceaux_seuls` ici ne s activerait jamais au second passage. Le code
        # normal voyait alors un sceau orphelin, le prenait pour un plantage entre l ecriture
        # du JSONL et celle de son recu, et le mettait EN QUARANTAINE -- detruisant la preuve
        # qu on venait de produire. Mesure du 20/11/2026 : `reused=0` au second passage et un
        # sceau deplace dans quarantine/unsealed_unpacked/.
        if not target.exists() and seal.is_file() and not seal.is_symlink():
            try:
                preuve = json.loads(seal.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError) as exc:
                raise SafeUnpackError(f"unreadable extracted proof: {seal}") from exc
            if (preuve.get("schema") != "alina.safe_jsonl_proof.v1"
                    or preuve.get("compressed_sha256") != compressed_sha):
                raise SafeUnpackError(f"stale extracted proof: {seal}")
            if sceaux_seuls:
                reused += 1
                continue
            # A previous seal-only run is not a physical extraction. Keep the
            # seal as an independent certificate and rebuild the JSONL now
            # that the caller explicitly requests/has room for materialization.
            existing_seal_verified = True
            existing_seal_only = True
        if target.exists() != seal.exists() and not existing_seal_verified:
            # Interrupted crashes can occur between renaming a JSONL and
            # publishing its independent hash receipt. Never trust or delete
            # this unsealed output: preserve it and rebuild from the SHA-bound
            # compressed source on the next attempt.
            found = target if target.exists() else seal
            if not found.is_file() or found.is_symlink():
                raise SafeUnpackError(f"unverifiable unsealed extraction: {found}")
            quarantine_dir = (
                destination / "quarantine" / "unsealed_unpacked" / source.parent.name
            )
            if quarantine_dir.is_symlink():
                raise SafeUnpackError(f"unsafe extraction quarantine: {quarantine_dir}")
            quarantine_dir.mkdir(parents=True, exist_ok=True)
            quarantine_path = quarantine_dir / (
                found.name + "." + _hash(found)[:16] + ".unsealed"
            )
            if quarantine_path.exists() or quarantine_path.is_symlink():
                raise SafeUnpackError(f"unsealed quarantine collision: {quarantine_path}")
            found.replace(quarantine_path)
            quarantined_unsealed += 1
        if target.exists() or seal.exists():
            if existing_seal_only:
                # A valid seal without a JSONL is the normal result of a
                # seal-only run.  Keep it planned: if there is room we will
                # materialize the JSONL; if not, the post-plan fallback will
                # count it as a verified reuse instead of quarantining it.
                pass
            elif not target.is_file() or not seal.is_file():
                raise SafeUnpackError(f"unsealed previously extracted file: {target}")
            else:
                try:
                    proof = json.loads(seal.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, ValueError) as exc:
                    raise SafeUnpackError(f"unreadable extracted proof: {target}") from exc
                if (proof.get("compressed_sha256") != compressed_sha
                        or proof.get("jsonl_sha256") != _hash(target)
                        or proof.get("jsonl_bytes") != target.stat().st_size):
                    raise SafeUnpackError(f"previous extracted file changed: {target}")
                reused += 1
                physical_jsonl_shards += 1
                continue
        with source.open("rb") as stream:
            stream.seek(-4, 2)
            announced_bytes = int.from_bytes(stream.read(4), "little")
        if announced_bytes == 0:
            raise SafeUnpackError(f"invalid or ambiguous gzip ISIZE: {source}")
        required_bytes += announced_bytes
        planned.append((source, target, seal, announced_bytes, compressed_sha, existing_seal_only))
    _plan_elapsed = max(0.0, time.monotonic() - _plan_started_at)
    _plan_rate = _total_a_planifier / _plan_elapsed if _plan_elapsed > 0 else 0.0
    print(
        f"ALINA_UNPACK_PLANNED verified={_total_a_planifier}/{_total_a_planifier} "
        f"elapsed_s={_plan_elapsed:.1f} rate_shards_s={_plan_rate:.2f} "
        f"already_verified={reused} to_materialize={len(planned)}",
        file=sys.stderr, flush=True,
    )
    # Old previously-expanded SAFE files must never pollute a changed working
    # set. Quarantine only sealed byte-identical outputs; never destroy them.
    stale_outputs = 0
    if selection_scope == "ALL_SAFE_REPLAYABLE" and unpack_scope == "ALL_SAFE_REPLAYABLE":
        for stale in sorted(outroot.glob("*/*.jsonl")):
            if stale in selected_targets:
                continue
            seal = stale.with_suffix(".jsonl.alina.json")
            if (stale.is_symlink() or stale.parent.is_symlink() or seal.is_symlink()
                    or not stale.is_file() or not seal.is_file()):
                raise SafeUnpackError(f"unverifiable stale JSONL: {stale}")
            proof = json.loads(seal.read_text(encoding="utf-8"))
            if (proof.get("jsonl_sha256") != _hash(stale)
                    or proof.get("jsonl_bytes") != stale.stat().st_size):
                raise SafeUnpackError(f"modified stale JSONL: {stale}")
            quarantine_dir = destination / "quarantine" / "stale_unpacked" / stale.parent.name
            if quarantine_dir.is_symlink():
                raise SafeUnpackError(f"symlinked stale quarantine: {quarantine_dir}")
            quarantine_dir.mkdir(parents=True, exist_ok=True)
            archived = quarantine_dir / (stale.name + "." + _hash(stale)[:16] + ".stale")
            archived_seal = archived.with_suffix(archived.suffix + ".alina.json")
            if archived.exists() or archived_seal.exists():
                raise SafeUnpackError(f"stale quarantine destination already exists: {archived}")
            stale.replace(archived)
            seal.replace(archived_seal)
            stale_outputs += 1
    free = shutil.disk_usage(destination).free
    if sceaux_seuls and required_bytes + RESERVE_BYTES > free:
        print(
            f"ALINA_UNPACK_SEAL_ONLY files={len(planned)} reused={reused} "
            f"jsonl_bytes_evites={required_bytes}",
            file=sys.stderr, flush=True,
        )
    if not sceaux_seuls and required_bytes + RESERVE_BYTES > free:
        # BASCULE AUTOMATIQUE ET ANNONCEE (20/11/2026). Refuser ici etait un cul-de-sac : le
        # pont Copy-Vault exige `SAFE_UNPACK_COMPLETE`, donc 1 792 577 shards restaient
        # invisibles au labo FAUTE DE PLACE, sans qu aucune action de l operateur ne puisse y
        # changer quoi que ce soit -- il aurait fallu 2,31 To. On bascule donc en SCEAU SEUL,
        # qui conserve TOUTES les preuves et n omet que l ecriture du JSONL, desormais relu en
        # flux par le pont. Ce n est pas une degradation silencieuse : le mode figure dans le
        # rapport et dans ce message.
        sceaux_seuls = True
        print(
            f"ALINA_UNPACK_SEAL_ONLY_FALLBACK need={required_bytes + RESERVE_BYTES} "
            f"free={free} files={len(planned)} reused={reused} "
            "raison=place_insuffisante_preuves_conservees",
            file=sys.stderr, flush=True,
        )
    if sceaux_seuls:
        # Valid seal-only outputs are already certified.  Do not re-read and
        # rewrite their archives merely to produce the same seal again.
        reused += sum(1 for item in planned if item[5])
        planned = [item for item in planned if not item[5]]
    print(
        f"ALINA_UNPACK_START files={len(planned)} reused={reused} bytes={required_bytes}",
        file=sys.stderr, flush=True,
    )
    created = 0
    written_bytes = 0
    for source, target, seal, announced_bytes, compressed_sha, _existing_seal_only in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".jsonl.partial")
        if tmp.is_symlink():
            raise SafeUnpackError(f"symlinked partial JSONL: {tmp}")
        tmp.unlink(missing_ok=True)
        sha = hashlib.sha256()
        size = 0
        last = b""
        try:
            # En mode SCEAU SEUL on ne cree aucun fichier : contextlib.nullcontext tient la
            # place de la sortie, et `out` vaut None -- les verifications, elles, restent toutes.
            sortie = contextlib.nullcontext() if sceaux_seuls else tmp.open("xb")
            with gzip.open(source, "rb") as inp, sortie as out:
                while True:
                    # Bound allocation before reading: iterating the stream first can
                    # materialize a corrupt multi-gigabyte JSONL record in memory.
                    line = inp.readline(MAX_JSONL_RECORD_BYTES + 1)
                    if not line:
                        break
                    if len(line) > MAX_JSONL_RECORD_BYTES:
                        raise SafeUnpackError(f"oversized JSONL record: {source}")
                    size += len(line)
                    if size > announced_bytes or size > MAX_SINGLE_FILE_BYTES:
                        raise SafeUnpackError(f"gzip size exceeds declared ISIZE: {source}")
                    try:
                        event = json.loads(line)
                    except (ValueError, UnicodeError) as exc:
                        raise SafeUnpackError(f"invalid JSONL record: {source}") from exc
                    if not isinstance(event, dict):
                        raise SafeUnpackError(f"non-object JSONL record: {source}")
                    if out is not None:
                        out.write(line)
                    sha.update(line)
                    last = line[-1:]
            if size != announced_bytes or last != b"\n":
                raise SafeUnpackError(f"JSONL truncation or invalid gzip size: {source}")
            # Protect against replacement/modification between the initial
            # catalog-bound SHA check and the end of a long extraction.
            if _hash(source) != compressed_sha:
                raise SafeUnpackError(f"SAFE gzip modified during extraction: {source}")
            if not sceaux_seuls:
                tmp.replace(target)
            _json_atomic(seal, {
                "schema": "alina.safe_jsonl_proof.v1",
                "compressed_sha256": compressed_sha,
                "jsonl_sha256": sha.hexdigest(),
                "jsonl_bytes": size,
            })
        except (OSError, EOFError, zlib.error, SafeUnpackError) as exc:
            tmp.unlink(missing_ok=True)
            if isinstance(exc, SafeUnpackError):
                raise
            raise SafeUnpackError(f"SAFE gzip extraction failed: {source}: {exc}") from exc
        created += 1
        written_bytes += size
        if not sceaux_seuls:
            physical_jsonl_shards += 1
        if created == 1 or created % 100 == 0 or created == len(planned):
            print(
                f"ALINA_UNPACK_PROGRESS={created}/{len(planned)} bytes={written_bytes}",
                file=sys.stderr, flush=True,
            )
    if _hash(certificate) != restore_report_sha256:
        raise SafeUnpackError("RESTORE_REPORT changed during SAFE extraction")
    if _hash(catalog_path) != catalog_sha256:
        raise SafeUnpackError("DATA_INDEX changed during SAFE extraction")
    # Count materialized JSONL files separately from gzip sources that were
    # validated for streaming. A seal-only run can retain some old JSONL
    # outputs, but it does not promise a complete physical JSONL corpus.
    unpack_scope_shards = len(sources)
    physical_jsonl_available = physical_jsonl_shards == unpack_scope_shards
    physical_mode = physical_jsonl_available
    result = {
        "schema": "alina.safe_unpack_report.v1",
        "status": (
            "SAFE_UNPACK_COMPLETE" if physical_mode
            else "SAFE_SEAL_CERTIFICATION_COMPLETE"
        ),
        "mode": "FULL_JSONL" if physical_mode else "SEAL_ONLY",
        "physical_jsonl_available": physical_jsonl_available,
        "streamable_gzip_available": True,
        "replay_read_mode": "JSONL" if physical_mode else "GZIP_STREAM",
        "catalog_index_sha256": catalog_sha256,
        "restore_report_sha256": restore_report_sha256,
        "selection_scope": selection_scope,
        "selection_families": catalog_families,
        "certified_shards": expected,
        # perimetre effectivement deballe : le pont ne lit QUE celui-ci
        "unpack_scope": unpack_scope,
        "unpack_scope_shards": unpack_scope_shards,
        "unpacked_shards": physical_jsonl_shards,
        "streamable_shards": unpack_scope_shards,
        "created": created,
        "reused_verified": reused,
        "quarantined_stale_outputs": stale_outputs,
        "quarantined_unsealed_outputs": quarantined_unsealed,
        "new_uncompressed_bytes": written_bytes,
        "compressed_safe_retained": True,
        "unpacked_directory": str(destination_display / "usable" / "unpacked"),
    }
    _json_atomic(destination / "UNPACK_REPORT.json", result)
    return result
