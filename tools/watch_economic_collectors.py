"""Low-priority local watchdog for the bounded paper-data campaign."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.ops.bounded_collection import (  # noqa: E402
    LEASE_RELPATH,
    STATE_RELPATH,
    ensure_bounded_collectors,
    renew_bounded_collection_lease,
)
from hl_observer.ops.collector_heartbeat import (  # noqa: E402
    collector_heartbeat_health,
    stale_collector_heartbeats,
)
from hl_observer.backtesting.copy_vault_protocol import (  # noqa: E402
    CHECKPOINT_COLLECTOR_PROTOCOL,
    UNBOUND_L2_SOURCE_PROTOCOL,
)
try:
    import collecteurs_balayage as _balayage  # noqa: E402
except ImportError:  # importe comme `tools.watch_economic_collectors`
    from tools import collecteurs_balayage as _balayage  # noqa: E402

lister_processus_projet = _balayage.lister_processus_projet
pids_collecteurs_a_tuer = _balayage.pids_collecteurs_a_tuer

DEFAULT_NAMES = (
    "allmids-collector",
    "bbo-collector",
    "carnet-collector",
    "venues-collector",
    "marks-collector",
    "liq-collector",
    "overshoot-collector",
    "vault-collector",
    "scorer-vaults",
    "backfill-fills",
    "backfill-candles-vaults",
    "userfills-live",
    "copy-vault-checkpoints",  # sole bound REFERENCE/ENTRY/EXIT writer for causal proof
    "native-venues",
    "lab-microstructure",
    "l2-leaders",
    # 12/11 — AJOUTS K1 / S1.3. ATTENTION : cette liste est la SEULE qui compte pour le lanceur de
    # 6 jours. `CV_PROFILE=copy-vault` du .cmd n'est qu'un libelle d'affichage : il n'existe aucun
    # profil « copy-vault » dans le registre (all/core/harvest/maintenance/research), et le profil
    # n'est jamais transmis au superviseur. Ajouter un collecteur au REGISTRE et au profil harvest
    # ne suffit donc PAS a le faire tourner ici — il faut aussi l'ajouter ci-dessous, sinon il reste
    # silencieusement a l'arret pendant toute la campagne.
    "userfills-poll",      # fills REST : passe de 8 a ~120 leaders (casse le cap WS de 10/IP)
    "contexte-leaders",    # ordres en attente des leaders : l'INTENTION, pas seulement le resultat
    # La certification du coffre est une action manuelle hors de la boucle des collecteurs.
    "controle-qualite",    # signale les derives de la campagne (vivant/mort, fraicheur, disque)
)
try:
    import collecteurs_exploitation as _exploitation  # noqa: E402
except ImportError:  # importe comme `tools.watch_economic_collectors`
    from tools import collecteurs_exploitation as _exploitation  # noqa: E402

_WATCHDOG_LOG_MAX_BYTES = 2 * 1024 * 1024
_WATCHDOG_LOG_BACKUPS = 3


def _idle_priority() -> None:
    if os.name == "nt":
        ctypes.windll.kernel32.SetPriorityClass(  # type: ignore[attr-defined]
            ctypes.windll.kernel32.GetCurrentProcess(), 0x40
        )


def _requested_names(root: Path) -> list[str]:
    try:
        state = json.loads((root / STATE_RELPATH).read_text(encoding="utf-8"))
        requested = [str(name) for name in state.get("requested") or () if name]
    except (OSError, TypeError, ValueError):
        requested = []
    return _copy_vault_required_names(requested or DEFAULT_NAMES)


def _copy_vault_required_names(names: Sequence[str]) -> list[str]:
    """Keep the causal checkpoint writer with every live Copy-Vault fill source."""
    selected = list(dict.fromkeys(str(name) for name in names if name))
    if "userfills-live" in selected and "copy-vault-checkpoints" not in selected:
        selected.append("copy-vault-checkpoints")
    return selected


def _checkpoint_evidence_health(
    root: Path, active: Mapping[str, Any], *, now_ms: int
) -> dict[str, Any]:
    """Expose proof gaps separately from process and protocol liveness."""
    expected_pid = active.get("copy-vault-checkpoints")
    if type(expected_pid) is not int:
        return {"status": "MISSING", "reported_gaps": None}
    path = root / "runtime/research_lab/heartbeats/copy-vault-checkpoints.json"
    try:
        heartbeat = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return {"status": "HEARTBEAT_UNAVAILABLE", "reported_gaps": None}
    if not isinstance(heartbeat, Mapping):
        return {"status": "HEARTBEAT_INVALID", "reported_gaps": None}
    ts_ms = heartbeat.get("ts_ms")
    if (
        heartbeat.get("pid") != expected_pid
        or heartbeat.get("protocol") != CHECKPOINT_COLLECTOR_PROTOCOL
        or type(ts_ms) is not int
        or not 0 <= now_ms - ts_ms <= 120_000
    ):
        return {"status": "HEARTBEAT_UNVERIFIED", "reported_gaps": None}
    metrics = heartbeat.get("metriques")
    gaps = metrics.get("gaps_critiques") if isinstance(metrics, Mapping) else None
    coverage_status = (
        metrics.get("coverage_receipt_status") if isinstance(metrics, Mapping) else None
    )
    if coverage_status is not None and coverage_status not in {"PROVEN", "UNMEASURABLE"}:
        return {"status": "HEARTBEAT_INVALID", "reported_gaps": None}
    if type(gaps) is not int or gaps < 0:
        status = "EVIDENCE_UNMEASURABLE" if coverage_status == "UNMEASURABLE" else "GAP_COUNT_UNVERIFIED"
        return {"status": status, "reported_gaps": None}
    if coverage_status == "PROVEN" and gaps != 0:
        return {"status": "HEARTBEAT_INCONSISTENT", "reported_gaps": None}
    if coverage_status == "UNMEASURABLE" and gaps == 0:
        return {"status": "EVIDENCE_UNMEASURABLE", "reported_gaps": None}
    return {
        "status": "GAPS_REPORTED" if gaps else "NO_REPORTED_GAP",
        "reported_gaps": gaps,
    }


def detail_des_trous(root: Path) -> dict[str, Any] | None:
    """La NATURE des trous causaux, lue dans le battement (22/11/2026 : « 850 trous » ne disait ni
    ce qu'ils etaient ni leur age). Battement absent ou illisible -> None."""
    try:
        heartbeat = json.loads(
            (root / "runtime/research_lab/heartbeats/copy-vault-checkpoints.json").read_text(encoding="utf-8"))
        metrics = heartbeat["metriques"]
    except (OSError, TypeError, ValueError, KeyError):
        return None
    if not isinstance(metrics, Mapping):
        return None
    cles_detail = (
        "checkpoint_expirations",
        "checkpoint_queue_rejections",
        "input_rotations",
        "reconnect_backfill_blocked",
        "invalid_rejected",
        "writer_outages",
        "coverage_receipt_status",
        "coverage_receipt_reason",
        "gap_journal_status",
        "gap_journal_reason",
        "stale",
    )
    return {clef: metrics[clef] for clef in cles_detail if clef in metrics}


_TROUS_AU_DEPART: dict[str, int] = {}


def trous_depuis_le_depart(bail: str, trous: Any) -> int | None:
    """Trous causaux apparus depuis le premier relevé du watchdog pour ce bail.

    Le compteur du battement est CUMULE et survit aux redemarrages : il ne permet donc pas
    d'affirmer un delta depuis le début de la campagne. Le delta mémorisé ici commence au
    démarrage de ce processus de suivi (ou à sa première lecture du bail).
    Compteur illisible -> None ; un compteur qui RECULE (remise a zero) repart de sa nouvelle base."""
    if type(trous) is not int or trous < 0:
        return None
    depart = _TROUS_AU_DEPART.get(bail)
    if depart is None or trous < depart:
        _TROUS_AU_DEPART[bail] = depart = trous
    return trous - depart


def _append_log(root: Path, payload: dict[str, Any]) -> None:
    path = root / "runtime" / "logs" / "economic-collector-watchdog.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
    line_bytes = len(line.encode("utf-8"))
    if path.exists() and path.stat().st_size + line_bytes > _WATCHDOG_LOG_MAX_BYTES:
        try:
            for index in range(_WATCHDOG_LOG_BACKUPS, 0, -1):
                source = path if index == 1 else path.with_name(f"{path.name}.{index - 1}")
                target = path.with_name(f"{path.name}.{index}")
                if source.exists():
                    source.replace(target)
        except OSError:
            # The next pass retries rotation; transient Windows file locks must
            # not terminate the lease-renewing collector supervisor.
            pass
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)


def _format_size(n: int) -> str:
    if n < 1024:
        return f"{n} o"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} Ko"
    if n < 1024 * 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} Mo"
    return f"{n / 1024 / 1024 / 1024:.2f} Go"


def _count_jsonl_lines(path: Path) -> int:
    try:
        with path.open("rb") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


_DATA_SOURCES: tuple[tuple[str, str, str], ...] = (
    ("Prix AllMids", "runtime/data/allmids_*.jsonl", "continu"),
    ("BBO L1", "runtime/data/bbo_tape*.jsonl", "continu"),
    ("BBO shards", "runtime/data/bbo_shards/*.gz", "continu"),
    ("Carnet L2", "runtime/data/carnet_*.jsonl", "batch 30s"),
    ("Marks", "runtime/data/marks_*.jsonl", "batch 30s"),
    ("UserFills", "runtime/data/userfills_*.jsonl", "continu"),
    ("Liquidations", "runtime/data/liq_*.jsonl", "batch 5m"),
    ("Overshoots", "runtime/data/overshoots_*.jsonl", "batch 10s"),
    ("Vaults", "runtime/data/vault_*.jsonl", "batch 5m"),
    ("Scorer vaults", "runtime/data/scorer_*.jsonl", "batch 10m"),
    ("Venues multi", "runtime/data/venues_*.jsonl", "batch 60s"),
    ("OI/Funding", "runtime/data/asset_ctx_*.jsonl", "batch 15s"),
    ("Microstructure", "runtime/research_lab/micro_*.jsonl", "continu"),
    ("Native venues", "runtime/data/native_*.jsonl", "continu"),
    ("Backfill fills", "runtime/data/backfill_fills_*.jsonl", "batch 4h"),
    ("Backfill candles", "runtime/data/backfill_candles_*.jsonl", "batch 4h"),
)

# Remembers the previous pass totals so the panel can show live growth deltas,
# which is what makes the display visibly "move" between passes.
_PANNEAU_ETAT: dict[str, float] = {}


def _panneau_recolte(root: Path) -> None:
    sep = "  +------------------+----------+------------+------------+-----------------+"
    horodatage = time.strftime("%H:%M:%S")
    now = time.monotonic()
    prev_ts = _PANNEAU_ETAT.get("ts")
    dt = (now - prev_ts) if isinstance(prev_ts, float) and now > prev_ts else None

    def _delta_cell(label: str, size: int) -> str:
        key = f"src:{label}"
        prev = _PANNEAU_ETAT.get(key)
        _PANNEAU_ETAT[key] = float(size)
        if prev is None:
            return "-"
        diff = size - prev
        if diff == 0:
            # A continuous source stuck at 0 is the signal of a stalled feed.
            return "0"
        signe = "+" if diff > 0 else "-"
        return f"{signe}{_format_size(abs(diff))}"

    print("\n" + sep, flush=True)
    print(f"  |      PANNEAU DE RECOLTE -- DONNEES COLLECTEES  {horodatage}        |", flush=True)
    print(sep, flush=True)
    print("  | Source           | Fichiers | Taille     | Delta/passe| Cadence         |", flush=True)
    print(sep, flush=True)
    import glob as glob_mod
    total_files = 0
    total_bytes = 0
    for label, pattern, cadence in _DATA_SOURCES:
        full_pattern = str(root / pattern)
        matches = glob_mod.glob(full_pattern)
        n_files = len(matches)
        size = sum(Path(m).stat().st_size for m in matches if Path(m).is_file())
        total_files += n_files
        total_bytes += size
        if n_files > 0:
            print(
                f"  | {label:<16s} | {n_files:>8d} | {_format_size(size):>10s} | {_delta_cell(label, size):>10s} | {cadence:<15s} |",
                flush=True,
            )
    print(sep, flush=True)
    # Total growth delta + throughput rate, so the operator sees at a glance
    # that collection is live and progressing — not a frozen snapshot.
    prev = _PANNEAU_ETAT.get("total_bytes")
    if prev is None:
        delta_txt = "1er releve"
    else:
        diff = total_bytes - prev
        signe = "+" if diff >= 0 else "-"
        rate = f" ({_format_size(abs(diff) / dt)}/s)" if dt else ""
        delta_txt = f"{signe}{_format_size(abs(diff))} depuis la passe{rate}"
    _PANNEAU_ETAT["total_bytes"] = float(total_bytes)
    _PANNEAU_ETAT["ts"] = now
    print(
        f"  | TOTAL            | {total_files:>8d} | {_format_size(total_bytes):>10s} | {'':>10s} |                 |",
        flush=True,
    )
    print(sep, flush=True)
    print(f"  Croissance : {delta_txt}", flush=True)
    # Fills leaders captes EN DIRECT : c'est le signal qui alimente les
    # backtests copy-vault (le marche ci-dessus n'est que le contexte).
    fills_path = root / "runtime" / "data" / "vault_fills_live.jsonl"
    try:
        with fills_path.open("rb") as handle:
            fills_total = sum(1 for _ in handle)
    except OSError:
        fills_total = 0
    prev_fills = _PANNEAU_ETAT.get("fills_live")
    _PANNEAU_ETAT["fills_live"] = float(fills_total)
    if prev_fills is None:
        fills_delta = ""
    else:
        diff = fills_total - int(prev_fills)
        fills_delta = f"  (+{diff} cette passe)" if diff else "  (aucun nouveau)"
    print(f"  Fills leaders (live) : {fills_total}{fills_delta}", flush=True)


#: 11/12/2026 — au-delà, la dernière ligne d'un journal ne décrit plus le collecteur vivant (les lanceurs
#: écrivent un battement toutes les ~30 s) : elle s'affiche avec sa date, jamais comme l'état du moment.
JOURNAL_MUET_APRES_S = 300.0


def _last_collector_log_line(root: Path, name: str, *, max_bytes: int = 8_192) -> str:
    path = root / "runtime" / "logs" / f"economic-{name}.log"
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            lines = handle.read().decode("utf-8", errors="replace").splitlines()
        modifie_s = path.stat().st_mtime
    except OSError:
        return "journal absent ou illisible"
    if not lines:
        return "journal vide"
    ligne = lines[-1].strip()[-240:] or "dernière ligne vide"
    if time.time() - modifie_s > JOURNAL_MUET_APRES_S:
        # 11/12/2026 — l'écran montrait « userfills-poll — COLLECTOR_LEASE_UNREADABLE » pour un relevé vivant
        # et sain : ce journal était muet depuis le 8/12 (le relevé écrit dans poll-leaders.log).
        date = time.strftime("%d/%m %H:%M", time.localtime(modifie_s))
        return f"[journal muet depuis le {date}] {ligne}"
    return ligne


def run_watchdog(
    root: Path,
    *,
    interval_s: float,
    duration_s: float,
    lease_duration_s: float | None = None,
    requested_names: Sequence[str] | None = None,
    ensure_fn: Callable[..., dict[str, Any]] = ensure_bounded_collectors,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
    max_passes: int | None = None,
) -> int:
    _start_mono = monotonic_fn()
    deadline = _start_mono + max(0.0, float(duration_s))
    passes = 0
    while True:
        now = monotonic_fn()
        if now >= deadline:
            break
        names = _copy_vault_required_names(
            list(dict.fromkeys(str(name) for name in requested_names if name))
            if requested_names is not None
            else _requested_names(root)
        )
        try:
            result = ensure_fn(
                root,
                names,
                duration_s=float(lease_duration_s or duration_s),
                startup_wait_s=5.0,
            )
            lease_id = str((result.get("lease") or {}).get("lease_id") or "")
            renewal = (
                renew_bounded_collection_lease(
                    root,
                    lease_id,
                    duration_s=float(lease_duration_s or duration_s),
                )
                if lease_id
                else {"renewed": False, "reason": "LEASE_ID_MISSING"}
            )
            active_map = result.get("actifs")
            if not isinstance(active_map, Mapping):
                # The first start result reports verified wrappers under `pids`;
                # subsequent inspections expose the same inventory as `actifs`.
                active_map = result.get("pids")
            if not isinstance(active_map, Mapping):
                active_map = {}
            active = sorted(str(name) for name in active_map)
            missing = list(result.get("manquants") or ())
            missing.extend(name for name in names if name not in active and name not in missing)
            protocols = result.get("protocols") or {}
            fills_protocol = str(protocols.get("userfills-live") or "")
            checkpoint_protocol = str(protocols.get("copy-vault-checkpoints") or "")
            protocol_status = (
                "OK"
                if "userfills-live" in active
                and "copy-vault-checkpoints" in active
                and fills_protocol == UNBOUND_L2_SOURCE_PROTOCOL
                and checkpoint_protocol == CHECKPOINT_COLLECTOR_PROTOCOL
                else "ATTENTE HEARTBEATS"
                if not fills_protocol and not checkpoint_protocol
                else "À CORRIGER"
                if fills_protocol not in {"", UNBOUND_L2_SOURCE_PROTOCOL}
                or checkpoint_protocol not in {"", CHECKPOINT_COLLECTOR_PROTOCOL}
                else "EN COURS"
            )
            workers_ready = (
                not missing
                and set(names).issubset(active_map)
                and renewal.get("renewed")
            )
            status = (
                "DEGRADED"
                if not workers_ready or protocol_status == "À CORRIGER"
                else "ACTIVE"
                if protocol_status == "OK"
                else "STARTING"
                if protocol_status in {"ATTENTE HEARTBEATS", "EN COURS"}
                else "DEGRADED"
            )
            stream_heartbeats = collector_heartbeat_health(
                root, active_map.keys(), now_s=time.time(),
            )
            stale_streams = stale_collector_heartbeats(stream_heartbeats)
            # Process/lease liveness is not data-stream liveness. Once the
            # causal protocol is ready, a missing or frozen registered data
            # heartbeat must make the overall collector state visibly degraded.
            if status == "ACTIVE" and stale_streams:
                status = "DEGRADED"
            evidence_health = _checkpoint_evidence_health(
                root, active_map, now_ms=int(time.time() * 1000)
            )
            record = {
                "ts_ms": int(time.time() * 1000),
                "status": status,
                "requested": names,
                "active": active,
                "missing": missing,
                "lease_id": lease_id or None,
                "lease_renewal": renewal.get("reason"),
                "causal_protocol_status": protocol_status,
                "causal_evidence_status": evidence_health["status"],
                "causal_evidence_reported_gaps": evidence_health["reported_gaps"],
                "causal_evidence_gaps_since_start": trous_depuis_le_depart(
                    str(lease_id or ""), evidence_health["reported_gaps"]),
                "causal_evidence_detail": detail_des_trous(root),
                "stream_heartbeats": stream_heartbeats,
                "observed_protocols": {
                    "userfills-live": fills_protocol or None,
                    "copy-vault-checkpoints": checkpoint_protocol or None,
                },
                "paper_read_only": result.get("paper_read_only") is True,
                "real_execution": False,
            }
            # RAM et CPU par collecteur (22/11/2026) : sans eux, impossible de dire ce que la collecte
            # coute a la machine. Mesure, jamais fatale ; `None` = non mesure, pas zero.
            record["ressources"] = _exploitation.ressources_par_collecteur(active_map)
            record["ressources_total"] = _exploitation.total_ressources(record["ressources"])
            from progress_display import _format_duration
            elapsed_s = now - _start_mono
            print(
                "\n[COLLECTE] %s | %d/%d actifs | passe #%d | depuis %s"
                % (
                    status,
                    len(active),
                    len(names),
                    passes + 1,
                    _format_duration(elapsed_s),
                ),
                flush=True,
            )
            if stream_heartbeats:
                frais = sum(
                    row.get("status") == "FRESH"
                    for row in stream_heartbeats.values()
                )
                suffixe = (
                    " | heartbeat non frais: " + ", ".join(stale_streams)
                    if stale_streams else ""
                )
                print(
                    "  [FLUX] %d/%d heartbeats de données frais%s"
                    % (frais, len(stream_heartbeats), suffixe),
                    flush=True,
                )
            if evidence_health["status"] == "GAPS_REPORTED":
                print(
                    "  [PREUVE COPY-VAULT] %d gaps signales; collector actif ne vaut pas preuve SAFE"
                    % evidence_health["reported_gaps"],
                    flush=True,
                )
            if missing:
                print(
                    "  MANQUANTS: %s" % ", ".join(missing),
                    flush=True,
                )
            for name in names:
                pid = active_map.get(name)
                marker = "OK" if pid is not None else "!!"
                pid_str = f"PID {pid}" if pid is not None else "ABSENT"
                print(
                    "  [%s] %-25s %s" % (marker, name, pid_str),
                    flush=True,
                )
                # Live visibility: show each active worker's latest log line so
                # the operator sees what every collector is actually doing.
                if pid is not None:
                    print(
                        "  [WORKER] %s — PID %s — %s"
                        % (name, pid, _last_collector_log_line(root, name)),
                        flush=True,
                    )
            _panneau_recolte(root)
            if protocol_status == "À CORRIGER":
                print(
                    "[PROTOCOLE] userfills=%s; checkpoints=%s; aucune preuve causale ne doit être admise tant que les deux protocoles attendus ne sont pas actifs"
                    % (fills_protocol or "absent", checkpoint_protocol or "absent"),
                    flush=True,
                )
            if not renewal.get("renewed"):
                print(
                    "[BAIL] renouvellement non confirmé (%s); le superviseur réessaiera au prochain cycle"
                    % renewal.get("reason"),
                    flush=True,
                )
        except Exception as exc:  # noqa: BLE001 - watchdog must survive a transient failure
            record = {
                "ts_ms": int(time.time() * 1000),
                "status": "WATCH_PASS_ERROR",
                "requested": names,
                "error": f"{type(exc).__name__}: {exc}",
                "paper_read_only": True,
                "real_execution": False,
            }
            print(
                "[COLLECTE COPY-VAULT] ERREUR %s; nouvelle tentative au prochain cycle; voir runtime/logs/economic-collector-watchdog.jsonl"
                % type(exc).__name__,
                flush=True,
            )
        _append_log(root, record)
        passes += 1
        if max_passes is not None and passes >= int(max_passes):
            break
        remaining = deadline - now
        if remaining <= 0:
            break
        sleep_fn(min(max(1.0, float(interval_s)), remaining))
    return 0


# Exposé au niveau module pour que les tests puissent forcer le chemin Windows
# (taskkill/tasklist) de façon déterministe quel que soit l'OS d'exécution.
_IS_WINDOWS = os.name == "nt"


def _pids_campagne(root: Path) -> dict[str, int]:
    """Lire les PID des collecteurs de la campagne persistée (vide si absent)."""
    chemin = root / STATE_RELPATH
    try:
        donnees = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    pids = donnees.get("pids") if isinstance(donnees, Mapping) else None
    if not isinstance(pids, Mapping):
        return {}
    resultat: dict[str, int] = {}
    for nom, pid in pids.items():
        try:
            resultat[str(nom)] = int(pid)
        except (TypeError, ValueError):
            continue
    return resultat


def _est_process_python(pid: int, runner: Callable[..., Any]) -> bool:
    """Vrai si le PID est vivant ET porté par un interpréteur python.

    Garde-fou anti-recyclage : Windows réattribue les PID, donc on ne tue jamais
    un PID sans avoir confirmé qu'il s'agit bien d'un de nos python.
    """
    if pid <= 0:
        return False
    if not _IS_WINDOWS:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    try:
        done = runner(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    sortie = (getattr(done, "stdout", "") or "").lower()
    return "python" in sortie or "py.exe" in sortie


def arreter_campagne_immediatement(
    root: Path,
    *,
    runner: Callable[..., Any] = subprocess.run,
    verbose: bool = True,
    lister: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Arrêt IMMÉDIAT et sûr de la campagne de collecte (sans attendre le bail).

    - invalide le bail (tout survivant s'arrête à son prochain sondage, en secondes) ;
    - tue chaque PID worker APRÈS avoir vérifié que c'est bien un python (jamais à
      l'aveugle). Lecture seule vis-à-vis du marché : on n'arrête que nos process.
    """
    root = Path(root)
    bail = root / LEASE_RELPATH
    bail_supprime = False
    try:
        if bail.exists():
            bail.unlink()
            bail_supprime = True
    except OSError:
        bail_supprime = False
    tues: list[int] = []
    ignores: list[int] = []
    for _nom, pid in sorted(_pids_campagne(root).items()):
        if not _est_process_python(pid, runner):
            ignores.append(pid)
            continue
        try:
            if _IS_WINDOWS:
                runner(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            else:
                os.kill(pid, signal.SIGTERM)
            tues.append(pid)
        except OSError:
            ignores.append(pid)
    _exploitation.ecarter_verrou_perime(root)   # un verrou au nom d'un PID mort ne doit pas survivre
    if verbose:
        print(
            f"[ARRÊT] Campagne stoppée immédiatement : {len(tues)} collecteur(s) arrêté(s), "
            f"bail {'invalidé' if bail_supprime else 'déjà absent'}.",
            flush=True,
        )
    # BALAYAGE DE SECOURS (21/11/2026). La liste de PID ci-dessus vient de l'etat de
    # campagne, ECRIT AU DEMARRAGE : un ouvrier relance plus tard n'y figure pas, et
    # n'etait alors arrete par personne. Mesure du jour : 20 PID listes pour ~30
    # ouvriers `run_bounded_collector.py` vivants. On balaye donc les lignes de
    # commande, comme le fait l'ecran temps reel, avec le MEME selecteur partage.
    # Ici on tue sans repasser par `_est_process_python` : la selection repose deja
    # sur la ligne de commande (preuve plus forte qu'un nom d'image) et doit pouvoir
    # arreter les shells `cmd.exe` `_run_*.cmd`, qui ne sont pas des python.
    tues_balayage: list[int] = []
    try:
        processus = (lister or lister_processus_projet)()
    except (OSError, subprocess.SubprocessError):
        processus = []
    deja = set(tues) | set(ignores)
    for pid in pids_collecteurs_a_tuer(processus, self_pid=os.getpid(), racine=root):
        if pid in deja:
            continue
        try:
            if _IS_WINDOWS:
                runner(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, text=True, check=False)
            else:
                os.kill(pid, signal.SIGTERM)
            tues_balayage.append(pid)
        except OSError:
            ignores.append(pid)
    if verbose and tues_balayage:
        print(
            f"[ARRET] Balayage de secours : {len(tues_balayage)} collecteur(s) absent(s) "
            f"de l'etat de campagne ont ete arretes ({tues_balayage}).",
            flush=True,
        )
    return {
        "tues": tues,
        "ignores": ignores,
        "bail_supprime": bail_supprime,
        "tues_balayage": tues_balayage,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument(
        "--profile",
        choices=("resume", "copy-vault", "copy-vault-seul"),
        default="resume",
        help="resume the saved request or force the complete Copy-Vault collector set",
    )
    parser.add_argument("--interval-s", type=float, default=30.0)
    parser.add_argument("--duration-s", type=float, default=7 * 24 * 60 * 60)
    parser.add_argument(
        "--lease-duration-s",
        type=float,
        help="collector lease TTL renewed while this watchdog runs; bounded to seven days",
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="arrêt propre et immédiat de la campagne (invalide le bail, stoppe les workers), puis sortie",
    )
    args = parser.parse_args(argv)
    if args.stop:
        arreter_campagne_immediatement(Path(args.root).resolve())
        return 0
    _idle_priority()
    requested_names = (list(DEFAULT_NAMES) if args.profile == "copy-vault"
                       else list(_exploitation.noms_copy_vault_seul()) if args.profile == "copy-vault-seul"
                       else None)
    try:
        return run_watchdog(
            Path(args.root).resolve(),
            interval_s=args.interval_s,
            duration_s=args.duration_s,
            lease_duration_s=args.lease_duration_s,
            requested_names=requested_names,
        )
    except KeyboardInterrupt:
        recu = arreter_campagne_immediatement(Path(args.root).resolve())
        print(
            "\n[ARRÊT] Ctrl+C reçu — arrêt immédiat de {} collecteur(s). "
            "Le bail est invalidé; aucun survivant à attendre.".format(len(recu["tues"])),
            flush=True,
        )
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
