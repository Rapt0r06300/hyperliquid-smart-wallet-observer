#!/usr/bin/env python3
"""Fail-closed one-step local main update + certified replay-ready corpus.

This CLI only runs when explicitly invoked in a local checkout. It cannot wake
or depend on a user's PC from cloud GitHub Actions. No trading or uploads.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path

REPOSITORY = "Rapt0r06300/hyperliquid-smart-wallet-observer"
TRUSTED_ORIGINS = {
    f"https://github.com/{REPOSITORY}",
    f"https://github.com/{REPOSITORY}.git",
    f"git@github.com:{REPOSITORY}",
    f"git@github.com:{REPOSITORY}.git",
    f"ssh://git@github.com/{REPOSITORY}",
    f"ssh://git@github.com/{REPOSITORY}.git",
}


# Source unique de vérité du classement données/code : le moteur POUSSER
# (alina_git_code_sync). AlinaSync réutilise EXACTEMENT les mêmes règles pour
# ne jamais diverger : les données suivies (catalog/, runtime/, data/…) ne
# bloquent pas une synchro ; seul du CODE non commité la bloque.
try:  # exécution directe : tools/ est sur sys.path[0]
    from alina_git_code_sync import (  # type: ignore
        PROTECTED_DIRS as _PROTECTED_DIRS,
    )
    from alina_git_code_sync import (
        UNSCANNABLE_PROTECTED_ROOTS as _UNSCANNABLE_PROTECTED_ROOTS,
    )
    from alina_git_code_sync import (
        _protected as _is_protected_path,
    )
except ImportError:  # importé comme paquet (tests : tools.sync_complete_clone)
    from tools.alina_git_code_sync import (  # type: ignore
        PROTECTED_DIRS as _PROTECTED_DIRS,
    )
    from tools.alina_git_code_sync import (
        UNSCANNABLE_PROTECTED_ROOTS as _UNSCANNABLE_PROTECTED_ROOTS,
    )
    from tools.alina_git_code_sync import (
        _protected as _is_protected_path,
    )


class SyncError(RuntimeError):
    """An update cannot be completed without risking locally owned files."""


#: Sous-commandes qui ne MODIFIENT rien : inutile qu'elles prennent le verrou d'index.
_GIT_LECTURE_SEULE = frozenset({
    "rev-parse", "rev-list", "ls-files", "config", "remote", "cat-file", "show", "log",
})
#: Delais au-dela desquels on declare l'echec plutot que d'attendre indefiniment.
#: Genereux : sur ce depot (1,9 M fichiers suivis, index de 332 Mo), une fusion legitime
#: peut durer des dizaines de minutes. Reglables par ALINA_SYNC_TIMEOUT_S / _FETCH_S.
_DELAI_DEFAUT_S = float(os.environ.get("ALINA_SYNC_TIMEOUT_S", "1800"))
_DELAI_RESEAU_S = float(os.environ.get("ALINA_SYNC_FETCH_TIMEOUT_S", "3600"))


def _git(root: Path, *args: str) -> str:
    try:
        # An existing multi-GB checkout can spend a long time fetching. Keep
        # Git's real stderr progress visible instead of silently buffering it.
        fetching = bool(args) and args[0] == "fetch"
        command = ["git", "-C", str(root), *args]
        # `--no-optional-locks` : une commande de LECTURE ne doit pas prendre le verrou
        # d'index. Mesure du 13/11 : plusieurs outils travaillent en parallele sur ce depot
        # (automatisation interne, autres agents) et se bloquaient mutuellement sur
        # `.git/index.lock`, parfois perime pendant un quart d'heure.
        if args and args[0] in _GIT_LECTURE_SEULE:
            command.insert(1, "--no-optional-locks")
        if fetching and "--progress" not in args:
            command.insert(command.index("fetch") + 1, "--progress")
            print("ALINA_SYNC_PHASE=FETCH_MAIN", file=sys.stderr, flush=True)
        done = subprocess.run(
            command, check=False, text=True,
            stdout=subprocess.PIPE,
            stderr=None if fetching else subprocess.PIPE,
            # ENTREE FERMEE. Sans cela, git herite du stdin du parent ; si ce parent meurt
            # (le systeme a tue le notre deux fois pour pression memoire), git reste bloque
            # a lire une entree qui ne viendra JAMAIS. Mesure : deux `git merge` figes a
            # 0 % CPU et 0 I/O apres 848 s de travail utile, 1,7 Go retenus, a tuer a la main.
            stdin=subprocess.DEVNULL,
            # Un outil qui attend sans fin n'est pas robuste : il prefere mourir en le disant.
            timeout=_DELAI_RESEAU_S if fetching else _DELAI_DEFAUT_S,
        )
        if fetching and done.returncode == 0:
            print("ALINA_SYNC_PHASE=FETCH_MAIN_COMPLETE", file=sys.stderr, flush=True)
    except subprocess.TimeoutExpired as exc:
        limite = exc.timeout or 0
        raise SyncError(
            f"git {args[0]} depasse {limite:.0f} s et a ete interrompu : le depot suit "
            "1 937 328 fichiers pour un index de 332 Mo, et toute commande qui touche "
            "l'index le relit entierement. Pistes : activer le sparse-checkout "
            "(git sparse-checkout init --cone --sparse-index), verifier qu'aucun fichier "
            "ECRIT EN CONTINU n'est suivi, ou relever ALINA_SYNC_TIMEOUT_S."
        ) from exc
    except OSError as exc:
        raise SyncError("Git is required to synchronize Alina") from exc
    if done.returncode:
        detail = (done.stderr or done.stdout).strip()[:600]
        raise SyncError(f"git {args[0]} failed (exit {done.returncode}): {detail}")
    return done.stdout.strip()


def _sha256_file(path: Path) -> str | None:
    """Stream a receipt digest without loading the complete report into RAM."""
    if path.is_symlink() or not path.is_file():
        return None
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def _code_pathspecs(root: Path) -> list[str]:
    """Pathspecs top-level de CODE uniquement (mêmes règles que POUSSER).

    Les arbres de données (catalog/, runtime/, data/, datasets/, archive/…) sont
    exclus : ils sont réécrits en permanence par la collecte et ne constituent
    pas une modification de code. Restreindre le diff à ces pathspecs évite aussi
    de stat l'arbre géant datasets/ (le diff reste rapide, cf. moteur POUSSER).
    """
    specs: list[str] = []
    try:
        children = sorted(root.iterdir(), key=lambda c: c.name)
    except OSError as exc:
        raise SyncError("cannot inspect repository root for code changes") from exc
    for child in children:
        if child.name in _UNSCANNABLE_PROTECTED_ROOTS:
            continue
        if child.name in _PROTECTED_DIRS:
            continue
        specs.append(
            f"{child.name}/**"
            if child.is_dir() and not child.is_symlink()
            else child.name
        )
    return specs


def _modified_code_paths(root: Path) -> list[str]:
    """Chemins de CODE non commités (vides si seules des données ont changé).

    Combine arbre-vs-index et index-vs-HEAD, restreint aux pathspecs de code,
    puis filtre par le classifieur ``_protected`` (anti-faux positifs : un .jsonl
    ou binaire de données déposé sous un dossier de code reste ignoré).
    """
    specs = _code_pathspecs(root)
    if not specs:
        return []
    checks = (
        ("diff", "--name-only", "--no-ext-diff", "--ignore-submodules", "--", *specs),
        ("diff", "--cached", "--name-only", "--no-ext-diff", "--ignore-submodules", "--", *specs),
    )
    offenders: set[str] = set()
    for args in checks:
        try:
            done = subprocess.run(
                ["git", "-C", str(root), *args],
                check=False,
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise SyncError("Git is required to verify local tracked files") from exc
        if done.returncode != 0:
            detail = (done.stderr or "").strip()[:600]
            raise SyncError(
                f"git tracked-file safety check failed (exit {done.returncode}): {detail}"
            )
        for line in done.stdout.splitlines():
            path = line.strip()
            if path and not _is_protected_path(path):
                offenders.add(path)
    return sorted(offenders)


def _tracked_files_changed(root: Path) -> bool:
    """Vrai si du CODE suivi a changé (le churn de données suivies est ignoré)."""
    return bool(_modified_code_paths(root))


def _adopter_github_main(root: Path) -> None:
    """Avance rapide vers GitHub main SANS balayer l'index, par le moteur de POUSSER-GITHUB.

    23/11/2026 -- L'ECRAN NOIR DU DEBUT D'ALINASYNC. `git merge --ff-only` relit et reecrit l'index
    entier (1,9 M d'entrees) sans rien afficher : 15 a 30 min annoncees, 7 249 s mesurees le 21/11
    pour 4 fichiers. Le moteur de synchronisation du code possede deja le chemin borne par le diff
    d'ARBRES (`_adopter_tete_sans_balayage`, 6,8 s mesurees) avec toutes ses gardes (donnees
    protegees, fichiers non suivis, verification du SHA distant). On le reutilise en mode
    `--adopter-seulement` : il n'adopte que si l'avance rapide est propre, et REFUSE sinon -- il ne
    committe ni ne pousse jamais. Sa progression s'affiche en direct (sortie heritee).
    """
    moteur = Path(__file__).resolve().parent / "alina_git_code_sync.py"
    print("ALINA_SYNC_PHASE=ADOPTION_SANS_BALAYAGE (moteur de POUSSER-GITHUB, avance rapide seule)",
          file=sys.stderr, flush=True)
    try:
        done = subprocess.run(
            [sys.executable, str(moteur), "--root", str(root), "--adopter-seulement"],
            check=False, stdin=subprocess.DEVNULL, timeout=_DELAI_DEFAUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise SyncError(f"adoption sans balayage depasse {exc.timeout or 0:.0f} s") from exc
    except OSError as exc:
        raise SyncError(f"moteur d'adoption introuvable : {exc}") from exc
    if done.returncode != 0:
        raise SyncError(
            f"adoption de GitHub main refusee (code {done.returncode}) : code local a publier ou "
            "historique divergent -- lancer POUSSER-GITHUB.cmd, puis relancer AlinaSync"
        )


def synchronize_main(root: Path, *, update: bool = True) -> str:
    """Fast-forward ONLY canonical main; never reset/rebase/stash local changes."""
    root = root.resolve()
    actual_root = Path(_git(root, "rev-parse", "--show-toplevel")).resolve()
    if actual_root != root:
        raise SyncError("execute from the canonical Alina repository root")
    branch = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if branch != "main":
        raise SyncError(f"refusing update outside main (current: {branch})")
    origin = _git(root, "remote", "get-url", "origin")
    if origin not in TRUSTED_ORIGINS:
        raise SyncError("origin is not the single canonical Alina GitHub repository")
    if not update:
        return _git(root, "rev-parse", "HEAD")

    # This intentionally ignores untracked/ignored research files; Git itself
    # must refuse a merge that would overwrite any of those paths.
    print("ALINA_SYNC_PHASE=CONTROLE_DU_CODE_LOCAL", file=sys.stderr, flush=True)
    modified_code = _modified_code_paths(root)
    if modified_code:
        apercu = ", ".join(modified_code[:5])
        suite = "…" if len(modified_code) > 5 else ""
        raise SyncError(
            "local CODE files were modified (" + apercu + suite + "): commit or "
            "preserve them before sync; no reset, stash, forced checkout or "
            "overwritten files. Data churn (catalog/, runtime/…) is ignored."
        )
    _git(root, "fetch", "--no-tags", "origin", "main")
    remote_sha = _git(root, "rev-parse", "refs/remotes/origin/main")
    head = _git(root, "rev-parse", "HEAD")
    # RACCOURCI MESURE (13/11/2026). `merge --ff-only` etait appele MEME quand HEAD valait
    # deja origin/main — un non-evenement logique, mais tres couteux ici : ce depot suit
    # 1 937 328 fichiers (97,8 % dans datasets/) pour un index de 332 Mo, que toute commande
    # touchant l'index lit ET reecrit. Pire, le rafraichissement indexe les 164 fichiers
    # SUIVIS de runtime/ que la campagne ecrit en direct, d'ou des erreurs
    # « short read while indexing » et une concurrence disque avec les collecteurs.
    # `rev-parse` ne touche PAS l'index : le test coute quelques millisecondes.
    # Aucun invariant n'est relache : la verification d'identite ci-dessous reste la meme,
    # et une divergence reelle passe toujours par `merge --ff-only`, qui echoue plutot que
    # de rattraper l'historique par un rebase automatique.
    if head != remote_sha:
        # PREVENIR AVANT LE SILENCE (demande de l operateur, 20/11/2026). `git merge` n ecrit
        # RIEN tant qu il n a pas fini, et sur ce depot de 1,9 M de fichiers suivis il brule
        # ~848 s de CPU : l ecran reste fige 15 a 30 minutes. Sans cet avertissement, rien ne
        # distingue « ca fusionne » de « c est plante » -- et on finit par l interrompre, ce
        # qui est arrive aujourd hui (exit 143, fusion tuee a mi-chemin).
        print(
            f"ALINA_SYNC_PHASE=MERGE_START depuis={head[:12]} vers={remote_sha[:12]}",
            file=sys.stderr, flush=True,
        )
        _adopter_github_main(root)
        head = _git(root, "rev-parse", "HEAD")
        print("ALINA_SYNC_PHASE=MERGE_COMPLETE", file=sys.stderr, flush=True)
    if head != remote_sha:
        raise SyncError("main is not identical to the fetched origin/main")
    return head


def _sync_base(status: str, **values: object) -> dict[str, object]:
    return {
        "status": status,
        "paper_read_only": True,
        "real_execution": False,
        "promotion": "DISABLED_UNTIL_REVIEW",
        **values,
    }


def _sync_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _sync_finite(value: object) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def sync_clone_safety_receipt(state: dict[str, object]) -> dict[str, object]:
    valid = (
        isinstance(state, dict)
        and state.get("branch") == "main"
        and state.get("tracked_clean") is True
        and state.get("origin_trusted") is True
        and state.get("force_push") is False
        and state.get("reset") is False
        and state.get("clean") is False
    )
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_SAFE" if valid else "SYNC_CLONE_UNSAFE", fail_closed=not valid)


def sync_clone_required_field_receipt(row: dict[str, object], *, field: str) -> dict[str, object]:
    valid = isinstance(row, dict) and isinstance(field, str) and bool(field) and row.get(field) not in (None, "")
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_FIELD_PRESENT" if valid else "SYNC_CLONE_FIELD_MISSING", field=field, fail_closed=not valid)


def sync_clone_null_field_receipt(row: dict[str, object], *, field: str) -> dict[str, object]:
    valid = isinstance(row, dict) and isinstance(field, str) and bool(field) and row.get(field) is not None
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_FIELD_NON_NULL" if valid else "SYNC_CLONE_FIELD_NULL", field=field, fail_closed=not valid)


def sync_clone_field_type_receipt(row: dict[str, object], *, field: str, expected_type: type) -> dict[str, object]:
    valid = isinstance(row, dict) and isinstance(expected_type, type) and isinstance(row.get(field), expected_type)
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_FIELD_TYPE_VALID" if valid else "SYNC_CLONE_FIELD_TYPE_INVALID", field=field, fail_closed=not valid)


def sync_clone_finite_receipt(value: object) -> dict[str, object]:
    valid = _sync_finite(value)
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_VALUE_FINITE" if valid else "SYNC_CLONE_VALUE_NON_FINITE", value=float(value) if valid else None, fail_closed=not valid)


def sync_clone_cutoff_receipt(*, event_ts_ms: object, cutoff_ts_ms: object) -> dict[str, object]:
    valid = _sync_integer(event_ts_ms) and _sync_integer(cutoff_ts_ms) and event_ts_ms <= cutoff_ts_ms
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_EVENT_WITHIN_CUTOFF" if valid else "SYNC_CLONE_EVENT_AFTER_CUTOFF", fail_closed=not valid)


def sync_clone_age_receipt(*, event_ts_ms: object, oldest_allowed_ts_ms: object) -> dict[str, object]:
    valid = _sync_integer(event_ts_ms) and _sync_integer(oldest_allowed_ts_ms) and event_ts_ms >= oldest_allowed_ts_ms
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_EVENT_AGE_VALID" if valid else "SYNC_CLONE_EVENT_TOO_OLD", fail_closed=not valid)


def sync_clone_duplicate_receipt(*, event_ids: list[object]) -> dict[str, object]:
    valid = bool(event_ids) and all(str(value).strip() for value in event_ids) and len(event_ids) == len(set(event_ids))
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_EVENTS_UNIQUE" if valid else "SYNC_CLONE_EVENT_DUPLICATE_OR_EMPTY", fail_closed=not valid)


def sync_clone_retry_receipt(*, attempts: object, max_attempts: object, checkpoint_saved: bool) -> dict[str, object]:
    valid = _sync_integer(attempts) and _sync_integer(max_attempts) and 1 <= attempts <= max_attempts and checkpoint_saved is True
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_RETRY_BOUNDED" if valid else "SYNC_CLONE_RETRY_UNSAFE", fail_closed=not valid)


def sync_clone_replay_receipt(*, outputs: list[object]) -> dict[str, object]:
    valid = bool(outputs) and len({repr(value) for value in outputs}) == 1
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_REPLAY_DETERMINISTIC" if valid else "SYNC_CLONE_REPLAY_DIVERGED", fail_closed=not valid)


def sync_clone_http_error_receipt(*, status_code: object, retry_after_seconds: object = None) -> dict[str, object]:
    valid_status = _sync_integer(status_code) and status_code in {404, 408, 429, 500, 502, 503, 504}
    retryable = status_code in {408, 429, 500, 502, 503, 504} and _sync_finite(retry_after_seconds) and float(retry_after_seconds) > 0
    valid = status_code == 404 or retryable
    return _sync_base("PROVEN" if valid and valid_status else "REJECTED", verdict="SYNC_CLONE_REMOTE_ERROR_QUARANTINED" if valid and valid_status else "SYNC_CLONE_REMOTE_ERROR_UNSAFE", status_code=status_code, retryable=retryable, fail_closed=not (valid and valid_status))


def sync_clone_range_receipt(*, requested_start: object, observed_start: object, range_honored: bool) -> dict[str, object]:
    valid = _sync_integer(requested_start) and _sync_integer(observed_start) and requested_start == observed_start and range_honored is True
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_RANGE_HONORED" if valid else "SYNC_CLONE_RANGE_IGNORED", fail_closed=not valid)


def sync_clone_content_range_receipt(*, expected_start: object, observed_start: object, expected_end: object, observed_end: object) -> dict[str, object]:
    valid = all(_sync_integer(value) for value in (expected_start, observed_start, expected_end, observed_end)) and expected_start == observed_start and expected_end == observed_end and observed_end >= observed_start
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_CONTENT_RANGE_MATCH" if valid else "SYNC_CLONE_CONTENT_RANGE_MISMATCH", fail_closed=not valid)


def sync_clone_etag_receipt(*, previous_etag: object, current_etag: object) -> dict[str, object]:
    previous = str(previous_etag or "").strip()
    current = str(current_etag or "").strip()
    changed = bool(previous and current and previous != current)
    return _sync_base("PROVEN" if changed else "REJECTED", verdict="SYNC_CLONE_ETAG_CHANGE_INVALIDATES_CACHE" if changed else "SYNC_CLONE_ETAG_CHANGE_UNPROVEN", cache_invalidated=changed, fail_closed=not changed)


def sync_clone_disk_space_receipt(*, required_bytes: object, available_bytes: object) -> dict[str, object]:
    valid = _sync_integer(required_bytes) and _sync_integer(available_bytes) and required_bytes >= 0 and available_bytes >= 0 and available_bytes >= required_bytes
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_DISK_SPACE_SUFFICIENT" if valid else "SYNC_CLONE_DISK_SPACE_INSUFFICIENT", fail_closed=not valid)


def sync_clone_zip_slip_receipt(member: object) -> dict[str, object]:
    text = str(member or "").replace("\\", "/")
    unsafe = text.startswith("/") or ":" in text.split("/")[0] or ".." in text.split("/")
    return _sync_base("PROVEN" if unsafe else "REJECTED", verdict="SYNC_CLONE_ZIP_SLIP_REFUSED" if unsafe else "SYNC_CLONE_ZIP_SLIP_NOT_REFUSED", fail_closed=not unsafe)


def sync_clone_expansion_receipt(*, observed_bytes: object, max_bytes: object, complete: bool) -> dict[str, object]:
    valid = _sync_integer(observed_bytes) and _sync_integer(max_bytes) and observed_bytes >= 0 and max_bytes >= 0 and observed_bytes <= max_bytes and complete is True
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_EXPANSION_BOUNDED" if valid else "SYNC_CLONE_EXPANSION_UNSAFE", fail_closed=not valid)


def sync_clone_lease_receipt(*, active_leases: object, lease_token_present: bool) -> dict[str, object]:
    valid = _sync_integer(active_leases) and active_leases == 1 and lease_token_present is True
    return _sync_base("PROVEN" if valid else "REJECTED", verdict="SYNC_CLONE_SINGLE_LEASE" if valid else "SYNC_CLONE_SPLIT_BRAIN_RISK", fail_closed=not valid)


def sync_clone_done_receipt(*, checks: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """Close clone review only when every local safety gate is proven."""

    valid = bool(checks) and all(
        isinstance(check, Mapping)
        and check.get("status") == "PROVEN"
        and check.get("paper_read_only") is True
        and check.get("real_execution") is False
        and check.get("fail_closed") is False
        and bool(str(check.get("verdict") or "").strip())
        for check in checks
    )
    return _sync_base(
        "PROVEN" if valid else "REJECTED",
        verdict="SYNC_CLONE_DONE_COVERED" if valid else "SYNC_CLONE_DONE_INCOMPLETE",
        check_count=len(checks) if isinstance(checks, Sequence) else 0,
        fail_closed=not valid,
    )


def sync_clone_preflight_receipt(state: dict[str, object]) -> dict[str, object]:
    return sync_clone_safety_receipt(state)


def restore_published(root: Path, *, preflight: bool = False,
                      snapshot: bool = True,
                      max_download_gib: int | None = None,
                      prune_only: bool = False,
                      unlimited_download: bool = False,
                      copy_vault_only: bool = False) -> int:
    """Delegate all byte-verification and SAFE gates to the ONE restore engine."""
    root = root.resolve()
    cmd = [
        sys.executable, "-u", str(root / "tools" / "restore_alina.py"),
        "--replay-ready", "--recover-verifiable",
        "--destination", str(root / "runtime" / "recovery" / "full"),
        "--catalog", str(root / "catalog" / "DATA_INDEX.json"),
        "--metrics", str(root / "catalog" / "DATA_METRICS.json"),
    ]
    if copy_vault_only:
        cmd.append("--copy-vault-only")
    if preflight and prune_only:
        raise SyncError("cannot combine cache pruning with restoration preflight")
    if prune_only:
        # Metadata/SHA checks and local cache deletion only: hard zero-byte
        # network payload cap is a second independent safety barrier.
        cmd.extend(("--prune-cache-only", "--max-download-gib", "0"))
    elif preflight:
        cmd.append("--preflight-only")
    elif unlimited_download:
        cmd.append("--unlimited-download")
    else:
        # Keep all historical/unselected local cache copies unless the operator
        # explicitly requested --prune-cache-only in a separate operation.
        if max_download_gib is not None:
            if type(max_download_gib) is not int or max_download_gib <= 0:
                raise SyncError("download cap must be a positive whole number of GiB")
            cmd.extend(("--max-download-gib", str(max_download_gib)))
    # Workspace snapshots and historical recovery capsules belong to the
    # explicit full-archive profile, not the clean replay/backtest corpus.
    env = os.environ.copy()
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["PYTHONUTF8"] = "1"
    if not env.get("GH_TOKEN") and not env.get("GITHUB_TOKEN"):
        try:
            auth = subprocess.run(
                ["gh", "auth", "token"], check=False,
                capture_output=True, text=True,
            )
            if auth.returncode == 0 and auth.stdout.strip():
                env["GH_TOKEN"] = auth.stdout.strip()
        except OSError:
            pass
    try:
        return subprocess.run(cmd, cwd=root, env=env, check=False).returncode
    except OSError as exc:
        raise SyncError("Python restore could not be launched") from exc



def calculate_catalog_budget(
    index_path: Path, metrics_path: Path, *, copy_vault_only: bool = False,
) -> dict:
    """Offline, SHA-bound storage budget; never equate archive size with replay data.

    These are manifest bytes, NOT downloaded/verified bytes or economic proof.
    """
    try:
        from tools.partitioned_data_index import select_index_rows
        from tools.restore_alina import _load_replay_ready_plan
    except ModuleNotFoundError:
        from partitioned_data_index import select_index_rows
        from restore_alina import _load_replay_ready_plan

    # This existing canonical verifier rejects stale metrics, malformed SAFE
    # asset identities, and incomplete catalog partitions. The budget report
    # needs rows from every quality class, so scan again through the bounded
    # partition selector after releasing the SAFE replay row set. Bind both
    # passes to the same exact index SHA rather than retaining the full index.
    proof, replay_rows, required = _load_replay_ready_plan(
        index_path, metrics_path, copy_vault_only=copy_vault_only,
    )
    replay_shard_count = len(replay_rows)
    replay_logical_bytes = int(proof["safe_logical_bytes"])
    del replay_rows
    metadata, index_rows = select_index_rows(
        index_path,
        lambda row: (
            not copy_vault_only
            or str(row.get("family") or "").startswith("copy_vault_")
        ),
    )
    if (
        metadata.get("_verified_shard_count") != proof["indexed_shards"]
        or hashlib.sha256(index_path.read_bytes()).hexdigest()
        != proof["source_index_sha256"]
    ):
        raise ValueError("BUDGET_VERIFIED_CATALOG_CHANGED")
    by_quality: dict[str, dict[str, int]] = {}
    by_venue: dict[str, dict[str, int]] = {}
    by_family: dict[str, dict[str, int]] = {}
    safe_by_venue_family: dict[str, dict[str, dict]] = {}
    total_logical_bytes = 0

    def accumulate(buckets: dict[str, dict[str, int]], key: str, size: int) -> None:
        bucket = buckets.setdefault(key, {"shards": 0, "logical_bytes": 0})
        bucket["shards"] += 1
        bucket["logical_bytes"] += size

    for row in index_rows:
        if not isinstance(row, dict):
            raise ValueError("BUDGET_INVALID_INDEX_ROW")
        status = row.get("quality_status")
        if status not in {"SAFE", "PARTIAL", "REJECT", "STALE"}:
            raise ValueError("BUDGET_UNKNOWN_QUALITY_STATUS")
        size = row.get("bytes")
        if type(size) is not int or size < 0:
            raise ValueError("BUDGET_UNKNOWN_SHARD_SIZE")
        quality = (
            "SAFE_REPLAY" if row.get("replay_compatible") is True
            else "SAFE_NOT_REPLAY"
        ) if status == "SAFE" else status
        accumulate(by_quality, quality, size)
        accumulate(by_venue, str(row.get("venue") or "unknown").lower(), size)
        accumulate(by_family, str(row.get("family") or "unknown").lower(), size)
        if quality == "SAFE_REPLAY":
            # Only catalogue metadata. Time bounds are NOT a continuity,
            # synchronized-venues, replay or out-of-sample certificate.
            venue = str(row.get("venue") or "unknown").lower()
            family = str(row.get("family") or "unknown").lower()
            bucket = safe_by_venue_family.setdefault(venue, {}).setdefault(
                family, {
                    "shards": 0, "logical_bytes": 0,
                    "reported_events": 0, "event_count_missing_shards": 0,
                    "first_ts_ms": None, "last_ts_ms": None,
                    "time_bounds_missing_shards": 0,
                },
            )
            bucket["shards"] += 1
            bucket["logical_bytes"] += size
            events = row.get("event_count")
            if type(events) is int and events > 0:
                bucket["reported_events"] += events
            else:
                bucket["event_count_missing_shards"] += 1
            start, end = row.get("start_ts_ms"), row.get("end_ts_ms")
            if (type(start) is int and type(end) is int
                    and 0 <= start <= end):
                if bucket["first_ts_ms"] is None or start < bucket["first_ts_ms"]:
                    bucket["first_ts_ms"] = start
                if bucket["last_ts_ms"] is None or end > bucket["last_ts_ms"]:
                    bucket["last_ts_ms"] = end
            else:
                bucket["time_bounds_missing_shards"] += 1
        total_logical_bytes += size

    if by_quality.get("SAFE_REPLAY", {}).get("shards", 0) != replay_shard_count:
        raise ValueError("BUDGET_REPLAY_SHARD_COUNT_MISMATCH")

    # One Release ZIP can hold many logical shards: count its network bytes
    # once, and do not claim that a PARTIAL member makes the whole ZIP waste.
    selected_outer_bytes = sum(size for size, _digest in required.values())
    return {
        "schema": "alina.catalog_storage_budget.v1",
        "status": "CATALOG_ONLY_NOT_RESTORED",
        "selection_scope": proof["selection_scope"],
        "selection_families": proof["selection_families"],
        "source_index_sha256": proof["source_index_sha256"],
        "indexed_shards": proof["indexed_shards"],
        "logical_shard_bytes_all_qualities": total_logical_bytes,
        "by_quality": dict(sorted(by_quality.items())),
        "by_venue": dict(sorted(by_venue.items())),
        "by_family": dict(sorted(by_family.items())),
        "safe_by_venue_family": {
            venue: dict(sorted(families.items()))
            for venue, families in sorted(safe_by_venue_family.items())
        },
        "safe_time_bounds_meaning": (
            "Earliest and latest declared shard timestamps only; NOT continuous "
            "coverage or an executable replay/backtest certificate."
        ),
        "replay_selected_shards": replay_shard_count,
        "replay_selected_logical_bytes": replay_logical_bytes,
        "replay_selected_release_assets": len(required),
        "replay_selected_release_download_bytes": selected_outer_bytes,
        "selected_release_asset_sizes_sha_bound": True,
        "historical_release_total_bytes": None,
        "local_disk_requirement_bytes": None,
        "unselected_assets_proven_unrecoverable": False,
        "unselected_payloads_deleted": False,
        "note": (
            "Catalog accounting only. SAFE+replay-compatibility does not prove "
            "time synchronization, cross-venue continuity, net PnL, downloaded "
            "SHA-256 parity, or total disk space. To measure disk capacity and "
            "analysis receipts, use --preflight-only; it does not download "
            "market payloads. PARTIAL/REJECT data must be preserved for repair."
        ),
        "paper_only": True,
        "read_only": True,
        "real_execution": False,
    }


def _read_restore_status(
    report_path: Path, *, expected_catalog_sha256: str | None = None
) -> tuple[str, str | None, str | None]:
    """Read the byte-level certificate; a process exit code alone is not proof."""
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return "RESTORE_INCOMPLETE", None, "missing or invalid restore report"
    if not isinstance(payload, dict):
        return "RESTORE_INCOMPLETE", None, "restore report is not an object"
    status = str(payload.get("status") or "RESTORE_INCOMPLETE")
    inventory_sha = payload.get("source_inventory_sha256")
    if not isinstance(inventory_sha, str) or re.fullmatch(r"[0-9a-f]{64}", inventory_sha) is None:
        return "RESTORE_INCOMPLETE", None, "restore report has no valid inventory SHA-256"
    if payload.get("repository") != REPOSITORY:
        return "RESTORE_INCOMPLETE", inventory_sha, "restore report repository mismatch"
    if expected_catalog_sha256 is not None:
        if not re.fullmatch(r"[0-9a-f]{64}", expected_catalog_sha256):
            return "RESTORE_INCOMPLETE", inventory_sha, "invalid canonical index digest"
        verified = payload.get("catalog_verification")
        if (not isinstance(verified, dict)
                or verified.get("source_index_sha256") != expected_catalog_sha256):
            return (
                "RESTORE_INCOMPLETE", inventory_sha,
                "restore report is not bound to the current canonical DATA_INDEX SHA-256",
            )
    if status == "REPLAY_READY_COMPLETE":
        classification = payload.get("classification")
        verification = payload.get("catalog_verification")
        if not isinstance(classification, dict) or not isinstance(verification, dict):
            return (
                "RESTORE_INCOMPLETE", inventory_sha,
                "restore report has no exact SAFE materialization parity",
            )
        expected_shards = classification.get("expected_usable_shards")
        usable_shards = classification.get("usable_shards")
        expected_bytes = classification.get("expected_usable_bytes")
        usable_bytes = classification.get("usable_bytes")
        catalog_safe = verification.get("safe_catalog_shards", expected_shards)
        if (
            type(expected_shards) is not int or expected_shards < 0
            or type(usable_shards) is not int or usable_shards != expected_shards
            or type(expected_bytes) is not int or expected_bytes < 0
            or type(usable_bytes) is not int or usable_bytes != expected_bytes
            or type(catalog_safe) is not int or catalog_safe != expected_shards
            or classification.get("materialization_complete") is not True
            or classification.get("failures") not in ([], None)
        ):
            return (
                "RESTORE_INCOMPLETE", inventory_sha,
                "restore report has no exact SAFE materialization parity",
            )
    return status, inventory_sha, None


def _read_safe_shard_summary(
    report_path: Path, *, expected_catalog_sha256: str | None = None,
) -> dict[str, object]:
    """Expose only the AlinaSync-owned SAFE registry counters in SYNC_REPORT."""
    empty: dict[str, object] = {
        "safe_shard_database": None,
        "safe_replayable_shards": 0,
        "safe_backtestable_shards": 0,
        "registry_reused_shards": 0,
        "registry_recorded_shards": 0,
        "l2_certification_status": "NOT_AVAILABLE",
        "l2_catalog_sha256": None,
        "l2_snapshot_backtestable_shards": 0,
        "l2_continuous_replayable_shards": 0,
        "l2_reanchored_segment_assets": 0,
        "l2_blocked_shards": 0,
        "l2_indexed_shards": 0,
        "l2_audited_shards": 0,
        "l2_not_downloaded_locally": 0,
        "l2_scope_complete": False,
    }
    try:
        if report_path.is_symlink() or not report_path.is_file():
            return empty
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return empty
    status, _inventory_sha, report_error = _read_restore_status(
        report_path, expected_catalog_sha256=expected_catalog_sha256,
    )
    if status != "REPLAY_READY_COMPLETE" or report_error is not None:
        return empty
    classification = payload.get("classification")
    if not isinstance(classification, dict):
        return empty
    if (
        classification.get("materialization_complete") is not True
        or classification.get("failures") not in ([], None)
    ):
        return empty
    expected_usable = classification.get("expected_usable_shards")
    usable = classification.get("usable_shards")
    expected_bytes = classification.get("expected_usable_bytes")
    usable_bytes = classification.get("usable_bytes")
    if (
        type(expected_usable) is not int or expected_usable < 0
        or type(usable) is not int or usable != expected_usable
        or type(expected_bytes) is not int or expected_bytes < 0
        or type(usable_bytes) is not int or usable_bytes != expected_bytes
    ):
        return empty
    database = classification.get("safe_shard_database")
    database_name = Path(database).name if isinstance(database, str) else None
    if database_name != "SAFE_SHARDS.sqlite3":
        database_name = None
    summary = {
        "safe_shard_database": database_name,
        "safe_replayable_shards": usable,
        "safe_backtestable_shards": usable,
        "registry_reused_shards": int(
            classification.get("registry_reused_shards") or 0
        ),
        "registry_recorded_shards": int(
            classification.get("registry_recorded_shards") or 0
        ),
        "l2_certification_status": "NOT_AVAILABLE",
        "l2_catalog_sha256": None,
        "l2_snapshot_backtestable_shards": 0,
        "l2_continuous_replayable_shards": 0,
        "l2_reanchored_segment_assets": 0,
        "l2_blocked_shards": 0,
        "l2_indexed_shards": 0,
        "l2_audited_shards": 0,
        "l2_not_downloaded_locally": 0,
        "l2_scope_complete": False,
    }
    if database_name is None:
        return summary
    database_path = report_path.parent / database_name
    if database_path.is_symlink() or not database_path.is_file():
        return summary
    verification = payload.get("catalog_verification")
    expected_catalog = (
        verification.get("source_index_sha256")
        if isinstance(verification, dict) else None
    )
    try:
        uri = database_path.resolve().as_uri() + "?mode=ro"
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
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as connection:
            meta = dict(connection.execute(
                "SELECT key, value FROM l2_certification_meta "
                "WHERE key IN ('run_status', 'active_catalog_sha256', "
                "'catalog_indexed_shards', 'catalog_audited_shards', "
                "'catalog_not_downloaded_locally', 'catalog_limit_applied', "
                "'catalog_scope_complete')"
            ))
            active_catalog = meta.get("active_catalog_sha256")
            run_status = meta.get("run_status")
            try:
                scope_counts = {
                    "l2_indexed_shards": int(meta["catalog_indexed_shards"]),
                    "l2_audited_shards": int(meta["catalog_audited_shards"]),
                    "l2_not_downloaded_locally": int(
                        meta["catalog_not_downloaded_locally"]
                    ),
                }
                scope_metadata_valid = all(value >= 0 for value in scope_counts.values())
            except (KeyError, TypeError, ValueError):
                scope_counts = {}
                scope_metadata_valid = False
            if run_status in {"PARTIAL_LOCAL", "LIMITED"}:
                summary["l2_certification_status"] = run_status
                summary["l2_catalog_sha256"] = active_catalog
                summary.update(scope_counts)
                return summary
            if (
                run_status != "COMPLETE"
                or not isinstance(expected_catalog, str)
                or active_catalog != expected_catalog
                or not scope_metadata_valid
                or meta.get("catalog_scope_complete") != "true"
                or meta.get("catalog_limit_applied") != "false"
                or scope_counts.get("l2_audited_shards")
                != scope_counts.get("l2_indexed_shards")
            ):
                summary["l2_certification_status"] = "STALE_OR_INCOMPLETE"
                summary.update(scope_counts)
                return summary
            counts = connection.execute("""
                SELECT
                    SUM(CASE WHEN snapshot_backtestable=1 THEN 1 ELSE 0 END),
                    SUM(CASE WHEN continuous_replayable=1 THEN 1 ELSE 0 END),
                    SUM(CASE WHEN status='BLOCKED' THEN 1 ELSE 0 END)
                FROM l2_certifications
                WHERE catalog_sha256=?
            """, (active_catalog,)).fetchone()
            has_repaired = connection.execute("""
                SELECT 1 FROM sqlite_master
                WHERE type='table' AND name='l2_reanchored_segment_assets'
            """).fetchone()
            repaired_count = (
                connection.execute(
                    "SELECT COUNT(*) FROM l2_reanchored_segment_assets "
                    "WHERE catalog_sha256=?", (active_catalog,),
                ).fetchone()[0]
                if has_repaired else 0
            )
    except (OSError, sqlite3.Error, ValueError):
        return summary
    summary.update({
        "l2_certification_status": "COMPLETE",
        "l2_catalog_sha256": active_catalog,
        **scope_counts,
        "l2_scope_complete": True,
        "l2_snapshot_backtestable_shards": int(counts[0] or 0),
        "l2_continuous_replayable_shards": int(counts[1] or 0),
        "l2_reanchored_segment_assets": int(repaired_count or 0),
        "l2_blocked_shards": int(counts[2] or 0),
    })
    return summary


def _unpack_report_contract(unpack_report: object) -> dict[str, object]:
    """Expose full-corpus and active-scope SAFE materialization separately.

    ``unpack_scope_complete`` means every shard in the declared unpack scope
    exists as verified JSONL. ``unpack_complete`` is stricter: the entire
    restored selection is physically materialized. A Copy-Vault-only JSONL
    extraction over an all-SAFE restore therefore remains certified and
    scope-complete, while the full-corpus field stays false.
    """
    if not isinstance(unpack_report, dict):
        return {
            "unpack_status": None,
            "unpack_certified": False,
            "unpack_complete": False,
            "unpack_scope_complete": False,
            "unpack_selection_scope": None,
            "unpack_scope": None,
            "unpack_certified_shards": None,
            "unpack_scope_shards": None,
            "unpack_unpacked_shards": None,
            "unpack_streamable_shards": None,
            "unpack_physical_jsonl_available": False,
            "unpack_streamable_gzip_available": False,
            "unpack_read_mode": None,
        }
    status = unpack_report.get("status")
    mode = unpack_report.get("mode")
    selection_scope = unpack_report.get("selection_scope")
    unpack_scope = unpack_report.get("unpack_scope")
    certified_shards = unpack_report.get("certified_shards")
    scope_shards = unpack_report.get("unpack_scope_shards")
    unpacked_shards = unpack_report.get("unpacked_shards")
    streamable_shards = unpack_report.get("streamable_shards")
    physical = unpack_report.get("physical_jsonl_available") is True
    streamable = unpack_report.get("streamable_gzip_available") is True
    read_mode = unpack_report.get("replay_read_mode")
    valid_counts = all(
        type(value) is int and value > 0
        for value in (certified_shards, scope_shards, streamable_shards)
    ) and type(unpacked_shards) is int and 0 <= unpacked_shards <= scope_shards
    valid_scope = (
        selection_scope in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}
        and unpack_scope in {"ALL_SAFE_REPLAYABLE", "COPY_VAULT_ONLY"}
        and valid_counts
        and scope_shards <= certified_shards
        and streamable_shards == scope_shards
        and (
            (unpack_scope == "ALL_SAFE_REPLAYABLE"
             and selection_scope == "ALL_SAFE_REPLAYABLE"
             and scope_shards == certified_shards)
            or unpack_scope == "COPY_VAULT_ONLY"
        )
    )
    physical_scope_complete = valid_scope and unpacked_shards == scope_shards
    full_jsonl_scope = (
        status == "SAFE_UNPACK_COMPLETE"
        and mode == "FULL_JSONL"
        and physical
        and streamable
        and read_mode == "JSONL"
        and physical_scope_complete
    )
    seal_only_scope = (
        status == "SAFE_SEAL_CERTIFICATION_COMPLETE"
        and mode == "SEAL_ONLY"
        and not physical
        and streamable
        and read_mode == "GZIP_STREAM"
        and valid_scope
        and unpacked_shards < scope_shards
    )
    certified = full_jsonl_scope or seal_only_scope
    full_selection_materialized = (
        full_jsonl_scope
        and unpack_scope == selection_scope
        and scope_shards == certified_shards
    )
    return {
        "unpack_status": status,
        "unpack_certified": certified,
        "unpack_complete": full_selection_materialized,
        "unpack_scope_complete": full_jsonl_scope,
        "unpack_selection_scope": selection_scope,
        "unpack_scope": unpack_scope,
        "unpack_certified_shards": certified_shards,
        "unpack_scope_shards": scope_shards,
        "unpack_unpacked_shards": unpacked_shards,
        "unpack_streamable_shards": streamable_shards,
        "unpack_physical_jsonl_available": physical,
        "unpack_streamable_gzip_available": streamable,
        "unpack_read_mode": read_mode,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Update canonical main and preflight SAFE/replayable "
                    "shards; downloads require --download-safe."
    )
    parser.add_argument(
        "--skip-update", action="store_true",
        help="restore after a fresh git clone without another fetch",
    )
    parser.add_argument(
        "--preflight-only", action="store_true",
        help="inventory historical data and disk without downloading it",
    )
    parser.add_argument(
        "--no-snapshot-materialization", action="store_true",
        help="keep ignored workspace files intact; still download snapshot assets",
    )
    parser.add_argument(
        "--prune-cache-only", action="store_true",
        help="remove only locally SHA-verified, unselected Release cache copies; "
             "no market payload downloads or remote deletions",
    )
    parser.add_argument(
        "--download-safe", action="store_true",
        help="explicitly hydrate SAFE/replayable assets after an explicit operator opt-in",
    )
    parser.add_argument(
        "--max-download-gib", type=int, default=8,
        help="limit NEW SAFE payload transfers to this many GiB "
             "(default %(default)s)",
    )
    parser.add_argument(
        "--unpack-safe", action="store_true",
        help="unpack certified SAFE gzip shards to JSONL with disk guard and SHA receipts",
    )
    parser.add_argument(
        "--all-safe", action="store_true",
        help="restore all catalog-selected SAFE/replayable assets without a download cap",
    )
    parser.add_argument(
        "--copy-vault-only", action="store_true",
        help="restrict SAFE restoration and catalog accounting to copy_vault_* families",
    )
    parser.add_argument(
        "--catalog-budget", action="store_true",
        help="offline SAFE/PARTIAL/REJECT and replay-ready byte accounting; "
             "no git fetch, GitHub API, payload download or local mutations",
    )
    args = parser.parse_args(argv)
    if args.catalog_budget:
        root = Path(__file__).resolve().parents[1]
        try:
            report = calculate_catalog_budget(
                root / "catalog" / "DATA_INDEX.json",
                root / "catalog" / "DATA_METRICS.json",
                copy_vault_only=args.copy_vault_only,
            )
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            print(f"ALINA_BUDGET_FAIL: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    if args.all_safe and any(token == "--max-download-gib" or token.startswith("--max-download-gib=") for token in (argv if argv is not None else sys.argv[1:])):
        print("ALINA_SYNC_FAIL: --all-safe conflicts with --max-download-gib", file=sys.stderr)
        return 2
    if args.all_safe and not args.download_safe:
        print("ALINA_SYNC_FAIL: --all-safe requires --download-safe", file=sys.stderr)
        return 2
    if args.unpack_safe and not args.download_safe:
        print("ALINA_SYNC_FAIL: --unpack-safe requires --download-safe", file=sys.stderr)
        return 2
    if args.max_download_gib <= 0:
        print("ALINA_SYNC_FAIL: --max-download-gib must be positive", file=sys.stderr)
        return 2
    if sum((args.download_safe, args.preflight_only, args.prune_cache_only)) > 1:
        print("ALINA_SYNC_FAIL: choose exactly one of --download-safe, "
              "--preflight-only or --prune-cache-only", file=sys.stderr)
        return 2
    effective_download = args.download_safe
    effective_preflight = not (args.download_safe or args.prune_cache_only)
    if sys.version_info < (3, 10):  # noqa: UP036 -- keep a clear CLI error on unsupported host Python.
        print("ALINA_SYNC_FAIL: Python 3.10 or newer is required", file=sys.stderr)
        return 2
    root = Path(__file__).resolve().parents[1]
    # Aucun ecran noir : la premiere ligne part avant tout travail Git.
    print("ALINA_SYNC_PHASE=DEMARRAGE (controle du code, mise a jour de main, puis SAFE)",
          file=sys.stderr, flush=True)
    try:
        head = synchronize_main(root, update=not args.skip_update)
        print(f"ALINA_MAIN_SHA={head}", flush=True)
        if effective_preflight:
            print("ALINA_PREVIEW_ONLY: no market payload download. "
                  "Use --download-safe for bounded SAFE-only restoration.", flush=True)
        if args.prune_cache_only:
            print("ALINA_LOCAL_CACHE_PRUNE_ONLY: no market downloads and no GitHub asset deletions.", flush=True)
        # A previous successful report must never certify a new restore run.
        # Preserve the historical report for diagnosis, but require this run
        # to replace it with fresh evidence before reporting success.
        report_dir = root / "runtime" / "recovery" / "full"
        report_name = "RESTORE_PREFLIGHT.json" if effective_preflight else "RESTORE_REPORT.json"
        prior_report = report_dir / report_name
        prior_identity = None
        if prior_report.is_symlink():
            raise SyncError("refusing symlinked restore report")
        try:
            stat = prior_report.stat()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise SyncError(f"cannot inspect prior restore report: {exc}") from exc
        else:
            if not prior_report.is_file():
                raise SyncError("restore report path is not a regular file")
            prior_identity = (stat.st_mtime_ns, stat.st_ctime_ns)
        code = restore_published(
            root, preflight=effective_preflight,
            snapshot=not args.no_snapshot_materialization,
            max_download_gib=(None if args.all_safe else args.max_download_gib) if effective_download else None,
            prune_only=args.prune_cache_only,
            unlimited_download=args.all_safe,
            copy_vault_only=args.copy_vault_only,
        )
        if args.prune_cache_only:
            # The restore engine writes CACHE_PRUNE_REPORT.json; never turn a
            # maintenance success into a certified SYNC_REPORT.
            return code
    except SyncError as exc:
        print(f"ALINA_SYNC_FAIL: {exc}", file=sys.stderr)
        return 2
    # Bind the local update and Release result to a durable, non-secret checkpoint.
    try:
        report_dir = root / "runtime" / "recovery" / "full"
        report_dir.mkdir(parents=True, exist_ok=True)
        report_name = (
            "RESTORE_PREFLIGHT.json" if effective_preflight else "RESTORE_REPORT.json"
        )
        index_file = root / "catalog" / "DATA_INDEX.json"
        catalog_sha256 = hashlib.sha256(index_file.read_bytes()).hexdigest()
        restore_status, inventory_sha, report_error = _read_restore_status(
            report_dir / report_name,
            expected_catalog_sha256=catalog_sha256 if not effective_preflight else None,
        )
        safe_shard_summary = _read_safe_shard_summary(
            report_dir / report_name,
            expected_catalog_sha256=catalog_sha256 if not effective_preflight else None,
        )
        current_report = report_dir / report_name
        if current_report.is_symlink() or not current_report.is_file():
            restore_status, report_error = "RESTORE_INCOMPLETE", "missing or unsafe restore report"
        elif prior_identity is not None:
            current = current_report.stat()
            if (current.st_mtime_ns, current.st_ctime_ns) == prior_identity:
                restore_status, report_error = "RESTORE_INCOMPLETE", "restore did not refresh its report"
        certified = (
            not effective_preflight
            and code == 0
            and restore_status == "REPLAY_READY_COMPLETE"
            and report_error is None
        )
        effective_code = code
        if not effective_preflight and code == 0 and not certified:
            effective_code = 2
        unpack_report = None
        if certified and args.unpack_safe:
            try:
                try:
                    from tools.unpack_verified_safe import expand_safe_corpus
                except ModuleNotFoundError:
                    from unpack_verified_safe import expand_safe_corpus
                unpack_report = expand_safe_corpus(
                    report_dir, catalog_sha256=catalog_sha256,
                    catalog_path=index_file,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                report_error = f"SAFE_UNPACK_INCOMPLETE: {exc}"[:700]
                print(f"ALINA_UNPACK_FAIL: {report_error}", file=sys.stderr, flush=True)
                effective_code = 3
                certified = False
        restore_receipt_sha256 = _sha256_file(report_dir / report_name)
        unpack_receipt_sha256 = (
            _sha256_file(report_dir / "UNPACK_REPORT.json")
            if unpack_report is not None else None
        )
        if certified and restore_receipt_sha256 is None:
            report_error = "missing or unsafe restore receipt bytes"
            effective_code = 2
            certified = False
        if certified and args.unpack_safe and unpack_receipt_sha256 is None:
            report_error = "missing or unsafe unpack receipt bytes"
            effective_code = 3
            certified = False
        checkpoint = {
            "schema": "alina.main_sync.v1",
            "repository": REPOSITORY,
            "branch": "main",
            "git_head": head,
            "catalog_index_sha256": catalog_sha256,
            "restore_exit_code": code,
            "market_payload_download_opt_in": bool(effective_download),
            "download_cap_gib": (None if args.all_safe else args.max_download_gib) if effective_download else None,
            "selection_scope": (
                "COPY_VAULT_ONLY" if args.copy_vault_only else "ALL_SAFE_REPLAYABLE"
            ),
            "status": "REPLAY_READY_COMPLETE" if certified else "RESTORE_INCOMPLETE",
            "restore_report": report_name,
            "restore_report_status": restore_status,
            "restore_report_sha256": restore_receipt_sha256,
            "source_inventory_sha256": inventory_sha,
            "report_validation_error": report_error,
            "unpack_requested": bool(args.unpack_safe),
            **_unpack_report_contract(unpack_report),
            "unpack_report": "UNPACK_REPORT.json" if unpack_report else None,
            "unpack_report_sha256": unpack_receipt_sha256,
            **safe_shard_summary,
        }
        path = report_dir / "SYNC_REPORT.json"
        temporary = path.with_suffix(".json.partial")
        temporary.write_text(json.dumps(checkpoint, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        print(f"ALINA_SYNC_FAIL: cannot persist sync checkpoint: {exc}", file=sys.stderr)
        return 2
    if effective_code:
        print(
            "ALINA_SYNC_INCOMPLETE: code is synchronized but published evidence "
            "is not proven byte-complete; see "
            "runtime/recovery/full/RESTORE_REPORT.json or RESTORE_PREFLIGHT.json",
            file=sys.stderr,
        )
    return effective_code


if __name__ == "__main__":
    raise SystemExit(main())
