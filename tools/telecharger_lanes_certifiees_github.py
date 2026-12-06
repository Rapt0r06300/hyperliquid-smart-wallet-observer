"""AlinaSync — rapatrie les lanes cloud « marché » et « contexte », jusqu'ici jamais téléchargées.

Six lanes collectent sur GitHub ; quatre seulement étaient rapatriées (fills poll, fills WS,
carnets L2, explorer). Les deux autres produisaient des données qui n'atteignaient ni le coffre
ni le laboratoire :

* ``copy-vault-market-lanes``   : transactions publiques et bougies 1 min ;
* ``copy-vault-contexte-lanes`` : positions des leaders (``clearinghouseState``, relevées 24 h/24
  dans le cloud — la continuité qui manquait à l'étude de réplication lente) et tranches TWAP.

Le certificateur est l'UNIQUE autorité de validation et d'identité : chaque ligne d'artefact est
soumise à la règle de sa famille (``certifier_lignes``) ; seules les lignes acceptées et non déjà
présentes sont AJOUTÉES au ruban local du même nom, telles que la lane les a écrites (leur
provenance n'est pas réécrite). Le ruban passe ensuite par le Certificateur comme toute collecte.

PAPER / lecture seule. FAIL-SOFT : sans ``gh``, sans run ou sans artefact, rien n'est modifié.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

from telecharger_fills_lanes_github import (  # noqa: E402
    _gh_reel,
    gh_disponible,
    verifier_artefacts_recus,
)

from hl_observer.alerts.durability import SingleWriterFileLock, WriterBusy  # noqa: E402
from hl_observer.collection.collecte_fiable import ajouter_atomique, ecrire_atomique  # noqa: E402
from hl_observer.datasets import coffre_certifie as C  # noqa: E402

DATA = Path("runtime") / "data"
#: lane -> (workflow, rubans produits). Chaque ruban doit être connu du certificateur.
LANES: dict[str, tuple[str, tuple[str, ...]]] = {
    "market": ("copy-vault-market-lanes.yml", ("copy_vault_trades_lane.jsonl", "copy_vault_candle_lane.jsonl")),
    "contexte": ("copy-vault-contexte-lanes.yml", ("copy_vault_positions_lane.jsonl", "copy_vault_twap_lane.jsonl",
                                                    "copy_vault_snapshots_lane.jsonl",
                                                    "copy_vault_orders_lane.jsonl")),
}

_PENDING_SCHEMA = "alina.pending_lane_runs.v1"


def _pending_path(root: Path) -> Path:
    """État opérationnel local, hors coffre et hors données certifiées."""
    return root / "runtime" / "locks" / "alina_lanes_pending_runs.json"


def _empty_pending_state() -> dict[str, Any]:
    return {
        "schema": _PENDING_SCHEMA,
        "pending_by_lane": {lane: [] for lane in LANES},
        "completed_by_lane": {lane: [] for lane in LANES},
        "cursor_by_lane": {lane: None for lane in LANES},
    }


def _load_pending_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return _empty_pending_state()
    snapshot = path.lstat()
    if stat.S_ISLNK(snapshot.st_mode) or not stat.S_ISREG(snapshot.st_mode) \
            or int(getattr(snapshot, "st_file_attributes", 0)) & 0x400:
        raise ValueError("PENDING_STATE_NOT_REGULAR")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError("PENDING_STATE_UNREADABLE") from exc
    if not isinstance(value, dict) or value.get("schema") != _PENDING_SCHEMA:
        raise ValueError("PENDING_STATE_SCHEMA_INVALID")
    queues = value.get("pending_by_lane")
    if not isinstance(queues, dict) or set(queues) != set(LANES):
        raise ValueError("PENDING_STATE_LANES_INVALID")
    completed = value.get("completed_by_lane", {lane: [] for lane in LANES})
    cursors = value.get("cursor_by_lane", {lane: None for lane in LANES})
    if not isinstance(completed, dict) or set(completed) != set(LANES):
        raise ValueError("PENDING_STATE_COMPLETED_INVALID")
    if not isinstance(cursors, dict) or set(cursors) != set(LANES):
        raise ValueError("PENDING_STATE_CURSOR_INVALID")
    normalized: dict[str, Any] = {
        "schema": _PENDING_SCHEMA,
        "pending_by_lane": {},
        "completed_by_lane": {},
        "cursor_by_lane": {},
    }
    for lane in LANES:
        entries = queues[lane]
        if not isinstance(entries, list):
            raise ValueError("PENDING_STATE_QUEUE_INVALID")
        seen: set[str] = set()
        normalized_entries = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("PENDING_STATE_ENTRY_INVALID")
            run_id = entry.get("run_id")
            attempts = entry.get("attempt_count", 0)
            first_seen = entry.get("first_seen_ms", 0)
            last_attempt = entry.get("last_attempt_ms", 0)
            if (not isinstance(run_id, str) or not run_id.isdecimal() or run_id in seen
                    or not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 0
                    or not isinstance(first_seen, int) or isinstance(first_seen, bool) or first_seen < 0
                    or not isinstance(last_attempt, int) or isinstance(last_attempt, bool) or last_attempt < 0):
                raise ValueError("PENDING_STATE_ENTRY_INVALID")
            seen.add(run_id)
            last_status = entry.get("last_status", "QUEUED")
            if not isinstance(last_status, str) or len(last_status) > 64:
                raise ValueError("PENDING_STATE_ENTRY_INVALID")
            normalized_entries.append({
                "run_id": run_id,
                "workflow": LANES[lane][0],
                "first_seen_ms": first_seen,
                "last_attempt_ms": last_attempt,
                "attempt_count": attempts,
                "last_status": last_status,
            })
        done = completed[lane]
        cursor = cursors[lane]
        if (not isinstance(done, list) or any(not isinstance(run_id, str) or not run_id.isdecimal()
                                              for run_id in done)
                or len(set(done)) != len(done)):
            raise ValueError("PENDING_STATE_COMPLETED_INVALID")
        if seen.intersection(done):
            raise ValueError("PENDING_STATE_DUPLICATE_RUN_STATE")
        if cursor is not None and (not isinstance(cursor, str) or not cursor.isdecimal()):
            raise ValueError("PENDING_STATE_CURSOR_INVALID")
        normalized["pending_by_lane"][lane] = normalized_entries
        normalized["completed_by_lane"][lane] = done
        normalized["cursor_by_lane"][lane] = cursor
    return normalized


def _save_pending_state(path: Path, state: dict[str, Any]) -> None:
    texte = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ecrire_atomique(path, texte)


def lister_runs(gh, cwd: Path, workflow: str, limite: int) -> list[str]:
    ids, _erreur = lister_runs_detail(gh, cwd, workflow, limite)
    return ids


def lister_runs_detail(gh, cwd: Path, workflow: str, limite: int) -> tuple[list[str], str | None]:
    """Inventorie tous les runs terminés sur toutes les pages, sans les confondre au quota d'import.

    ``limite`` reste dans la signature pour compatibilité historique ; le budget d'import est appliqué
    séparément après mise en file durable, afin qu'un backlog ne fasse pas disparaître les anciens runs.
    """
    del limite
    endpoint = (
        "repos/Rapt0r06300/hyperliquid-smart-wallet-observer/actions/workflows/"
        f"{workflow}/runs?per_page=100"
    )
    expression = '.workflow_runs[] | select(.status == "completed") | [.id, .status, (.conclusion // "")] | @tsv'
    try:
        res = gh(["api", "--paginate", "--jq", expression, endpoint], cwd)
    except Exception as exc:
        return [], f"RUN_LIST_ERROR:{type(exc).__name__}"
    if res.returncode != 0:
        return [], "RUN_LIST_FAILED"
    ids: list[str] = []
    conclusions = {"success", "failure", "cancelled", "timed_out"}
    for row in (res.stdout or "").splitlines():
        fields = row.split("\t")
        if len(fields) != 3:
            return [], "RUN_LIST_INVALID_ROW"
        run_id, status, conclusion = fields
        if not run_id.isdecimal():
            return [], "RUN_LIST_INVALID_ID"
        if status != "completed" or conclusion not in conclusions:
            continue
        if run_id not in ids:
            ids.append(run_id)
    return ids, None


def _signature_stat(snapshot: os.stat_result) -> tuple[int, ...]:
    attributes = int(getattr(snapshot, "st_file_attributes", 0))
    if stat.S_ISLNK(snapshot.st_mode) or attributes & 0x400 or not stat.S_ISREG(snapshot.st_mode):
        raise OSError("chemin non régulier ou point de réanalyse")
    signature = (int(snapshot.st_dev), int(snapshot.st_ino), int(snapshot.st_size), int(snapshot.st_mtime_ns))
    # Sous Windows, st_ctime est la création et path.stat/fstat peuvent l'arrondir différemment.
    # Le vrai ChangeTime NTFS est contrôlé sur le descripteur ouvert ci-dessous.
    return signature if os.name == "nt" else signature + (int(getattr(snapshot, "st_ctime_ns", 0)),)


def _signature_fichier(path: Path) -> tuple[int, ...]:
    return _signature_stat(path.stat(follow_symlinks=False))


def _change_time_handle(fd: int) -> int:
    """ChangeTime NTFS du descripteur ouvert ; échec => lecture non prouvée, donc refus."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    api = getattr(_change_time_handle, "_api", None)
    if api is None:
        class FileBasicInfo(ctypes.Structure):
            _fields_ = [
                ("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
                ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
                ("FileAttributes", wintypes.DWORD),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetFileInformationByHandleEx.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        api = (kernel, FileBasicInfo)
        _change_time_handle._api = api
    kernel, file_basic_info = api
    info = file_basic_info()
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
    if not kernel.GetFileInformationByHandleEx(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "NTFS ChangeTime indisponible")
    return int(info.ChangeTime)


def _enumerer_fichiers(root: Path, nom: str) -> tuple[list[Path], list[dict[str, str]]]:
    """Inventaire déterministe sans suivre les liens ; toute erreur invalide le lot."""
    fichiers: list[Path] = []
    erreurs: list[dict[str, str]] = []
    try:
        root_stat = root.stat(follow_symlinks=False)
        if stat.S_ISLNK(root_stat.st_mode) or int(getattr(root_stat, "st_file_attributes", 0)) & 0x400:
            raise OSError("racine d'artefacts réanalysée")
        if not stat.S_ISDIR(root_stat.st_mode):
            raise OSError("racine d'artefacts non répertoire")
    except FileNotFoundError:
        return [], []
    except OSError as exc:
        return [], [{"chemin": str(root), "type": type(exc).__name__, "phase": "root_scan"}]

    pile = [root]
    while pile:
        parent = pile.pop()
        try:
            with os.scandir(parent) as iterator:
                entrees = sorted(iterator, key=lambda entree: entree.name, reverse=True)
        except OSError as exc:
            erreurs.append({"chemin": str(parent.relative_to(root)), "type": type(exc).__name__,
                            "phase": "directory_scan"})
            continue
        for entree in entrees:
            path = Path(entree.path)
            try:
                snapshot = entree.stat(follow_symlinks=False)
                attributes = int(getattr(snapshot, "st_file_attributes", 0))
                if stat.S_ISLNK(snapshot.st_mode) or attributes & 0x400:
                    erreurs.append({"chemin": str(path.relative_to(root)),
                                    "type": "ReparsePointNotFollowed", "phase": "entry_type"})
                elif stat.S_ISDIR(snapshot.st_mode):
                    pile.append(path)
                elif stat.S_ISREG(snapshot.st_mode) and entree.name == nom:
                    fichiers.append(path)
            except OSError as exc:
                erreurs.append({"chemin": str(path.relative_to(root)), "type": type(exc).__name__,
                                "phase": "entry_stat"})
    fichiers.sort(key=lambda path: path.relative_to(root).as_posix())
    erreurs.sort(key=lambda item: (item["chemin"], item["phase"], item["type"]))
    return fichiers, erreurs


def _lire_jsonl_stable(path: Path, consommer) -> dict[str, Any]:
    """Lit une seule fois les octets, calcule leur SHA et refuse une mutation pendant lecture."""
    avant = _signature_fichier(path)
    digest = hashlib.sha256()
    octets = lignes = 0
    with path.open("rb") as handle:
        debut_handle = _signature_stat(os.fstat(handle.fileno()))
        if debut_handle != avant:
            raise OSError(f"fichier remplacé avant lecture: path={avant!r}, handle={debut_handle!r}")
        changement_debut = _change_time_handle(handle.fileno()) if os.name == "nt" else None
        for brut in handle:
            digest.update(brut)
            octets += len(brut)
            lignes += 1
            texte = brut.decode("utf-8", errors="strict").rstrip("\r\n")
            consommer(texte)
        fin_handle = _signature_stat(os.fstat(handle.fileno()))
        changement_fin = _change_time_handle(handle.fileno()) if os.name == "nt" else None
    apres = _signature_fichier(path)
    if (avant != fin_handle or avant != apres or octets != avant[2]
            or changement_debut != changement_fin):
        raise OSError("fichier modifié pendant lecture")
    return {"octets": octets, "lignes_brutes": lignes, "sha256": digest.hexdigest()}


def _cle_trade_native(record: dict[str, Any], famille: str) -> tuple[Any, ...] | None:
    if famille != C.FAMILLE_TRADES:
        return None
    tid = record.get("tid")
    tx_hash = record.get("hash")
    if tid is None and not tx_hash:
        return None
    return ("trade_native", record.get("coin"), record.get("exchange_ts_ms"), tid, tx_hash)


def _version_economique_trade(record: dict[str, Any]) -> tuple[Any, ...]:
    return (record.get("price"), record.get("size"),
            record.get("aggressor_side") if record.get("aggressor_side") is not None else record.get("side"))


def fusionner_ruban(root: Path, artefacts: Path, nom: str, *, now_ms: int | None = None) -> dict[str, Any]:
    """Ajoute au ruban local ``nom`` les lignes d'artefact certifiables et encore absentes."""
    detecte = C.detecter_famille(nom)
    if detecte is None:
        return {"ruban": nom, "statut": "FAMILLE_INCONNUE", "ajoutees": 0, "artefacts": [],
                "erreurs_lecture": [], "raisons_rejet": {}, "conflits_identite_natif": 0}
    famille, source = detecte
    maintenant = int(time.time() * 1000) if now_ms is None else int(now_ms)
    cible = root / DATA / nom
    # 5/12/2026 — MÉMOIRE BORNÉE PAR LES ARTEFACTS. Avant : l'identité de CHAQUE ligne locale entrait dans un ensemble
    # (14,4 Go de transactions -> 12,8 Go de mémoire, 1,2 Go libres pour les collecteurs). Les lignes à ajouter ne
    # viennent que des artefacts : on retient d'abord LEURS identités (première occurrence, ordre des fichiers triés),
    # puis le ruban local est lu en flux et seules les identités qui leur correspondent sont gardées. Même choix de
    # lignes, même ordre, mêmes octets, mêmes comptes qu'avant (tests/test_fusion_lanes_memoire_bornee.py).
    fichiers, erreurs_inventaire = _enumerer_fichiers(artefacts, nom)
    stats = C.StatsCertif()
    candidates: list[tuple[Any, str, str, tuple[Any, ...] | None, tuple[Any, ...] | None]] = []
    vues: set = set()
    artefacts_lus: list[dict[str, Any]] = []
    erreurs_lecture = list(erreurs_inventaire)
    identites_candidates: set = set()
    versions_candidates: dict[tuple[Any, ...], set[tuple[Any, ...]]] = {}
    candidats_par_identite_native: dict[tuple[Any, ...], list[int]] = {}
    for fichier in fichiers:
        def consommer(ligne: str) -> None:
            for norm, decision, _raison in C.certifier_lignes(
                    [ligne], famille=famille, source=source, now_ms=maintenant, deja_vus=vues, stats=stats):
                if norm is None or decision not in (C.PASS, C.REPARE):
                    continue
                identite = C.identite(norm, famille)
                native = _cle_trade_native(norm, famille)
                version = _version_economique_trade(norm) if native is not None else None
                index = len(candidates)
                candidates.append((identite, ligne, decision, native, version))
                identites_candidates.add(identite)
                if native is not None and version is not None:
                    versions_candidates.setdefault(native, set()).add(version)
                    candidats_par_identite_native.setdefault(native, []).append(index)

        try:
            mesure = _lire_jsonl_stable(fichier, consommer)
        except (OSError, UnicodeError) as exc:
            erreurs_lecture.append({"chemin": fichier.relative_to(artefacts).as_posix(),
                                    "phase": "artifact_read", "type": type(exc).__name__, "detail": str(exc)})
            continue
        artefacts_lus.append({"chemin": fichier.relative_to(artefacts).as_posix(), **mesure})

    bilan = {"ruban": nom, "famille": famille, "statut": "OK", "fichiers_artefact": len(fichiers),
             "lues": stats.entrees, "ajoutees": 0, "doublons": stats.doublons,
             "rejetees": stats.quarantaine, "raisons_rejet": dict(sorted(stats.raisons.items())),
             "artefacts": artefacts_lus, "erreurs_lecture": erreurs_lecture,
             "conflits_identite_natif": 0}
    if erreurs_inventaire or erreurs_lecture:
        bilan["statut"] = "LECTURE_INCOMPLETE"
        return bilan
    if not fichiers:
        bilan["statut"] = "RUBAN_ABSENT"
        return bilan

    deja_au_local: set = set()
    versions_locales: dict[tuple[Any, ...], set[tuple[Any, ...]]] = {}
    try:
        signature_locale_avant = _signature_fichier(cible)
    except FileNotFoundError:
        signature_locale_avant = None
    except OSError as exc:
        bilan["statut"] = "LOCAL_ILLISIBLE"
        bilan["erreurs_lecture"].append({"chemin": nom, "phase": "local_stat", "type": type(exc).__name__,
                                         "detail": str(exc)})
        return bilan
    if candidates and signature_locale_avant is not None:
        try:
            def consommer_local(ligne: str) -> None:
                resultat = next(C.certifier_lignes([ligne], famille=famille, source=source,
                                                   now_ms=maintenant, deja_vus=set()), None)
                if resultat is None:
                    return
                norm, decision, _raison = resultat
                if norm is None or decision not in (C.PASS, C.REPARE):
                    return
                cle = C.identite(norm, famille)
                if cle in identites_candidates:
                    deja_au_local.add(cle)
                native = _cle_trade_native(norm, famille)
                if native in versions_candidates:
                    versions_locales.setdefault(native, set()).add(_version_economique_trade(norm))

            _lire_jsonl_stable(cible, consommer_local)
            signature_locale_apres = _signature_fichier(cible)
            if signature_locale_apres != signature_locale_avant:
                raise OSError("ruban local modifié pendant le contrôle")
        except (OSError, UnicodeError) as exc:
            bilan["statut"] = "LOCAL_ILLISIBLE"
            bilan["erreurs_lecture"].append({"chemin": nom, "phase": "local_read", "type": type(exc).__name__,
                                             "detail": str(exc)})
            return bilan

    signatures_versions = {
        native: versions | versions_locales.get(native, set())
        for native, versions in versions_candidates.items()
    }
    conflits = {native for native, versions in signatures_versions.items() if len(versions) > 1}
    indices_conflit = {i for native in conflits for i in candidats_par_identite_native.get(native, [])}
    if indices_conflit:
        bilan["conflits_identite_natif"] = len(conflits)
        stats.quarantaine += len(indices_conflit)
        stats._ajouter_raison("conflit_identite_natif")
        stats.raisons["conflit_identite_natif"] += len(indices_conflit) - 1
        for index in indices_conflit:
            decision = candidates[index][2]
            if decision == C.REPARE:
                stats.repares -= 1
            else:
                stats.passes -= 1

    acceptees: list[str] = []
    for index, (cle, ligne, decision, _native, _version) in enumerate(candidates):
        if index in indices_conflit:
            continue
        if cle in deja_au_local:                          # comptée comme avant : un doublon du ruban local
            stats.doublons += 1
            stats._ajouter_raison("doublon")
            if decision == C.REPARE:
                stats.repares -= 1
            else:
                stats.passes -= 1
        else:
            acceptees.append(ligne)
    try:
        signature_locale_juste_avant = _signature_fichier(cible)
    except FileNotFoundError:
        signature_locale_juste_avant = None
    except OSError as exc:
        bilan["statut"] = "LOCAL_ILLISIBLE"
        bilan["erreurs_lecture"].append({"chemin": nom, "phase": "local_pre_append", "type": type(exc).__name__,
                                         "detail": str(exc)})
        return bilan
    if signature_locale_juste_avant != signature_locale_avant:
        bilan["statut"] = "LOCAL_CHANGE_PENDANT_FUSION"
        return bilan
    if acceptees:
        cible.parent.mkdir(parents=True, exist_ok=True)
        # 26/11/2026 : ajout ATOMIQUE (le collecteur de la lane ecrit le meme ruban en meme temps ; deux ajouts
        # "a" simultanes perdent des lignes sous Windows, mesure). Memes octets : fins de ligne "\n".
        ajouter_atomique(cible, "".join(ligne + "\n" for ligne in acceptees), fins_texte=False, fsync=True)
    bilan["ajoutees"] = len(acceptees)
    bilan["doublons"] = stats.doublons
    bilan["rejetees"] = stats.quarantaine
    bilan["raisons_rejet"] = dict(sorted(stats.raisons.items()))
    if conflits and acceptees:
        bilan["statut"] = "PARTIEL"
    elif conflits:
        bilan["statut"] = "CONFLIT_IDENTITE_NATIVE"
    return bilan


def telecharger_et_fusionner(root: Path, lane: str, *, gh=_gh_reel, limite_runs: int = 3,
                             now_ms: int | None = None) -> dict[str, Any]:
    workflow, rubans = LANES[lane]
    if not gh_disponible(gh, cwd=root):
        return {"lane": lane, "statut": "gh_indisponible", "runs": 0, "rubans": [],
                "runs_demandes": [], "runs_importes": [], "runs_manquants": [], "details_runs": []}
    etat_path = _pending_path(root)
    lock = SingleWriterFileLock(etat_path.with_suffix(".lock"))
    tmp: Path | None = None
    try:
        with lock:
            try:
                etat = _load_pending_state(etat_path)
            except ValueError as exc:
                return {"lane": lane, "statut": "pending_state_invalid", "runs": 0, "rubans": [],
                        "runs_demandes": [], "runs_importes": [], "runs_manquants": [], "details_runs": [],
                        "erreur": str(exc)}

            run_ids, erreur_liste = lister_runs_detail(gh, root, workflow, limite_runs)
            if erreur_liste:
                return {"lane": lane, "statut": "run_list_failed", "runs": 0, "rubans": [],
                        "runs_demandes": [], "runs_importes": [], "runs_manquants": [], "details_runs": [],
                        "pending_runs": [e["run_id"] for e in etat["pending_by_lane"][lane]],
                        "erreur": erreur_liste}

            queue: list[dict[str, Any]] = etat["pending_by_lane"][lane]
            connus = {entry["run_id"] for entry in queue}
            termines = set(etat["completed_by_lane"][lane])
            instant = max(0, int(time.time() * 1000) if now_ms is None else int(now_ms))
            for run_id in run_ids:
                if run_id not in connus and run_id not in termines:
                    queue.append({"run_id": run_id, "workflow": workflow, "first_seen_ms": instant,
                                  "last_attempt_ms": 0, "attempt_count": 0, "last_status": "QUEUED"})
                    connus.add(run_id)
            queue.sort(key=lambda entry: int(entry["run_id"]))

            # La file est durable AVANT tout téléchargement : une interruption ne perd donc pas le run.
            try:
                _save_pending_state(etat_path, etat)
            except OSError as exc:
                return {"lane": lane, "statut": "pending_state_write_failed", "runs": 0, "rubans": [],
                        "runs_demandes": [], "runs_importes": [], "runs_manquants": [], "details_runs": [],
                        "erreur": type(exc).__name__}

            quota = max(1, int(limite_runs))
            cursor = etat["cursor_by_lane"][lane]
            index_depart = next((index for index, entry in enumerate(queue)
                                 if cursor is None or int(entry["run_id"]) > int(cursor)), 0)
            ordre_circulaire = queue[index_depart:] + queue[:index_depart]
            selection = list(ordre_circulaire[:quota])
            selection_ids = {entry["run_id"] for entry in selection}
            differes = [entry for entry in queue if entry["run_id"] not in selection_ids]
            if not selection:
                return {"lane": lane, "statut": "aucun_run", "runs": 0, "rubans": [],
                        "runs_demandes": [], "runs_importes": [], "runs_manquants": [], "details_runs": [],
                        "pending_runs": []}

            tmp = Path(tempfile.mkdtemp(prefix=f"alina_{lane}_lanes_"))
            details: list[dict[str, Any]] = []
            rubans_par_run: dict[str, list[dict[str, Any]]] = {nom: [] for nom in rubans}
            imports: list[str] = []
            manquants: list[dict[str, str]] = []
            for entree in selection:
                run_id = entree["run_id"]
                entree["attempt_count"] += 1
                entree["last_attempt_ms"] = instant
                entree["last_status"] = "IN_PROGRESS"
                etat["cursor_by_lane"][lane] = run_id
                try:
                    _save_pending_state(etat_path, etat)
                except OSError as exc:
                    manquants.append({"run_id": run_id, "motif": "PENDING_STATE_WRITE_FAILED"})
                    details.append({"run_id": run_id, "statut": "PENDING_STATE_WRITE_FAILED",
                                    "erreur": type(exc).__name__, "artefacts": [], "rubans": []})
                    break

                dossier_run = tmp / f"run-{run_id}"
                detail: dict[str, Any] = {
                    "run_id": run_id,
                    "github_run_url": f"https://github.com/Rapt0r06300/hyperliquid-smart-wallet-observer/actions/runs/{run_id}",
                    "statut": "DOWNLOAD_FAILED", "downloaded": False, "artefacts": [], "rubans": [],
                }
                try:
                    dossier_run.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    detail["statut"] = "TEMP_DIRECTORY_ERROR"
                    detail["erreur"] = f"TEMP_DIRECTORY_ERROR:{type(exc).__name__}"
                    telechargement = None
                else:
                    try:
                        telechargement = gh(["run", "download", run_id, "-D", str(dossier_run)], root)
                    except Exception as exc:
                        detail["statut"] = "DOWNLOAD_ERROR"
                        detail["erreur"] = f"DOWNLOAD_ERROR:{type(exc).__name__}"
                        telechargement = None
                if telechargement is not None and telechargement.returncode == 0:
                    detail["downloaded"] = True
                    try:
                        refus = verifier_artefacts_recus(dossier_run, run_id)
                    except Exception as exc:
                        detail["statut"] = "RECEIPT_ERROR"
                        detail["erreur"] = f"RECEIPT_ERROR:{type(exc).__name__}"
                    else:
                        if refus:
                            detail["statut"] = "RECEIPT_INVALID"
                            detail["refus_recus"] = refus
                        else:
                            try:
                                for nom in rubans:
                                    resultat = fusionner_ruban(root, dossier_run, nom, now_ms=now_ms)
                                    rubans_par_run[nom].append(resultat)
                                    detail["rubans"].append(resultat)
                                    detail["artefacts"].extend(
                                        {"ruban": nom, **artefact} for artefact in resultat.get("artefacts", [])
                                    )
                                if all(resultat["statut"] == "OK" for resultat in detail["rubans"]):
                                    detail["statut"] = "IMPORTED"
                                elif all(resultat["statut"] == "RUBAN_ABSENT" for resultat in detail["rubans"]):
                                    detail["statut"] = "RUBANS_ABSENTS"
                                else:
                                    detail["statut"] = "ARTIFACTS_INCOMPLETE"
                            except Exception as exc:
                                detail["statut"] = "IMPORT_ERROR"
                                detail["erreur"] = f"IMPORT_ERROR:{type(exc).__name__}"

                if detail["statut"] == "IMPORTED":
                    imports.append(run_id)
                    queue.remove(entree)
                    if run_id not in termines:
                        termines.add(run_id)
                        etat["completed_by_lane"][lane].append(run_id)
                        etat["completed_by_lane"][lane].sort(key=int)
                else:
                    entree["last_status"] = detail["statut"]
                    manquants.append({"run_id": run_id, "motif": detail["statut"]})
                details.append(detail)
                try:
                    _save_pending_state(etat_path, etat)
                except OSError as exc:
                    existant = next((item for item in manquants if item["run_id"] == run_id), None)
                    if existant is None:
                        manquants.append({"run_id": run_id, "motif": "PENDING_STATE_WRITE_FAILED"})
                    else:
                        existant["motif"] = "PENDING_STATE_WRITE_FAILED"
                    detail["statut"] = "PENDING_STATE_WRITE_FAILED"
                    detail["erreur"] = type(exc).__name__
                    break

            details_ids = {detail["run_id"] for detail in details}
            for entree in selection:
                if entree["run_id"] not in details_ids:
                    manquants.append({"run_id": entree["run_id"], "motif": "NOT_ATTEMPTED_STATE_WRITE"})
                    details.append({"run_id": entree["run_id"], "statut": "NOT_ATTEMPTED_STATE_WRITE",
                                    "artefacts": [], "rubans": []})
            for entree in differes:
                manquants.append({"run_id": entree["run_id"], "motif": "BUDGET_LIMIT"})
                details.append({"run_id": entree["run_id"], "statut": "NOT_ATTEMPTED_BUDGET",
                                "artefacts": [], "rubans": []})

            agreges = []
            for nom in rubans:
                lignes = rubans_par_run[nom]
                raisons: dict[str, int] = {}
                for ligne in lignes:
                    for raison, nombre in ligne.get("raisons_rejet", {}).items():
                        raisons[raison] = raisons.get(raison, 0) + nombre
                statuses = {ligne["statut"] for ligne in lignes}
                agreges.append({
                    "ruban": nom,
                    "statut": "OK" if statuses == {"OK"} else "RUBAN_ABSENT" if statuses == {"RUBAN_ABSENT"}
                             else "PARTIEL",
                    "fichiers_artefact": sum(item.get("fichiers_artefact", 0) for item in lignes),
                    "lues": sum(item.get("lues", 0) for item in lignes),
                    "ajoutees": sum(item.get("ajoutees", 0) for item in lignes),
                    "doublons": sum(item.get("doublons", 0) for item in lignes),
                    "rejetees": sum(item.get("rejetees", 0) for item in lignes),
                    "raisons_rejet": dict(sorted(raisons.items())),
                    "artefacts": [artifact for item in lignes for artifact in item.get("artefacts", [])],
                    "erreurs_lecture": [error for item in lignes for error in item.get("erreurs_lecture", [])],
                    "conflits_identite_natif": sum(item.get("conflits_identite_natif", 0) for item in lignes),
                })
            telecharges = sum(bool(detail.get("downloaded")) for detail in details)
            pending_ids = [entry["run_id"] for entry in queue]
            statut = "OK" if not pending_ids and not manquants else "PARTIEL"
            return {"lane": lane, "statut": statut, "runs": telecharges,
                    "runs_decouverts_total": len(run_ids), "rubans": agreges,
                    "runs_demandes": [entry["run_id"] for entry in selection], "runs_importes": imports,
                    "runs_manquants": manquants, "details_runs": details, "pending_runs": pending_ids}
    except WriterBusy:
        return {"lane": lane, "statut": "reprise_occupee", "runs": 0, "rubans": [],
                "runs_demandes": [], "runs_importes": [], "runs_manquants": [], "details_runs": []}
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(RACINE))
    p.add_argument("--lane", choices=(*LANES, "toutes"), default="toutes")
    p.add_argument("--runs", type=int, default=3)
    args = p.parse_args(argv)
    code_sortie = 0
    for lane in (LANES if args.lane == "toutes" else (args.lane,)):
        res = telecharger_et_fusionner(Path(args.root), lane, limite_runs=max(1, args.runs))
        if res.get("details_runs"):
            publication = {
                "schema": "alina.lane_import_report.v1", "lane": lane, "statut": res["statut"],
                "runs_decouverts_total": res.get("runs_decouverts_total", 0),
                "runs_downloades": res.get("runs", 0),
                "runs_demandes": res.get("runs_demandes", []),
                "runs_importes": res.get("runs_importes", []),
                "runs_manquants": res.get("runs_manquants", []),
                "pending_runs": res.get("pending_runs", []),
                "details_runs": [{
                    "run_id": detail["run_id"], "github_run_url": detail.get("github_run_url"),
                    "statut": detail["statut"], "downloaded": bool(detail.get("downloaded")),
                    "artefacts": detail.get("artefacts", []),
                    "rubans": [{"ruban": r["ruban"], "statut": r["statut"],
                                "ajoutees": r.get("ajoutees", 0), "rejetees": r.get("rejetees", 0),
                                "raisons_rejet": r.get("raisons_rejet", {})}
                               for r in detail.get("rubans", [])],
                } for detail in res["details_runs"]],
            }
            print("[lanes-json]" + json.dumps(publication, ensure_ascii=False,
                                               sort_keys=True, separators=(",", ":")), flush=True)
        if res["statut"] == "PARTIEL":
            code_sortie = 6
            demandes = res.get("runs_demandes", [])
            importes = res.get("runs_importes", [])
            manquants = ", ".join(f"{r['run_id']}: {r['motif']}" for r in res.get("runs_manquants", []))
            print(f"[lanes-{lane}] IMPORT PARTIEL : {len(importes)}/{len(demandes)} runs complets. "
                  f"Importes: {', '.join(importes) or 'aucun'}. "
                  f"A retenter: {manquants or 'aucun'}.", flush=True)
            continue
        if res["statut"] == "run_list_failed":
            code_sortie = 6
            en_attente = ", ".join(res.get("pending_runs", [])) or "aucun run déjà en attente"
            print(f"[lanes-{lane}] liste des runs non fiable ({res.get('erreur', 'erreur inconnue')}) ; "
                  f"aucun run déclaré importé ; reprise conservée : {en_attente}.", flush=True)
            continue
        if res["statut"] in {"pending_state_invalid", "pending_state_write_failed"}:
            code_sortie = 6
            print(f"[lanes-{lane}] reprise locale non sûre ({res.get('erreur', 'erreur inconnue')}) ; "
                  "aucun run supplémentaire traité et état conservé.", flush=True)
            continue
        if res["statut"] == "reprise_occupee":
            code_sortie = 6
            print(f"[lanes-{lane}] une autre reprise AlinaSync détient le verrou ; "
                  "ce passage n'a rien modifié.", flush=True)
            continue
        if res["statut"] != "OK":
            if res["statut"] != "aucun_run":
                code_sortie = 6
            message = ("GitHub CLI indisponible ; aucun run téléchargé, file de reprise inchangée."
                       if res["statut"] == "gh_indisponible" else f"{res['statut']} -> aucun run traité.")
            print(f"[lanes-{lane}] {message}", flush=True)
            continue
        detail = " ; ".join(f"{r['ruban']} +{r['ajoutees']} (doublons {r.get('doublons', 0)}, rejets {r.get('rejetees', 0)})"
                            for r in res["rubans"])
        print(f"[lanes-{lane}] {res['runs']} run(s) rapatrie(s) ; {detail}", flush=True)
    return code_sortie


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
