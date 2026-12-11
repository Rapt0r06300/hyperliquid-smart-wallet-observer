r"""L'apprentissage parallèle du moteur, en processus AUTONOME (22/11/2026).

Pourquoi : le collecteur `userfills-live` en cours a chargé son code avant l'apprentissage parallèle ;
sans ce processus, l'horloge de la preuve (5 jours de données NEUVES) ne démarrerait qu'au prochain
redémarrage du moteur. Il lit le journal des fills et la bande de prix, et n'écrit que dans
`runtime/auto_amelioration/parallele_*`. Il n'ARME rien : l'armement du bac à sable reste réservé à la
passe du moteur. Un seul exemplaire à la fois (verrou). Paper, lecture seule du marché, aucun ordre.

    tools\python\python.exe tools\apprentissage_en_continu.py            (Ctrl+C pour arrêter)
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.experimental import apprentissage_parallele as AP  # noqa: E402

MODULE_AUTONOME_DESACTIVE = True
VERROU = Path("runtime") / "auto_amelioration" / "apprentissage_en_continu.lock"


def _vivant(pid: int) -> bool | None:
    """Return True/False when process liveness is known, otherwise None."""
    if pid <= 0:
        return None
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001 - unverifiable must never mean dead
        return None


def _verrouiller_fichier(handle: BinaryIO) -> bool:
    """Take a non-blocking OS lock on byte zero, shared across processes."""
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (ImportError, OSError):
        return False
    return True


def _deverrouiller_fichier(handle: BinaryIO) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _acquerir_verrou(verrou: Path, *, pid: int | None = None) -> BinaryIO | None:
    """Acquire an atomic process lock while honoring legacy PID-only locks.

    The persistent file is intentionally not unlinked: unlinking a locked file
    can let a second process create a different inode and bypass the lock.
    """
    pid = os.getpid() if pid is None else pid
    if pid <= 0:
        return None
    try:
        verrou.parent.mkdir(parents=True, exist_ok=True)
        handle = verrou.open("a+b")
    except OSError:
        return None

    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\n")
            handle.flush()
        if not _verrouiller_fichier(handle):
            handle.close()
            return None

        handle.seek(0)
        try:
            contenu = handle.read().decode("ascii").strip()
        except (UnicodeDecodeError, OSError):
            _deverrouiller_fichier(handle)
            handle.close()
            return None

        if contenu:
            try:
                ancien = int(contenu)
            except ValueError:
                _deverrouiller_fichier(handle)
                handle.close()
                return None
            if ancien <= 0:
                _deverrouiller_fichier(handle)
                handle.close()
                return None
            if ancien != pid:
                try:
                    vivant = _vivant(ancien)
                except Exception:  # noqa: BLE001 - uncertain liveness fails closed
                    vivant = None
                if vivant is not False:
                    _deverrouiller_fichier(handle)
                    handle.close()
                    return None

        handle.seek(0)
        handle.truncate()
        handle.write(f"{pid}\n".encode("ascii"))
        handle.flush()
        os.fsync(handle.fileno())
        return handle
    except OSError:
        with suppress(OSError):
            _deverrouiller_fichier(handle)
        handle.close()
        return None


def _liberer_verrou(handle: BinaryIO, *, pid: int | None = None) -> None:
    """Clear our PID marker and release the OS lock without unlinking the file."""
    try:
        if pid is not None:
            handle.seek(0)
            contenu = handle.read().decode("ascii").strip()
            if contenu == str(pid):
                handle.seek(0)
                handle.truncate()
                handle.write(b"\n")
                handle.flush()
                os.fsync(handle.fileno())
    except (OSError, UnicodeDecodeError):
        pass
    try:
        _deverrouiller_fichier(handle)
    except OSError:
        pass
    finally:
        handle.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--intervalle", type=float, default=300.0)
    a = p.parse_args(argv)
    # Le module autonome est retire ; conserver le code et ses resultats historiques.
    if MODULE_AUTONOME_DESACTIVE:
        print("[apprentissage] module autonome desactive", flush=True)
        return 0
    root = Path(a.racine)
    verrou = root / VERROU
    verrou_handle = _acquerir_verrou(verrou, pid=os.getpid())
    if verrou_handle is None:
        print("[apprentissage] verrou actif ou invérifiable : aucun doublon lancé", flush=True)
        return 3
    try:
        while True:
            try:
                e = AP.une_passe(root, ecrire=True)
                v = e.get("verdict") or {}
                print(
                    f"[apprentissage] {time.strftime('%H:%M:%S')} fills juges {e.get('fills_inscrits')}"
                    f" (+{e.get('fills_ce_passage')}) | en lice {v.get('en_lice')} | jours {v.get('jours_vus')}"
                    f" | {(e.get('decision') or {}).get('action')}",
                    flush=True,
                )
            except Exception as exc:  # noqa: BLE001 - une passe ratée n'arrête pas l'apprentissage
                print(f"[apprentissage] passe en echec : {type(exc).__name__}: {exc}"[:200], flush=True)
            time.sleep(max(30.0, a.intervalle))
    except KeyboardInterrupt:
        return 0
    finally:
        _liberer_verrou(verrou_handle, pid=os.getpid())


if __name__ == "__main__":
    raise SystemExit(main())
