"""Collecteur natif : UN processus par place (Bybit, OKX, Gate, Bitget) — 12/12/2026.

Pourquoi : mesuré le 12/12 entre 14:30 et 14:40, le collecteur natif tenait les 4 places dans UN processus Python. Son
fil de réception (52 % d'un cœur) et son fil d'écriture (37 %) se partageaient un seul cœur à cause du verrou global de
Python : 27 % des ticks étaient jetés (2,9 millions sur 10,6), même avec le Certificateur en pause.

Ce que fait ce pilote (lancé par ``tools/collecter_native_venues.py`` quand plusieurs places sont demandées) :
* il lance un ENFANT par place (``natif_par_place.py --enfant``, même code de collecte, même dossier de ticks : chaque
  place écrit ses propres partitions ``<place>_public_ws/...``, aucun fichier partagé) ;
* il fusionne leurs pouls dans le fichier officiel ``native_venues_heartbeat.json`` (même schéma qu'avant) et SEUL il
  bat le battement « native-venues » du superviseur (le PID suivi reste le sien) ;
* une place tombée est relancée seule (attente croissante), l'arrêt suit le marqueur de session comme avant ;
* le paquet de fin (dataset v2) est construit UNE fois, quand tous les enfants ont fini ;
* aucun orphelin : sous Windows les enfants sont dans un « job » qui les tue si le pilote meurt, et chaque enfant
  surveille aussi son pilote.

Lecture seule : endpoints publics, aucune clé, aucune signature, aucun ordre.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

PLACES_REQUISES = ("bybit", "okx")
#: compteurs qui s'additionnent entre places
SOMMES = ("records_written", "queue_depth", "queue_estimated_bytes", "queue_estimated_byte_limit", "queue_drops",
          "invalid_receive_timestamp_count", "queue_oversized_drops", "writer_batch_records")
#: dictionnaires par place : chaque enfant ne remplit que la sienne, on garde la plus grande valeur par clé
MAX_PAR_CLE = ("subscribed_symbols", "initial_subscribed_symbols", "reconnects", "last_event_ms", "last_exchange_ts")
#: dictionnaires par place dont les valeurs sont elles-mêmes des dictionnaires (ou des textes) : union
UNION_PAR_CLE = ("queue_drops_by_venue", "queue_drops_by_channel", "invalid_receive_timestamp_by_venue",
                 "channel_counts")
#: valeurs communes (même registre vu par chaque enfant) : la plus grande, jamais une somme
MAX_SIMPLES = ("discovered_registry_coins", "universe_refreshes", "universe_changes", "duration_s")
ATTENTE_ARRET_S = 180.0
RELANCE_MAX_S = 60.0
DUREE_SAINE_S = 600.0          # un enfant resté vivant 10 min remet son compteur d'échecs rapprochés à zéro
INTERVALLE_POULS_S = 5.0
INTERVALLE_BATTEMENT_S = 2.0


def chemin_du_pouls(officiel: Path, place: str) -> Path:
    """``runtime/data/native_venues_heartbeat.json`` -> ``runtime/data/native_venues_heartbeat.<place>.json``."""
    officiel = Path(officiel)
    return officiel.with_name(f"{officiel.stem}.{place}{officiel.suffix}")


def commande_enfant(script: Path, racine: Path, place: str, pouls: Path, options: list[str]) -> list[str]:
    return [sys.executable, "-u", str(script), "--root", str(racine), "--venues", place, "--enfant",
            "--heartbeat", str(pouls), *options]


def lire_pouls(chemin: Path, *, pid_attendu: int | None) -> dict | None:
    """Le pouls de l'enfant VIVANT de cette place, sinon ``None`` (absent, illisible, ou laissé par un ancien PID)."""
    import json

    try:
        donnees = json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(donnees, dict) or pid_attendu is None or donnees.get("pid") != pid_attendu:
        return None
    return donnees


def _nombre(x: Any) -> float | int | None:
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _max_par_cle(dicos: list[Mapping]) -> dict:
    sortie: dict = {}
    for d in dicos:
        for k, v in (d or {}).items():
            if k not in sortie or (_nombre(v) is not None and (_nombre(sortie[k]) is None or v > sortie[k])):
                sortie[k] = v
    return sortie


def _somme_dataset(dicos: list[Mapping]) -> dict | None:
    dicos = [d for d in dicos if isinstance(d, Mapping)]
    if not dicos:
        return None
    sortie: dict = {}
    for d in dicos:
        for k, v in d.items():
            if _nombre(v) is not None:
                sortie[k] = sortie.get(k, 0) + v
            elif k not in sortie and not isinstance(v, (dict, list)):
                sortie[k] = v
    sortie["read_only"] = True
    sortie["real_execution"] = False
    return sortie


def fusionner(pouls: Mapping[str, dict | None], *, pid: int, run_id: str, maintenant: float) -> dict:
    """Un pouls officiel (schéma ``alina.native_venues_heartbeat.v1``) à partir des pouls de chaque place."""
    presents = [v for v in pouls.values() if v]
    sans_pouls = [p for p, v in pouls.items() if not v]
    etats = [str(v.get("state") or "") for v in presents]
    if any(e in ("STOPPING", "STOPPED") for e in etats):
        state = "STOPPING"
    elif sans_pouls:
        state = "STARTING"
    else:
        state = "RUNNING"
    raisons = [str(v.get("stop_reason")) for v in presents if v.get("stop_reason")]
    f: dict[str, Any] = {
        "schema_version": "alina.native_venues_heartbeat.v1",
        "pid": int(pid),
        "collection_run_id": run_id,
        # le pouls le plus ANCIEN : un enfant figé rend le tout périmé, il ne se cache pas derrière les autres
        "ts": min((float(v["ts"]) for v in presents if _nombre(v.get("ts")) is not None), default=maintenant),
        "state": state,
        "stop_reason": raisons[0] if raisons else None,
    }
    for k in SOMMES:
        f[k] = sum(_nombre(v.get(k)) or 0 for v in presents)
    for k in MAX_SIMPLES:
        valeurs = [_nombre(v.get(k)) for v in presents if _nombre(v.get(k)) is not None]
        f[k] = max(valeurs) if valeurs else 0
    intervalles = [v.get("universe_refresh_interval_s") for v in presents if v.get("universe_refresh_interval_s")]
    f["universe_refresh_interval_s"] = intervalles[0] if intervalles else None
    for k in MAX_PAR_CLE:
        f[k] = _max_par_cle([v.get(k) or {} for v in presents])
    for k in UNION_PAR_CLE:
        union: dict = {}
        for v in presents:
            union.update(v.get(k) or {})
        f[k] = dict(sorted(union.items()))
    f["writer_batch_pending"] = any(bool(v.get("writer_batch_pending")) for v in presents)
    ages = [_nombre(v.get("writer_batch_age_s")) for v in presents if _nombre(v.get("writer_batch_age_s")) is not None]
    f["writer_batch_age_s"] = max(ages) if ages else 0.0
    requises = [p for p in PLACES_REQUISES if p in pouls]
    f["required_venues"] = requises
    f["required_venues_ready"] = all(bool(pouls.get(p)) and bool(pouls[p].get("required_venues_ready"))
                                     for p in requises)
    f["coordinator_health"] = {p: v.get("coordinator_health") for p, v in pouls.items() if v}
    f["dataset"] = _somme_dataset([v.get("dataset") for v in presents])
    f["processus_par_place"] = {
        p: ({"pid": v.get("pid"), "state": v.get("state"), "ts": v.get("ts"),
             "records_written": v.get("records_written"), "queue_drops": v.get("queue_drops")}
            if v else {"pid": None, "state": "SANS_POULS"})
        for p, v in pouls.items()
    }
    f["places_sans_pouls"] = sans_pouls
    f["read_only"] = True
    f["real_execution"] = False
    return f


# ── Windows : un « job » qui tue les enfants si le pilote meurt (jamais d'orphelin) ──
def _job_tueur() -> Any:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)

        class _Base(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("Read", "Write", "Other", "ReadT", "WriteT", "OtherT")]

        class _Etendu(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _Base), ("IoInfo", _Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _Etendu()
        info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(job)
            return None
        return (k32, job)
    except Exception:  # noqa: BLE001 — sans job, la surveillance du pilote par l'enfant reste en place
        return None


def _rattacher(job: Any, proc: subprocess.Popen) -> None:
    if job is None:
        return
    k32, handle = job
    with contextlib.suppress(Exception):
        k32.AssignProcessToJobObject(handle, int(proc._handle))  # type: ignore[attr-defined]


def _fermer_job(job: Any) -> None:
    if job is not None:
        k32, handle = job
        with contextlib.suppress(Exception):
            k32.CloseHandle(handle)


def _lire_marqueur(chemin: Path, precedent: str) -> str:
    try:
        return chemin.read_text(encoding="utf-8").strip() if chemin.exists() else ""
    except OSError:
        return precedent            # fichier en cours de remplacement : on relira au tour suivant


def _arreter(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            pass


def piloter(
    *,
    racine: Path,
    places: tuple[str, ...],
    options: list[str],
    natif: Any,
    duree_s: float = 0.0,
    stale_after_ms: int = 1_500,
    script: Path | None = None,
    pas_s: float = 1.0,
    relance_min_s: float = 5.0,
) -> int:
    """Lance un enfant par place, fusionne leurs pouls, relance une place tombée, construit le paquet de fin."""
    racine = Path(racine)
    officiel = Path(natif.HEARTBEAT)
    script = Path(script) if script else Path(__file__).resolve()
    debut = time.time()
    github = str(os.getenv("GITHUB_RUN_ID") or "").strip()
    run_id = (str(os.getenv("ALINA_COLLECTION_RUN_ID") or "").strip()
              or (f"github-{github}" if github else "") or f"native-{int(debut * 1000)}")
    env = dict(os.environ, ALINA_COLLECTION_RUN_ID=run_id, ALINA_NATIF_PARENT_PID=str(os.getpid()))
    marqueur_chemin = racine / natif.MARQUEUR
    marqueur0 = _lire_marqueur(marqueur_chemin, "")
    job = _job_tueur()
    enfants: dict[str, subprocess.Popen] = {}
    lances_a: dict[str, float] = {}
    echecs: dict[str, int] = {p: 0 for p in places}
    relances: dict[str, int] = {p: 0 for p in places}
    relance_prevue: dict[str, float] = {}
    derniers: dict[str, dict | None] = {p: None for p in places}
    ecrits_battus: dict[str, tuple[int | None, int]] = {}
    arret = ""
    arret_depuis = 0.0
    dernier_pouls = 0.0
    dernier_battement = 0.0

    def lancer(place: str) -> None:
        cmd = commande_enfant(script, racine, place, chemin_du_pouls(officiel, place), options)
        proc = subprocess.Popen(cmd, cwd=str(racine), env=env)
        _rattacher(job, proc)
        enfants[place] = proc
        lances_a[place] = time.time()
        derniers[place] = None

    def relever() -> dict[str, dict | None]:
        pouls = {}
        for p in places:
            proc = enfants.get(p)
            v = lire_pouls(racine / chemin_du_pouls(officiel, p), pid_attendu=proc.pid if proc else None)
            if v is not None:
                derniers[p] = v
            pouls[p] = derniers[p]
        return pouls

    fusion: dict[str, Any] = fusionner({p: None for p in places}, pid=os.getpid(), run_id=run_id, maintenant=debut)
    try:
        for place in places:
            lancer(place)
        while True:
            time.sleep(pas_s)
            maintenant = time.time()
            if not arret and _lire_marqueur(marqueur_chemin, marqueur0) != marqueur0:
                arret, arret_depuis = "SESSION_MARKER_CHANGED", maintenant
            # une place tombée (session persistante, aucun arrêt demandé) est relancée seule, attente croissante
            for p, proc in list(enfants.items()):
                code = proc.poll()
                if code is None or arret or duree_s > 0:
                    continue
                if p not in relance_prevue:
                    if maintenant - lances_a.get(p, maintenant) >= DUREE_SAINE_S:
                        echecs[p] = 0
                    echecs[p] += 1
                    attente = min(RELANCE_MAX_S, relance_min_s * 2 ** min(echecs[p] - 1, 4))
                    relance_prevue[p] = maintenant + attente
                    print(f"[native-venues] {p} : processus arrêté (code {code}) ; relance dans {attente:.0f} s",
                          flush=True)
                elif maintenant >= relance_prevue[p]:
                    del relance_prevue[p]
                    relances[p] += 1
                    lancer(p)
            pouls = relever()
            fusion = fusionner(pouls, pid=os.getpid(), run_id=run_id, maintenant=maintenant)
            fusion["relances_par_place"] = dict(relances)
            if arret:
                fusion["state"], fusion["stop_reason"] = "STOPPING", arret
            vivants = [p for p, proc in enfants.items() if proc.poll() is None]
            if maintenant - dernier_battement >= INTERVALLE_BATTEMENT_S:
                dernier_battement = maintenant
                n_ecrites = 0
                for p, v in pouls.items():
                    if not v:
                        continue
                    pid_v, deja = ecrits_battus.get(p, (None, 0))
                    total = int(_nombre(v.get("records_written")) or 0)
                    n_ecrites += max(0, total - (deja if pid_v == v.get("pid") else 0))
                    ecrits_battus[p] = (v.get("pid"), total)
                limite = max(10_000, int(stale_after_ms) * 4)
                now_ms = int(maintenant * 1000)
                perime = any(int(fusion["last_event_ms"].get(p) or 0) > 0
                             and now_ms - int(fusion["last_event_ms"][p]) > limite for p in fusion["required_venues"])
                natif.HB.battre(
                    racine,
                    "native-venues",
                    pid=os.getpid(),
                    n_ecrites=n_ecrites,
                    dernier_exchange_ts=max([int(x or 0) for x in fusion["last_exchange_ts"].values()] or [0]) or None,
                    souscription_ack=bool(fusion["required_venues_ready"]),
                    note="Bybit+OKX native public market data",
                    metriques={
                        "gaps_critiques": int(fusion["queue_drops"]),
                        "reconnects": int(sum(int(x or 0) for x in fusion["reconnects"].values())),
                        "stale": bool(perime),
                        "processus_par_place": fusion["processus_par_place"],
                    },
                )
            if maintenant - dernier_pouls >= INTERVALLE_POULS_S and natif._atomic_json(racine / officiel, fusion):
                dernier_pouls = maintenant
            if (arret or duree_s > 0) and not vivants:
                break
            if arret and maintenant - arret_depuis > ATTENTE_ARRET_S:
                break
            if duree_s > 0 and maintenant - debut > duree_s + ATTENTE_ARRET_S:
                break
    finally:
        for proc in enfants.values():
            _arreter(proc)
        _fermer_job(job)
    pouls = relever()
    final = fusionner(pouls, pid=os.getpid(), run_id=run_id, maintenant=time.time())
    final["relances_par_place"] = dict(relances)
    final["state"] = "STOPPED"
    final["stop_reason"] = arret or final.get("stop_reason")
    final["duration_s"] = round(time.time() - debut, 3)
    final["ts"] = time.time()
    final["writer_batch_pending"] = False
    final["writer_batch_records"] = 0
    final["writer_batch_age_s"] = 0.0
    comptes: dict[str, int] = {}
    erreurs: dict[str, str] = {}
    for v in (x for x in pouls.values() if x):
        for k, n in (v.get("funding_history_counts") or {}).items():
            comptes[k] = comptes.get(k, 0) + int(_nombre(n) or 0)
        for k, e in (v.get("funding_history_errors") or {}).items():
            if e:
                erreurs[k] = e
    final["funding_history_counts"] = {"bybit": 0, "okx": 0, **comptes}
    final["funding_history_errors"] = {"bybit": "", "okx": "", **erreurs}
    final["dataset_v2_bundle"] = natif.construire_paquet(
        racine, collection_queue_drops=int(final["queue_drops"]), collection_run_id=run_id)
    natif._atomic_json(racine / officiel, final)
    return 0


def _surveiller_le_pilote() -> None:
    """Enfant : s'arrête si son pilote disparaît (filet en plus du job Windows ; jamais d'orphelin)."""
    try:
        pid = int(os.environ.get("ALINA_NATIF_PARENT_PID") or 0)
        import psutil

        pilote = psutil.Process(pid) if pid > 0 else None
        naissance = pilote.create_time() if pilote else None
    except Exception:  # noqa: BLE001
        return
    if pilote is None:
        return

    def veiller() -> None:
        while True:
            time.sleep(2.0)
            try:
                vivant = pilote.is_running() and pilote.create_time() == naissance
            except Exception:  # noqa: BLE001
                vivant = False
            if not vivant:
                os._exit(3)

    threading.Thread(target=veiller, name="surveille-pilote", daemon=True).start()


if __name__ == "__main__":
    _RACINE = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(_RACINE / "src"))
    sys.path.insert(0, str(_RACINE / "tools"))
    _surveiller_le_pilote()
    import collecter_native_venues as _natif

    raise SystemExit(_natif.main(sys.argv[1:]))
