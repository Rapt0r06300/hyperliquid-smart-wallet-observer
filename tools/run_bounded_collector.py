"""Run one read-only collector under an expiring campaign lease.

This is deliberately separate from ``boucle_collecteur.cmd``: the latter is
owned by the visible launcher session.  This runner is used only by explicit
economic evidence campaigns and terminates persistent workers when their lease
expires or is replaced.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hl_observer.ops.collector_lease import validate_lease  # noqa: E402
from hl_observer.ops.collector_heartbeat import (  # noqa: E402
    collector_heartbeat_health,
)

_LOG_MAX_BYTES = 4 * 1024 * 1024
_LOG_BACKUPS = 3
_HEARTBEAT_INTERVAL_S = 30.0
_RESTART_BACKOFF_INITIAL_S = 1.0
_RESTART_BACKOFF_MAX_S = 60.0


class _RotatingLog:
    """Thread-safe bounded byte log shared by the child-output pump and runner."""

    def __init__(
        self, path: Path, *, max_bytes: int = _LOG_MAX_BYTES,
        backup_count: int = _LOG_BACKUPS,
    ) -> None:
        if max_bytes <= 0 or backup_count < 0:
            raise ValueError("invalid bounded log limits")
        self.path = path
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self._lock = threading.Lock()
        self._size = 0
        self._handle = path.open("wb")

    def _backup_path(self, index: int) -> Path:
        return self.path.with_name(f"{self.path.name}.{index}")

    def _rotate(self) -> None:
        self._handle.close()
        try:
            for index in range(self.backup_count, 0, -1):
                source = self.path if index == 1 else self._backup_path(index - 1)
                target = self._backup_path(index)
                if not source.exists():
                    continue
                source.replace(target)
        except OSError:
            # Keep collection running if antivirus/indexing temporarily blocks a
            # rotation. The pump still drains the child even if logging fails.
            self._handle = self.path.open("ab")
            self._size = self.path.stat().st_size if self.path.exists() else 0
            return
        else:
            self._handle = self.path.open("wb")
            self._size = 0

    def write(self, payload: bytes) -> None:
        if not payload:
            return
        with self._lock:
            if self._size and self._size + len(payload) > self.max_bytes:
                self._rotate()
            self._handle.write(payload)
            self._handle.flush()
            self._size += len(payload)

    def write_text(self, message: str) -> None:
        self.write(message.encode("utf-8", errors="replace"))

    def close(self) -> None:
        with self._lock:
            self._handle.close()

    def __enter__(self) -> _RotatingLog:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _pump_child_output(stream: Any, output: _RotatingLog) -> None:
    try:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                return
            try:
                output.write(chunk)
            except (OSError, ValueError):
                # Continue draining stdout so a full pipe cannot stall a worker.
                continue
    except (OSError, ValueError):
        return
    finally:
        stream.close()


def _stop_child(child: subprocess.Popen[bytes], *, grace_s: float = 5.0) -> None:
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=grace_s)
        return
    except subprocess.TimeoutExpired:
        pass
    child.kill()
    child.wait(timeout=grace_s)


GENERATIONS_PRECEDENTES = 3


def decaler_les_generations(log: Path, garder: int = GENERATIONS_PRECEDENTES) -> None:
    """`.prev` -> `.prev2` -> `.prev3` avant d'ecrire le nouveau `.prev`. Avant le 22/11/2026 une seule
    generation etait gardee : le journal de l'avant-dernier demarrage disparaissait a chaque relance,
    c'est-a-dire exactement quand on en a besoin pour comprendre une panne a repetition."""
    def nom(i: int) -> Path:
        return log.with_suffix(log.suffix + (".prev" if i == 1 else f".prev{i}"))

    for i in range(max(1, int(garder)) - 1, 0, -1):
        try:
            if nom(i).is_file():
                os.replace(nom(i), nom(i + 1))
        except OSError:
            continue


def attendre_sous_bail(secondes: float, *, valide, dormir=time.sleep, horloge=time.monotonic) -> str | None:
    """Attend `secondes` en reverifiant le bail chaque seconde. Rend None si l'attente s'est
    ecoulee, sinon le MOTIF d'invalidite du bail (l'appelant s'arrete alors proprement)."""
    echeance = horloge() + max(0.0, float(secondes))
    while horloge() < echeance:
        ok, motif = valide()
        if not ok:
            return str(motif)
        dormir(min(1.0, max(0.0, echeance - horloge())))
    return None


def bail_illisible_tolere(motif: str, fichier_du_bail: Path, expire_ms: object, *,
                          maintenant_ms: int | None = None) -> bool:
    """16/12/2026 19:02 : le natif, sain depuis 17:37, a ete arrete sur UNE lecture ratee du bail, au moment ou la
    memoire manquait ; la relance a coute un trou sur les 4 places et ~89 000 ticks bitget jetes. Illisible n'est pas
    revoque : vrai seulement si le fichier est TOUJOURS LA (l'arret volontaire le supprime : arret immediat) et si la
    DERNIERE lecture valide promettait encore du temps. Jamais au-dela de cette echeance (toujours ferme a l'echec)."""
    if motif != "COLLECTOR_LEASE_UNREADABLE" or type(expire_ms) is not int:
        return False
    maintenant = int(time.time() * 1000) if maintenant_ms is None else int(maintenant_ms)
    if maintenant >= expire_ms:
        return False
    try:
        return Path(fichier_du_bail).resolve().is_file()
    except OSError:
        return False


def _pourquoi_illisible(fichier_du_bail: Path) -> str:
    """Diagnostic d'une lecture ratee : le TYPE d'erreur seulement (jamais le contenu : il porte le jeton)."""
    try:
        Path(fichier_du_bail).resolve().read_bytes()
    except OSError as exc:
        return f"{type(exc).__name__} winerror={getattr(exc, 'winerror', None)}"
    return "relu sans erreur juste apres"


def _next_restart_backoff(
    previous_s: float,
    returncode: int | None,
    *,
    initial_s: float = _RESTART_BACKOFF_INITIAL_S,
    maximum_s: float = _RESTART_BACKOFF_MAX_S,
) -> float:
    """Bound a failed-child restart delay without slowing healthy cycles.

    A collector that exits immediately with a non-zero code must not become a
    hot restart loop.  Successful exits retain the configured interval, while
    repeated failures use capped exponential backoff.  The helper is pure so
    its safety bound can be tested without starting a collector.
    """

    if returncode in (None, 0):
        return 0.0
    initial = max(0.0, float(initial_s))
    maximum = max(initial, float(maximum_s))
    if previous_s <= 0.0:
        return min(initial, maximum)
    return min(maximum, max(initial, previous_s * 2.0))


def _data_heartbeat_summary(
    root: Path,
    name: str,
    *,
    now_s: float | None = None,
) -> str:
    """Describe stream-heartbeat freshness without reading its payload or affecting the child."""
    row = collector_heartbeat_health(root, (name,), now_s=now_s).get(name)
    if row is None:
        return "data_heartbeat=NOT_MONITORED"
    age_s = row.get("age_s")
    age = f"age_s={age_s:.1f}" if isinstance(age_s, (int, float)) else "age_s=unknown"
    future = row.get("future_by_s")
    if isinstance(future, (int, float)):
        age += f" future_by_s={future:.1f}"
    return (
        f"data_heartbeat={row.get('status', 'UNKNOWN')} {age} "
        f"threshold_s={row.get('threshold_s')} path={row.get('path')}"
    )


def run(
    *,
    root: Path,
    name: str,
    script: Path,
    interval_s: float,
    lease_file: Path,
    lease_token: str,
    script_args: list[str],
    initial_delay_s: float = 0.0,
) -> int:
    log = root / "runtime" / "logs" / f"economic-{name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists():
        try:
            with log.open("rb") as previous:
                previous.seek(0, os.SEEK_END)
                previous_size = previous.tell()
                previous.seek(max(0, previous_size - _LOG_MAX_BYTES))
                previous_tail = previous.read(_LOG_MAX_BYTES)
            decaler_les_generations(log)
            log.with_suffix(log.suffix + ".prev").write_bytes(previous_tail)
        except OSError:
            # Rotation is diagnostic only; collection must not die because an
            # antivirus briefly holds the previous log on Windows.
            pass
    with _RotatingLog(log) as output:
        output.write_text(f"bounded collector={name} script={script} interval={interval_s}s\n")
        output.write_text("safety=READ_ONLY lease_enforced=true\n")
        output.write_text(
            "restart_policy=success:configured_interval;failure:capped_exponential\n"
        )
        restart_backoff_s = 0.0
        if initial_delay_s > 0:
            # DEPART DIFFERE (22/11/2026) : le certificateur partait avec les collecteurs et traitait
            # 132 fichiers (dont 251 Mo de bougies) pendant qu'ils s'abonnaient. Le bail reste verifie.
            output.write_text(f"[initial-delay] {initial_delay_s:.0f}s\n")
            motif = attendre_sous_bail(
                initial_delay_s, valide=lambda: validate_lease(lease_file, lease_token, root)[:2])
            if motif is not None:
                output.write_text(f"[bounded-stop-wait] {motif}\n")
                return 0
        while True:
            valid, reason, payload = validate_lease(lease_file, lease_token, root)
            if not valid:
                output.write_text(f"[bounded-stop] {reason}\n")
                return 0
            output.write_text(
                "[pass] lease=%s expires_at_ms=%s\n"
                % (payload.get("lease_id"), payload.get("expires_at_ms"))
            )
            echeance_valide_ms = payload.get("expires_at_ms")
            # `-u` : sortie NON BUFFERISEE. Mesure du 13/11 pendant la campagne de 6 jours :
            # 5 collecteurs PARFAITEMENT VIVANTS avaient un journal fige depuis 140 a 248 minutes,
            # parce que Python bufferise par blocs des que stdout n'est pas un terminal. La
            # FRAICHEUR DU JOURNAL, sur laquelle reposent la page de sante, le superviseur et les
            # controles de qualite, etait donc un indicateur MENSONGER dans les deux sens : fausse
            # alerte sur un collecteur sain, et surtout silence rassurant sur un collecteur mort.
            # `-u` ne change que le tampon : aucun effet sur les arguments ni sur le comportement.
            command = [sys.executable, "-u", str(script), *script_args]
            child_env = {**os.environ, "PYTHONPATH": str(root / "src")}
            child_env["PYTHONUNBUFFERED"] = "1"
            child_env.pop("HYPERSMART_COLLECTOR_LEASE_TOKEN", None)
            child = subprocess.Popen(  # noqa: S603 - local registry script only
                command,
                cwd=str(root),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=child_env,
                bufsize=0,
            )
            started_at = time.monotonic()
            output.write_text(
                "[launch] pid=%s script=%s args=%r\n"
                % (child.pid, script.name, script_args)
            )
            assert child.stdout is not None
            output_pump = threading.Thread(
                target=_pump_child_output,
                args=(child.stdout, output),
                name=f"log-pump-{name}",
                daemon=True,
            )
            output_pump.start()
            try:
                next_heartbeat = started_at + _HEARTBEAT_INTERVAL_S
                tolere = False
                while child.poll() is None:
                    valid, reason, relu = validate_lease(lease_file, lease_token, root)
                    if valid:
                        if isinstance(relu, dict):
                            echeance_valide_ms = relu.get("expires_at_ms")
                        if tolere:
                            output.write_text("[bail-relu] le bail se relit de nouveau : le collecteur continue\n")
                            tolere = False
                    elif bail_illisible_tolere(reason, lease_file, echeance_valide_ms):
                        if not tolere:
                            reste_s = (echeance_valide_ms - time.time() * 1000) / 1000
                            output.write_text(
                                f"[bail-illisible-tolere] {reason} ({_pourquoi_illisible(lease_file)}) : fichier "
                                f"present, la derniere lecture valide court encore {reste_s:.0f} s ; relu chaque "
                                "seconde, arret a cette echeance\n")
                            tolere = True
                    else:
                        output.write_text(f"[bounded-stop-worker] {reason}\n")
                        _stop_child(child)
                        return 0
                    now = time.monotonic()
                    if now >= next_heartbeat:
                        output.write_text(
                            "[heartbeat] pid=%s elapsed_s=%.1f lease_valid=true %s\n"
                            % (
                                child.pid,
                                now - started_at,
                                _data_heartbeat_summary(root, name, now_s=time.time()),
                            )
                        )
                        next_heartbeat = now + _HEARTBEAT_INTERVAL_S
                    time.sleep(1.0)
            finally:
                _stop_child(child)
                output_pump.join(timeout=10.0)
            returncode = child.returncode
            output.write_text(
                "[pass-end] pid=%s returncode=%s elapsed_s=%.1f\n"
                % (child.pid, returncode, time.monotonic() - started_at)
            )
            restart_backoff_s = _next_restart_backoff(
                restart_backoff_s, returncode
            )
            delay_s = max(0.0, float(interval_s), restart_backoff_s)
            if restart_backoff_s > 0.0:
                output.write_text(
                    "[restart-backoff] returncode=%s delay_s=%.1f\n"
                    % (returncode, delay_s)
                )
            motif = attendre_sous_bail(
                delay_s,
                valide=lambda: validate_lease(lease_file, lease_token, root)[:2],
            )
            if motif is not None:
                output.write_text(f"[bounded-stop-wait] {motif}\n")
                return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--script", required=True)
    parser.add_argument("--interval-s", type=float, required=True)
    parser.add_argument("--lease-file", required=True)
    parser.add_argument("--lease-token")
    parser.add_argument("--initial-delay-s", type=float, default=0.0)
    parser.add_argument("script_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    script_args = args.script_args[1:] if args.script_args[:1] == ["--"] else args.script_args
    root = Path(args.root).resolve()
    script = (root / args.script).resolve()
    if not script.is_file() or root not in script.parents:
        print("bounded collector refused: script outside project or missing", flush=True)
        return 2
    lease_token = args.lease_token or os.environ.get("HYPERSMART_COLLECTOR_LEASE_TOKEN", "")
    if not lease_token:
        print("bounded collector refused: lease token missing", flush=True)
        return 2
    return run(
        root=root,
        name=args.name,
        script=script,
        interval_s=args.interval_s,
        lease_file=Path(args.lease_file),
        lease_token=lease_token,
        script_args=script_args,
        initial_delay_s=max(0.0, float(args.initial_delay_s)),
    )


if __name__ == "__main__":
    raise SystemExit(main())
