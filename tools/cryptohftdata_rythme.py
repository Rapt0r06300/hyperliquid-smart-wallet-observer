"""RYTHME COMMUN DU SITE CryptoHFTData (14/12/2026) : tous les programmes du labo ENSEMBLE, au plus une lecture toutes
les ``PAS_S`` secondes (limite publique sans compte : 60 fichiers par minute).

POURQUOI. Le pilote du labo lit le site à la demande (pont, ``lecteur_telechargements``) pendant que le téléchargement
détaché des prix de marque (``cryptohftdata_recents``, toutes les 6 h) le lit aussi. Chacun respectait la limite seul ;
ensemble ils la doublaient : refus du site (429), pauses, et une lecture refusée six fois arrête une tranche du pont.

COMMENT. Un petit fichier ``runtime/locks/cryptohftdata_rythme.json`` porte l'instant du prochain créneau libre. Chaque
lecture, sous un verrou du système (relâché par Windows si le programme meurt), prend ce créneau et repousse le suivant
d'un pas, puis attend son tour HORS du verrou. Les créneaux se suivent donc, quel que soit le nombre de programmes. Un
créneau noté plus d'une minute dans le futur (horloge changée, fichier illisible) est ignoré : rien ne bloque sans fin.
Sans le verrou (15/12/2026) : on attend, puis erreur ; jamais de lecture hors du rythme commun.

Lecture seule du site, sans clé, sans compte. Aucun ordre.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

FICHIER = Path("runtime") / "locks" / "cryptohftdata_rythme.json"
PAS_S = 1.05
#: au-delà, le créneau noté n'est pas cru (57 programmes en file d'attente seraient nécessaires pour l'atteindre)
AVANCE_MAX_S = 60.0
#: 15/12/2026 (contre-audit de Grok Bot, n° 9) : sans verrou, on ATTEND (il n'est tenu que le temps de lire et d'écrire
#: quelques octets, et Windows le relâche si son programme meurt) ; au-delà, erreur : jamais de lecture hors rythme.
ATTENTE_DU_VERROU_S = 600.0


def _verrouiller(fd: int) -> bool:
    """Verrou exclusif du premier octet. ``TimeoutError`` s'il n'a pas pu être pris à temps : rien n'est lu alors."""
    limite = time.monotonic() + ATTENTE_DU_VERROU_S
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() > limite:
                raise TimeoutError(f"rythme commun du site : verrou non obtenu en {ATTENTE_DU_VERROU_S:.0f} s, "
                                   "aucune lecture faite") from None
            time.sleep(0.01)


def _deverrouiller(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def reserver(racine: str | Path, *, pas_s: float = PAS_S, maintenant: float | None = None) -> float:
    """Prend le prochain créneau libre et rend l'attente (secondes) avant de pouvoir lire."""
    chemin = Path(racine) / FICHIER
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(chemin, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    try:
        _verrouiller(fd)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            brut = os.read(fd, 4096)
            t = time.time() if maintenant is None else float(maintenant)
            try:
                prochain = float(json.loads(brut.decode("utf-8"))["prochain"])
            except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                prochain = t
            if prochain - t > AVANCE_MAX_S:
                prochain = t
            debut = max(t, prochain)
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({"prochain": round(debut + pas_s, 6)}).encode("utf-8"))
        finally:
            _deverrouiller(fd)
    finally:
        os.close(fd)
    return debut - t


def au_rythme_commun(lire: Callable[[str], Any], racine: str | Path, *, pas_s: float = PAS_S,
                     dormir: Callable[[float], None] | None = None) -> Callable[[str], Any]:
    """``lire`` qui attend son créneau commun avant chaque lecture du site."""
    def lire_a_son_tour(cle: str) -> Any:
        attente = reserver(racine, pas_s=pas_s)
        if attente > 0:
            (dormir or time.sleep)(attente)
        return lire(cle)
    return lire_a_son_tour


__all__ = ["FICHIER", "PAS_S", "au_rythme_commun", "reserver"]
