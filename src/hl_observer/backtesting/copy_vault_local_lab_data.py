"""SAFE Copy-Vault data inventory, integrity and materialization checks."""

from __future__ import annotations

from hl_observer.backtesting import copy_vault_local_lab as _core
from hl_observer.backtesting.copy_vault_local_lab import (
    _CANONICAL_REPOSITORY,
    _MATERIALIZED_TAPE_NAMES,
    _SAFE_AUDIT_CACHE_SCHEMA,
    _SAFE_AUXILIARY_FAMILIES,
    _SAFE_FAMILIES,
    Any,
    Callable,
    Counter,
    Mapping,
    Path,
    PurePosixPath,
    Sequence,
    ThreadPoolExecutor,
    _historical_exploratory_heartbeat_fallback_is_safe,
    _safe_hash_result,
    _safe_hash_workers,
    _sha256,
    copy_vault_heartbeat_reason,
    hashlib,
    json,
    math,
    os,
)
from hl_observer.datasets.presence_en_ligne import VueEnLigne


def _number(value: object) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite number")
    return number


def _positive_int_timestamp(value: object) -> int | None:
    """Accept only an observed integer timestamp; never coerce ambiguous input."""
    if type(value) is not int or value <= 0:
        return None
    return value


def _copy_vault_catalog_audit(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Expose SAFE Copy-Vault catalog families omitted from execution replay.

    Position and selection rows are receive-time HTTP snapshots. They remain
    visible in the report, but are not silently presented as per-fill economic
    inputs or as historical PnL evidence.
    """
    safe_counts = Counter(
        str(row.get("family") or "")
        for row in rows
        if str(row.get("family") or "").startswith("copy_vault_")
        and row.get("quality_status") == "SAFE"
    )
    unused = {
        family: count
        for family, count in sorted(safe_counts.items())
        if family not in _SAFE_FAMILIES
    }
    reasons = {
        family: (
            "RECEIVE_TIME_HTTP_SNAPSHOT_NOT_PER_FILL_PNL_INPUT"
            if family in {"copy_vault_positions", "copy_vault_selection"}
            else "UNSUPPORTED_COPY_VAULT_FAMILY_NOT_REPLAYED"
        )
        for family in unused
    }
    return {
        "copy_vault_safe_catalog_shards": sum(safe_counts.values()),
        "copy_vault_safe_catalog_by_family": dict(sorted(safe_counts.items())),
        "safe_copy_vault_shards_not_used_for_pnl": sum(unused.values()),
        "safe_copy_vault_shards_not_used_for_pnl_by_family": unused,
        "safe_copy_vault_shards_not_used_for_pnl_reason_by_family": reasons,
    }


def _copy_vault_auxiliary_inventory(
    rows: list[Mapping[str, Any]], recovery_root: Path,
) -> dict[str, dict[str, int]]:
    """Count receive-time SAFE context files without claiming their hashes."""
    counts: dict[str, Counter[str]] = {}
    recovery = Path(recovery_root)
    usable_root = recovery / "usable" / "shards"
    # tache H : racine du depot seulement si recovery_root est bien <racine>/runtime/recovery/full.
    vue = (VueEnLigne(recovery.parents[2]) if recovery.parts[-3:] == ("runtime", "recovery", "full")
           else None)
    en_ligne_actif = vue is not None and vue.active
    for row in rows:
        family = str(row.get("family") or "")
        if (
            not family.startswith("copy_vault_")
            or family in _SAFE_FAMILIES
            or row.get("quality_status") != "SAFE"
        ):
            continue
        family_counts = counts.setdefault(family, Counter())
        family_counts["catalogue_shards"] += 1
        tag = str(row.get("release_tag") or "")
        asset_name = str(row.get("release_asset") or "")
        if (
            not tag or PurePosixPath(tag).name != tag or tag in {".", ".."}
            or "\\" in tag or ":" in tag
            or not asset_name.endswith(".jsonl.gz")  # zstd-ok: actif SAFE du catalogue cloud, jamais converti
            or PurePosixPath(asset_name).name != asset_name
            or "\\" in asset_name or ":" in asset_name
        ):
            family_counts["local_files_unsafe"] += 1
            continue
        path = usable_root / tag / asset_name
        io_path = _core._windows_io_path(path)
        if any(part.is_symlink() for part in (
            recovery / "usable", usable_root, usable_root / tag, io_path,
        )):
            family_counts["local_files_unsafe"] += 1
            continue
        try:
            if io_path.is_file() and path.resolve().is_relative_to(usable_root.resolve()):
                family_counts["local_files_present_unverified"] += 1
            elif en_ligne_actif and vue.compte(path, sha256=row.get("sha256"), octets=row.get("bytes")):
                family_counts["local_files_online"] += 1
            else:
                family_counts["local_files_missing"] += 1
        except OSError:
            family_counts["local_files_unsafe"] += 1
    return {
        family: {
            "catalogue_shards": values["catalogue_shards"],
            "local_files_present_unverified": values["local_files_present_unverified"],
            "local_files_missing": values["local_files_missing"],
            "local_files_unsafe": values["local_files_unsafe"],
            **({"local_files_online": values["local_files_online"]} if en_ligne_actif else {}),
        }
        for family, values in sorted(counts.items())
    }


def _safe_relative_parts(
    value: object, *, expected_prefixes: tuple[tuple[str, ...], ...],
) -> tuple[str, ...]:
    raw = str(value or "")
    parsed = PurePosixPath(raw)
    parts = parsed.parts
    if (
        not parts or not any(parts[:len(prefix)] == prefix for prefix in expected_prefixes)
        or any(part in {"", ".", ".."} or "\\" in part or ":" in part for part in parts)
    ):
        raise ValueError("unsafe catalog-relative path")
    return parts


def _atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    if path.is_symlink() or temporary.is_symlink():
        raise OSError("unsafe symlinked JSON output")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _certificate_index_binding(
    root: Path,
    *,
    catalog_sha256: str,
    safe_copy_vault_rows: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], str | None]:
    """Bind the Copy-Vault admission audit to the Certificateur's current catalog view.

    The Certificateur index is a projection, not shard-payload proof. This check only
    reconciles its current catalog identity and Copy-Vault counts; `_verified_assets`
    still hashes every physical shard before it can enter the lab.
    """
    path = root / "runtime" / "coffre_certifie" / "COFFRE_INDEX.json"
    base: dict[str, Any] = {
        "certificate_index_status": "MISSING",
        "certificate_index_sha256": None,
        "certificate_catalog_sha256": None,
        "certificate_catalog_status": None,
        "certificate_catalog_safe_shards": None,
        "certificate_copy_vault_safe_shards": None,
        "certificate_alinasync_restore_status": None,
        "certificate_alinasync_unpack_status": None,
    }
    if path.is_symlink() or not path.is_file():
        return base, "CERTIFICATE_INDEX_MISSING"
    try:
        index_sha256 = _sha256(path)
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {**base, "certificate_index_status": "INVALID"}, "CERTIFICATE_INDEX_INVALID"
    if not isinstance(index, Mapping) or index.get("schema") != "hypersmart.coffre_certifie.index.v1":
        return {**base, "certificate_index_status": "INVALID"}, "CERTIFICATE_INDEX_INVALID"
    tiers = index.get("tiers")
    safe = tiers.get("SAFE_CLOUD") if isinstance(tiers, Mapping) else None
    if not isinstance(safe, Mapping):
        return {**base, "certificate_index_status": "INVALID"}, "CERTIFICATE_SAFE_CLOUD_TIER_MISSING"
    alinasync = safe.get("alinasync")
    alinasync = alinasync if isinstance(alinasync, Mapping) else {}
    restore = alinasync.get("restauration")
    restore = restore if isinstance(restore, Mapping) else {}
    unpack = alinasync.get("decompression")
    unpack = unpack if isinstance(unpack, Mapping) else {}
    details = {
        **base,
        "certificate_index_status": "READ",
        "certificate_index_sha256": index_sha256,
        "certificate_catalog_sha256": safe.get("catalog_sha256"),
        "certificate_catalog_status": safe.get("catalogue_statut"),
        "certificate_catalog_safe_shards": safe.get("catalogue_safe_shards"),
        "certificate_copy_vault_safe_shards": safe.get("shards_safe"),
        "certificate_alinasync_restore_status": restore.get("statut"),
        "certificate_alinasync_unpack_status": unpack.get("statut"),
    }
    if (
        safe.get("present") is not True
        or safe.get("catalogue_statut") != "PARTITIONS_VERIFIEES"
        or safe.get("catalog_sha256") != catalog_sha256
    ):
        return details, "CERTIFICATE_INDEX_NOT_BOUND_TO_ACTIVE_CATALOG"

    global_families = safe.get("catalogue_safe_par_famille")
    if not isinstance(global_families, Mapping) or not global_families:
        return details, "CERTIFICATE_SAFE_FAMILY_COUNTS_MISSING"
    global_shards = 0
    global_bytes = 0
    global_unknown_sizes = 0
    try:
        for family, counts in global_families.items():
            if not isinstance(family, str) or not isinstance(counts, Mapping):
                raise ValueError("invalid family count entry")
            shards = counts.get("shards")
            byte_count = counts.get("octets")
            unknown_sizes = counts.get("tailles_inconnues")
            if any(type(value) is not int or value < 0 for value in (shards, byte_count, unknown_sizes)):
                raise ValueError("invalid family count value")
            global_shards += shards
            global_bytes += byte_count
            global_unknown_sizes += unknown_sizes
    except (TypeError, ValueError):
        return details, "CERTIFICATE_SAFE_FAMILY_COUNTS_INVALID"
    if (
        global_shards != safe.get("catalogue_safe_shards")
        or global_bytes != safe.get("catalogue_safe_octets_logiques")
        or global_unknown_sizes != safe.get("catalogue_safe_tailles_inconnues")
    ):
        return details, "CERTIFICATE_SAFE_GLOBAL_COUNTS_INCONSISTENT"

    expected_by_family = Counter(str(row.get("family") or "") for row in safe_copy_vault_rows)
    expected_bytes_by_family: Counter[str] = Counter()
    try:
        for row in safe_copy_vault_rows:
            family = str(row.get("family") or "")
            byte_count = row.get("bytes")
            if type(byte_count) is not int or byte_count <= 0:
                raise ValueError("invalid Copy-Vault shard size")
            expected_bytes_by_family[family] += byte_count
    except (TypeError, ValueError):
        return details, "COPY_VAULT_CATALOG_COUNTS_INVALID"
    supported_copy_vault_families = _SAFE_FAMILIES | _SAFE_AUXILIARY_FAMILIES
    unsupported = sorted(set(expected_by_family) - supported_copy_vault_families)
    if unsupported:
        return details, "CERTIFICATE_COPY_VAULT_FAMILY_UNSUPPORTED:" + ",".join(unsupported)
    expected_count = len(safe_copy_vault_rows)
    expected_bytes = sum(expected_bytes_by_family.values())
    expected_counts = dict(sorted(expected_by_family.items()))
    expected_family_bytes = dict(sorted(expected_bytes_by_family.items()))
    cv_summary = safe.get("copy_vault")
    cv_summary = cv_summary if isinstance(cv_summary, Mapping) else {}
    summary_counts = safe.get("par_famille")
    cv_counts = cv_summary.get("par_famille")
    if not isinstance(summary_counts, Mapping) or not isinstance(cv_counts, Mapping):
        return details, "CERTIFICATE_COPY_VAULT_FAMILY_COUNTS_MISSING"
    certified_global_cv = {
        family: counts.get("shards")
        for family, counts in global_families.items()
        if isinstance(family, str) and family.startswith("copy_vault_")
        and isinstance(counts, Mapping)
    }
    certified_family_bytes = {
        family: counts.get("octets")
        for family, counts in global_families.items()
        if isinstance(family, str) and family.startswith("copy_vault_")
        and isinstance(counts, Mapping)
    }
    if (
        safe.get("shards_safe") != expected_count
        or cv_summary.get("shards_safe") != expected_count
        or cv_summary.get("octets_logiques") != expected_bytes
        or dict(summary_counts) != expected_counts
        or dict(cv_counts) != expected_counts
        or certified_global_cv != expected_counts
        or certified_family_bytes != expected_family_bytes
    ):
        return details, "CERTIFICATE_COPY_VAULT_COUNTS_MISMATCH"
    return {**details, "certificate_index_status": "CURRENT_CATALOG_AND_COPY_VAULT_COUNTS"}, None


def _verify_materialized_tapes(
    workspace: Path,
    manifest: Mapping[str, Any],
) -> str | None:
    tape_manifest = manifest.get("materialized_tapes")
    if not isinstance(tape_manifest, Mapping):
        return "MATERIALIZED_TAPE_MANIFEST_MISSING"
    data_dir = workspace / "runtime" / "data"
    if any(part.is_symlink() for part in (workspace, workspace / "runtime", data_dir)):
        return "MATERIALIZED_TAPE_PATH_SYMLINKED"
    for name in _MATERIALIZED_TAPE_NAMES:
        evidence = tape_manifest.get(name)
        if not isinstance(evidence, Mapping):
            return f"MATERIALIZED_TAPE_IDENTITY_MISSING:{name}"
        expected_bytes = evidence.get("bytes")
        expected_sha = str(evidence.get("sha256") or "").lower()
        path = data_dir / name
        if (
            type(expected_bytes) is not int or expected_bytes < 0
            or len(expected_sha) != 64
            or any(char not in "0123456789abcdef" for char in expected_sha)
            or path.is_symlink() or not path.is_file()
        ):
            return f"MATERIALIZED_TAPE_IDENTITY_INVALID:{name}"
        try:
            if path.stat().st_size != expected_bytes or _sha256(path) != expected_sha:
                return f"MATERIALIZED_TAPE_SIZE_OR_SHA256_MISMATCH:{name}"
        except OSError:
            return f"MATERIALIZED_TAPE_UNREADABLE:{name}"
    return None


def _verified_assets(
    recovery_root: Path,
    *,
    progress: Callable[[str], None] | None = None,
) -> tuple[list[tuple[Path, dict[str, Any]]], dict[str, Any]]:
    """Verify the local Copy-Vault SAFE slice against today's canonical index.

    This is deliberately a local integrity audit, not a replacement AlinaSync
    restore receipt. PARTIAL rows and other families never enter the workspace.
    Existing payloads are reused; no remote inventory or download is attempted.
    """
    root = Path(recovery_root).resolve().parents[2]
    catalog_path = root / "catalog" / "DATA_INDEX.json"
    if catalog_path.is_symlink() or not catalog_path.is_file():
        return [], {"status": "UNMEASURABLE", "reason": "ACTIVE_DATA_INDEX_MISSING"}
    try:
        if progress is not None:
            progress("Lecture du DATA_INDEX actif · vérification SHA-256 du catalogue")
        catalog_sha = _sha256(
            catalog_path,
            progress=(
                lambda done, total: progress(
                    f"SHA-256 DATA_INDEX · {done / 1024**2:,.0f}/{total / 1024**2:,.0f} MiB"
                )
            ) if progress is not None else None,
        )
        from hl_observer.dataset.partitioned_data_index import select_index_rows

        if progress is not None:
            progress("Lecture bornée du DATA_INDEX actif, une partition à la fois")
        index, all_rows = select_index_rows(
            catalog_path,
            lambda row: str(row.get("family") or "").startswith("copy_vault_"),
            progress_callback=(
                lambda done, total: progress(
                    f"DATA_INDEX vérifié · partition {done:,}/{total:,}"
                )
            ) if progress is not None else None,
        )
        if progress is not None:
            progress("Relecture SHA-256 du DATA_INDEX · contrôle de cohérence pendant l'audit")
        if _sha256(
            catalog_path,
            progress=(
                lambda done, total: progress(
                    f"Relecture DATA_INDEX · {done / 1024**2:,.0f}/{total / 1024**2:,.0f} MiB"
                )
            ) if progress is not None else None,
        ) != catalog_sha:
            raise ValueError("DATA_INDEX_CHANGED_DURING_AUDIT")
        if index.get("repository") != _CANONICAL_REPOSITORY:
            raise ValueError("NON_CANONICAL_DATA_INDEX")
    except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        return [], {
            "status": "UNMEASURABLE", "reason": f"ACTIVE_DATA_INDEX_INVALID:{type(exc).__name__}",
        }
    supported_families = _SAFE_FAMILIES | _SAFE_AUXILIARY_FAMILIES
    selected_rows = [row for row in all_rows if row.get("family") in supported_families]
    copy_vault_release_tags = sorted({
        str(row.get("release_tag"))
        for row in all_rows
        if str(row.get("family") or "").startswith("copy_vault_")
        and row.get("quality_status") == "SAFE"
        and isinstance(row.get("release_tag"), str)
    })
    replay_safe_rows = [
        row for row in selected_rows
        if row.get("quality_status") == "SAFE" and row.get("family") in _SAFE_FAMILIES
    ]
    auxiliary_safe_rows = [
        row for row in selected_rows
        if row.get("quality_status") == "SAFE"
        and row.get("family") in _SAFE_AUXILIARY_FAMILIES
    ]
    safe_rows = [*replay_safe_rows, *auxiliary_safe_rows]
    safe_copy_vault_rows = [
        row for row in all_rows
        if str(row.get("family") or "").startswith("copy_vault_")
        and row.get("quality_status") == "SAFE"
    ]
    certificate_binding, certificate_error = _certificate_index_binding(
        root,
        catalog_sha256=catalog_sha,
        safe_copy_vault_rows=safe_copy_vault_rows,
    )
    if certificate_error is not None:
        return [], {
            "schema": "hypersmart.copy_vault_local_safe_audit.v1",
            "status": "UNMEASURABLE",
            "reason": certificate_error,
            "source_index_sha256": catalog_sha,
            **certificate_binding,
            "no_downloads": True,
            "paper_read_only": True,
            "real_execution": False,
        }
    family_expected = Counter(str(row.get("family")) for row in replay_safe_rows)
    auxiliary_expected = Counter(str(row.get("family")) for row in auxiliary_safe_rows)
    expected_material = [
        f"{row.get('dataset_id')}\0{row.get('family')}\0{row.get('bytes')}\0{row.get('sha256')}"
        for row in sorted(replay_safe_rows, key=lambda item: str(item.get("dataset_id") or ""))
    ]
    expected_digest = hashlib.sha256(
        (catalog_sha + "\n" + "\n".join(expected_material)).encode("utf-8")
    ).hexdigest()
    cache_path = root / "runtime" / "research_lab" / "copy_vault_safe_hash_cache.json"
    cache_load_error: str | None = None
    try:
        if cache_path.is_symlink():
            raise OSError("SAFE hash cache is symlinked")
        prior = json.loads(cache_path.read_text(encoding="utf-8"))
        if not (
            prior.get("schema") == _SAFE_AUDIT_CACHE_SCHEMA
            and isinstance(prior.get("verified"), dict)
        ):
            cache_load_error = "INVALID_SAFE_HASH_CACHE_SCHEMA"
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        cache_load_error = type(exc).__name__

    selected: list[tuple[Path, dict[str, Any]]] = []
    verified_auxiliary: list[dict[str, Any]] = []
    pending_hashes: list[dict[str, Any]] = []
    missing: list[str] = []
    rejected: list[dict[str, str]] = []
    cache_rows: dict[str, Any] = {}
    stat_reused = 0
    hashes_recomputed = 0
    catalog_validation_permission_fallbacks = 0
    heartbeat_evidence_missing: list[str] = []
    expected_ids: set[str] = set()
    recovery = Path(recovery_root).resolve()
    ordered_safe_rows = sorted(safe_rows, key=lambda item: str(item.get("dataset_id") or ""))
    auxiliary_inventory = _copy_vault_auxiliary_inventory(all_rows, recovery)
    for row_number, row in enumerate(ordered_safe_rows, 1):
        dataset_id = str(row.get("dataset_id") or "")
        if progress is not None and (
            row_number == 1
            or row_number % 256 == 0
            or row_number == len(ordered_safe_rows)
        ):
            progress(
                f"Préparation SAFE · manifestes {row_number:,}/"
                f"{len(ordered_safe_rows):,}"
            )
        if not dataset_id or dataset_id in expected_ids:
            rejected.append({"dataset_id": dataset_id, "reason": "DUPLICATE_OR_MISSING_DATASET_ID"})
            continue
        expected_ids.add(dataset_id)
        family = str(row.get("family") or "")
        sha = str(row.get("sha256") or "").lower()
        size = row.get("bytes")
        tag = str(row.get("release_tag") or "")
        asset_name = str(row.get("release_asset") or "")
        try:
            if (
                family not in (_SAFE_FAMILIES | _SAFE_AUXILIARY_FAMILIES)
                or type(row.get("replay_compatible")) is not bool
                or (
                    family in _SAFE_FAMILIES
                    and row.get("replay_compatible") is not True
                )
                or (
                    row.get("validation_allowed") is not None
                    and row.get("validation_allowed") is not True
                )
                or len(sha) != 64
                or any(char not in "0123456789abcdef" for char in sha)
                or type(size) is not int or size <= 0
            ):
                if (
                    row.get("validation_allowed") is not None
                    and row.get("validation_allowed") is not True
                ):
                    raise ValueError("CATALOG_VALIDATION_NOT_ALLOWED")
                raise ValueError("catalog row is not replay-admissible SAFE")
            if (
                not tag or PurePosixPath(tag).name != tag or tag in {".", ".."}
                or "\\" in tag or ":" in tag
                or not asset_name.endswith(".jsonl.gz")  # zstd-ok: actif SAFE du catalogue cloud, jamais converti
                or PurePosixPath(asset_name).name != asset_name
                or "\\" in asset_name or ":" in asset_name
            ):
                raise ValueError("unsafe release asset identity")
            manifest_parts = _safe_relative_parts(
                row.get("manifest_path"),
                expected_prefixes=(
                    ("datasets", "safe"),
                    ("datasets", "sharded", "safe"),
                ),
            )
            manifest_path = root.joinpath(*manifest_parts)
            manifest_io_path = _core._windows_io_path(manifest_path)
            manifest_chain = [_core._windows_io_path(root / part) for part in manifest_parts]
            if (
                any(part.is_symlink() for part in manifest_chain)
                or not manifest_io_path.is_file()
                or not manifest_path.resolve().is_relative_to(root.resolve())
            ):
                raise ValueError("SAFE manifest missing or symlinked")
            manifest = json.loads(manifest_io_path.read_text(encoding="utf-8"))
            heartbeat_reason = copy_vault_heartbeat_reason(manifest)
            heartbeat_unproven = False
            if heartbeat_reason is not None:
                if heartbeat_reason != "HEARTBEAT_EVIDENCE_MISSING":
                    raise ValueError(f"SAFE_MANIFEST_{heartbeat_reason}")
                if not _historical_exploratory_heartbeat_fallback_is_safe(
                    manifest, family=family
                ):
                    raise ValueError(
                        "HISTORICAL_EXPLORATORY_HEARTBEAT_FALLBACK_INTEGRITY_UNPROVEN"
                    )
                heartbeat_unproven = True
            if manifest.get("validation_allowed") is not True:
                raise ValueError("SAFE_MANIFEST_VALIDATION_NOT_ALLOWED")
            if (
                manifest.get("schema") != "alina.shard_manifest.v2"
                or manifest.get("quality_status") != "SAFE"
                or manifest.get("replay_compatible") != row.get("replay_compatible")
                or manifest.get("asset_verified") is not True
                or manifest.get("proof_of_pnl_allowed") is not False
                or manifest.get("dataset_id") != dataset_id
                or manifest.get("family") != family
                or manifest.get("release_tag") != tag
                or manifest.get("release_asset") != asset_name
                or manifest.get("bytes") != size
                or str(manifest.get("sha256") or "").lower() != sha
            ):
                raise ValueError("SAFE manifest does not match active catalog row")
            if row.get("validation_allowed") is None:
                # DATA_INDEX currently omits this field on verified SAFE rows;
                # the matching, SHA-bound manifest remains the explicit authority.
                catalog_validation_permission_fallbacks += 1
            usable_root = recovery / "usable" / "shards"
            path = usable_root / tag / asset_name
            if any(part.is_symlink() for part in (
                recovery / "usable", usable_root, usable_root / tag,
                _core._windows_io_path(path),
            )):
                raise ValueError("LOCAL_SAFE_SHARD_PATH_SYMLINKED")
            io_path = _core._windows_io_path(path)
            if not io_path.is_file():
                missing.append(dataset_id)
                continue
            if (
                not usable_root.resolve().is_relative_to(recovery.resolve())
                or not path.resolve().is_relative_to(usable_root.resolve())
            ):
                raise ValueError("LOCAL_SAFE_SHARD_PATH_ESCAPES_RECOVERY_ROOT")
            stat = io_path.stat()
            identity = [stat.st_size, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns]
            # Never use metadata-only cache reuse for SAFE admission.  The
            # authoritative check is the complete content digest, so even a
            # one-byte mutation that preserves size and timestamps is caught.
            # Hashing is deferred to a bounded CPU-only pool below so all
            # exact checks remain intact while independent file reads overlap.
            pending_hashes.append({
                "io_path": io_path,
                "dataset_id": dataset_id,
                "row_number": row_number,
                "expected_sha": sha,
                "expected_size": size,
                "identity": identity,
                "manifest": manifest,
                "row": row,
                "heartbeat_unproven": heartbeat_unproven,
            })
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            rejected.append({"dataset_id": dataset_id, "reason": str(exc)[:180]})

    hash_workers = _safe_hash_workers()
    if progress is not None:
        progress(
            f"SHA-256 SAFE exact en parallèle · {len(pending_hashes):,} shards · "
            f"{hash_workers} worker(s) CPU"
        )
    with ThreadPoolExecutor(
        max_workers=hash_workers,
        thread_name_prefix="copy-vault-sha256",
    ) as pool:
        hashed_values = pool.map(
            lambda item: _safe_hash_result(item["io_path"]), pending_hashes,
        )
        for item, (actual_sha, hash_error) in zip(
            pending_hashes, hashed_values, strict=True,
        ):
            dataset_id = str(item["dataset_id"])
            expected_size = item["expected_size"]
            io_path = item["io_path"]
            if actual_sha is None:
                rejected.append({
                    "dataset_id": dataset_id,
                    "reason": hash_error or "SAFE_HASH_FAILED",
                })
                continue
            try:
                if io_path.stat().st_size != expected_size or actual_sha != item["expected_sha"]:
                    hashes_recomputed += int(io_path.stat().st_size == expected_size)
                    rejected.append({
                        "dataset_id": dataset_id,
                        "reason": "LOCAL_SIZE_OR_SHA256_MISMATCH",
                    })
                    continue
            except OSError as exc:
                rejected.append({"dataset_id": dataset_id, "reason": str(exc)[:180]})
                continue
            hashes_recomputed += 1
            cache_rows[dataset_id] = {
                "sha256": item["expected_sha"], "identity": item["identity"],
            }
            selected_asset = {**dict(item["row"]), "manifest": item["manifest"]}
            if item["row"].get("family") in _SAFE_AUXILIARY_FAMILIES:
                verified_auxiliary.append(selected_asset)
            else:
                if item["heartbeat_unproven"]:
                    heartbeat_evidence_missing.append(dataset_id)
                    selected_asset["_heartbeat_evidence_missing"] = True
                selected.append((io_path, selected_asset))
            if progress is not None and (
                item["row_number"] == len(ordered_safe_rows)
                or (len(selected) + len(verified_auxiliary)) % 256 == 0
            ):
                progress(
                    f"Audit SAFE exact · {len(selected) + len(verified_auxiliary):,}/"
                    f"{len(ordered_safe_rows):,} shards vérifiés par SHA-256"
                )

    try:
        catalog_sha_after = _sha256(catalog_path)
        certificate_sha_after = _sha256(
            root / "runtime" / "coffre_certifie" / "COFFRE_INDEX.json"
        )
    except OSError:
        catalog_sha_after = None
        certificate_sha_after = None
    if catalog_sha_after != catalog_sha or certificate_sha_after != certificate_binding.get(
        "certificate_index_sha256"
    ):
        changed_reason = (
            "DATA_INDEX_CHANGED_DURING_AUDIT"
            if catalog_sha_after != catalog_sha
            else "CERTIFICATE_INDEX_CHANGED_DURING_AUDIT"
        )
        return [], {
            "schema": "hypersmart.copy_vault_local_safe_audit.v1",
            "status": "UNMEASURABLE",
            "reason": changed_reason,
            "source_index_sha256": catalog_sha,
            "source_index_sha256_after": catalog_sha_after,
            "certificate_index_sha256_after": certificate_sha_after,
            **certificate_binding,
            "no_downloads": True,
            "paper_read_only": True,
            "real_execution": False,
        }

    selection_digest = hashlib.sha256(
        (catalog_sha + "\n" + "\n".join(
            f"{asset['dataset_id']}\0{asset['sha256']}"
            for _path, asset in sorted(selected, key=lambda pair: str(pair[1].get("dataset_id") or ""))
        )).encode("utf-8")
    ).hexdigest()
    verified_auxiliary_by_family = Counter(
        str(asset.get("family") or "") for asset in verified_auxiliary
    )
    for family, count in verified_auxiliary_by_family.items():
        inventory = auxiliary_inventory.setdefault(family, {
            "catalogue_shards": auxiliary_expected[family],
            "local_files_present_unverified": 0,
            "local_files_missing": 0,
            "local_files_unsafe": 0,
        })
        inventory["local_files_present_unverified"] = max(
            0, inventory["local_files_present_unverified"] - count
        )
        inventory["local_files_sha256_verified"] = count
    for family, expected_count in auxiliary_expected.items():
        inventory = auxiliary_inventory.setdefault(family, {
            "catalogue_shards": expected_count,
            "local_files_present_unverified": 0,
            "local_files_missing": 0,
            "local_files_unsafe": 0,
        })
        inventory.setdefault("local_files_sha256_verified", 0)
    verified_catalog_safe_shards = len(selected) + len(verified_auxiliary)
    audit_status = "SAFE_COMPLETE" if (
        len(selected) == len(replay_safe_rows)
        and len(verified_auxiliary) == len(auxiliary_safe_rows)
        and not missing and not rejected
    ) else "SAFE_PARTIAL"
    if progress is not None:
        progress(
            f"Audit SAFE exact · {verified_catalog_safe_shards:,}/"
            f"{len(ordered_safe_rows):,} shards vérifiés par SHA-256"
        )
    audit = {
        "schema": "hypersmart.copy_vault_local_safe_audit.v1",
        **certificate_binding,
        **_copy_vault_catalog_audit(all_rows),
        "safe_copy_vault_shards_not_used_for_pnl_inventory_by_family": auxiliary_inventory,
        "status": audit_status,
        "reason": None if audit_status == "SAFE_COMPLETE" else "LOCAL_SAFE_SHARDS_MISSING_OR_REJECTED",
        "source_index_sha256": catalog_sha,
        "expected_selection_sha256": expected_digest,
        "selection_digest": selection_digest,
        "expected_safe_shards": len(replay_safe_rows),
        "expected_catalog_safe_shards": len(safe_rows),
        "verified_catalog_safe_shards": verified_catalog_safe_shards,
        "expected_auxiliary_shards": len(auxiliary_safe_rows),
        "verified_auxiliary_shards": len(verified_auxiliary),
        "verified_auxiliary_by_family": dict(sorted(verified_auxiliary_by_family.items())),
        "copy_vault_release_tags": copy_vault_release_tags,
        "verified_safe_shards": len(selected),
        "verified_replay_safe_shards": len(selected),
        "expected_by_family": dict(sorted(family_expected.items())),
        "expected_auxiliary_by_family": dict(sorted(auxiliary_expected.items())),
        "quality_counts_by_family": dict(sorted(
            (f"{family}:{quality}", count)
            for (family, quality), count in Counter(
                (str(row.get("family") or ""), str(row.get("quality_status") or "MISSING"))
                for row in selected_rows
            ).items()
        )),
        "partial_rows_excluded": sum(
            1 for row in selected_rows if row.get("quality_status") != "SAFE"
        ),
        "missing_count": len(missing),
        "missing_sample": missing[:50],
        "rejected_count": len(rejected),
        "rejected_sample": rejected[:50],
        "cached_hashes_reused_after_stat_match": stat_reused,
        "hashes_recomputed": hashes_recomputed,
        "hash_workers": hash_workers,
        "hashing_mode": "BOUNDED_PARALLEL_EXACT_SHA256",
        "hash_cache_load_error": cache_load_error,
        "catalog_validation_allowed_manifest_fallbacks": catalog_validation_permission_fallbacks,
        "heartbeat_evidence_missing_dataset_ids": sorted(heartbeat_evidence_missing),
        "no_downloads": True,
        "paper_read_only": True,
        "real_execution": False,
        "_watch_files": [
            str(_core._windows_io_path(
                recovery / "usable" / "shards"
                / str(row.get("release_tag")) / str(row.get("release_asset"))
            ))
            for row in safe_rows
        ],
    }
    _atomic_json(cache_path, {
        "schema": _SAFE_AUDIT_CACHE_SCHEMA,
        "catalog_sha256": catalog_sha,
        "expected_selection_sha256": expected_digest,
        "verified": cache_rows,
    })
    return selected, audit
