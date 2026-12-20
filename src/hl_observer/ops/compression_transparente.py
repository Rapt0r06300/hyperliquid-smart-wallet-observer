"""Compression TRANSPARENTE et SANS PERTE des rubans du labo (19/12/2026, Florent : « C'est trop lent »).

Mesure du 19/12 : le premier lot relit son corpus de 77 Go jusqu'à sept fois (deux contrôles, le choix de la taille,
le chargement) sur un disque que les collecteurs occupent sans arrêt ; en priorité disque très basse, le labo tombait
à 1-12 Mo/s. La compression intégrée à Windows (WOF) fait lire beaucoup moins d'octets, et tout programme lit EXACTEMENT
le même contenu : même taille logique, même empreinte, fichier ordinaire pour Python (ni lien, ni point d'analyse
visible). Par lien dur, le corpus partiel et sa préparation partagent la compression.

L'algorithme est XPRESS16K (×6,2 sur les carnets), pas LZX (×9,6) : Windows compresse DANS LE NOYAU, au-dessus de la
priorité des collecteurs. Mesure du 19/12 17:47 : deux compressions LZX à la fois prenaient 4 à 5 cœurs au processus
System et le collecteur Bitget (86 % d'un cœur) a jeté 4 137 ticks ; XPRESS16K en prend environ 0,7 pendant 8 s par
fichier de 334 Mo, sans tick jeté.

Chaque ruban compressé est revérifié contre l'empreinte de son manifeste. Une compression que le système refuse
(autre système, autre disque) laisse le fichier tel quel : ce n'est qu'une économie, jamais une condition.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

#: Les deux rubans d'une tranche préparée et la clé de leur empreinte dans le manifeste.
RUBANS = {"metaordres.jsonl": "sha256_metaordres", "carnets.jsonl": "sha256_carnets"}
ALGORITHME = "xpress16k"


class EmpreinteDifferente(RuntimeError):
    """Un ruban ne correspond plus à l'empreinte de son manifeste : rien ne doit continuer sur lui."""


def taille_sur_disque(chemin: str | Path) -> int:
    """Les octets réellement occupés (compressés) ; ailleurs que sous Windows, la taille du fichier."""
    if os.name != "nt":
        return Path(chemin).stat().st_size
    import ctypes
    from ctypes import wintypes

    noyau = ctypes.WinDLL("kernel32", use_last_error=True)
    noyau.GetCompressedFileSizeW.restype = wintypes.DWORD
    noyau.GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    haut = wintypes.DWORD(0)
    bas = noyau.GetCompressedFileSizeW(str(chemin), ctypes.byref(haut))
    if bas == 0xFFFFFFFF:
        erreur = ctypes.get_last_error()
        if erreur:
            raise OSError(erreur, "GetCompressedFileSizeW", str(chemin))
    return (haut.value << 32) + bas


def est_compresse(chemin: str | Path) -> bool:
    taille = Path(chemin).stat().st_size
    return taille > 0 and taille_sur_disque(chemin) < 0.9 * taille


def _poser_priorite_normale(pid: int) -> None:
    """19/12/2026 : Windows compresse avec la priorité disque de ``compact``. En basse, une compression restait bloquée
    plus de deux minutes derrière les écritures des collecteurs ; en normale, 7 s, aucun tick jeté : elle n'écrit
    qu'un sixième du ruban. (Le pilote laisse ``compact`` à cette priorité : ``labo_autonome_machine``.)"""
    import psutil

    with contextlib.suppress(psutil.Error, OSError, ValueError, AttributeError):
        psutil.Process(pid).ionice(psutil.IOPRIO_NORMAL)


def _lancer_compact(commande: list[str], *, timeout: float) -> subprocess.CompletedProcess:
    """Lance ``compact`` en CPU inactif et priorité disque normale. Au-delà du délai, ``compact`` est arrêté ; le noyau
    termine seul la compression et le contenu reste identique (essai du 19/12 : coupé à 0,5 s, 2 s, 4 s)."""
    drapeaux = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    enfant = subprocess.Popen(commande, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=drapeaux)
    _poser_priorite_normale(enfant.pid)
    try:
        return subprocess.CompletedProcess(commande, enfant.wait(timeout=timeout))
    except subprocess.TimeoutExpired:
        enfant.kill()
        enfant.wait()
        raise


def compresser(chemin: str | Path, *, algorithme: str = ALGORITHME, delai_s: float = 900.0,
               lancer: Callable[..., subprocess.CompletedProcess] | None = None) -> bool:
    """Vrai si le fichier est compressé à la sortie. Ne lève pas quand le système refuse : rend Faux, fichier intact."""
    if os.name != "nt":
        return False
    if est_compresse(chemin):
        return True
    try:
        resultat = (lancer or _lancer_compact)(["compact", "/c", f"/exe:{algorithme}", str(chemin)], timeout=delai_s)
    except (OSError, subprocess.SubprocessError):
        return est_compresse(chemin)
    return resultat.returncode == 0 and est_compresse(chemin)


def empreinte(chemin: str | Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as flux:
        while bloc := flux.read(8 << 20):
            h.update(bloc)
    return h.hexdigest()


def compresser_tranche(dossier: str | Path, manifeste: Mapping[str, Any]) -> dict[str, int]:
    """Compresse les deux rubans d'une tranche PUBLIÉE (son manifeste écrit), puis revérifie chacun contre l'empreinte
    du manifeste. Lève ``EmpreinteDifferente`` sur un écart ; un refus du système laisse la tranche telle quelle."""
    bilan = {"taille": 0, "sur_disque": 0, "compresses": 0}
    for nom, cle in RUBANS.items():
        ruban = Path(dossier) / nom
        attendue = manifeste.get(cle)
        if not ruban.is_file() or not isinstance(attendue, str):
            continue
        taille = ruban.stat().st_size
        fait = compresser(ruban)
        if fait and (ruban.stat().st_size != taille or empreinte(ruban) != attendue):
            raise EmpreinteDifferente(f"{ruban} : contenu différent de son manifeste après compression")
        bilan["taille"] += taille
        bilan["sur_disque"] += taille_sur_disque(ruban) if fait else taille
        bilan["compresses"] += int(fait)
    return bilan
