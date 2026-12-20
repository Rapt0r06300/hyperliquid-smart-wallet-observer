"""Entrées/sorties JSONL du labo en tranches, avec écriture streamée et traçable."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

#: 19/12/2026 — empreintes déjà calculées par CE processus : {chemin: (signature, sha256)}. Mesure du jour : la phase 2
#: revérifiait chaque tranche à chaque relecture du corpus (jusqu'à une douzaine de fois ~78 Go avant le premier essai).
#: Signature = taille, heure de modification (ns), identité du fichier, volume. Comme git, une empreinte n'est gardée
#: que si le fichier était au repos depuis au moins MARGE_REPOS_NS au début du calcul : toute écriture postérieure porte
#: une autre heure, et un remplacement (``os.replace``) une autre identité. Tests : tests/test_empreinte_memorisee.py.
_EMPREINTES_VUES: dict[str, tuple[tuple[int, int, int, int], str]] = {}
MARGE_REPOS_NS = 2_000_000_000
_EMPREINTES_MAX = 200_000


def _signature(etat: os.stat_result) -> tuple[int, int, int, int]:
    return (etat.st_size, etat.st_mtime_ns, etat.st_ino, etat.st_dev)


def _empreinte(chemin: Path) -> str:
    """Calcule le SHA-256 d'un fichier en blocs pour borner la mémoire (une seule fois s'il est au repos)."""
    cle = os.path.normcase(os.path.abspath(chemin))
    try:
        avant = os.stat(chemin)
    except OSError:
        avant = None                           # l'ouverture ci-dessous lève la même erreur qu'avant
    if avant is not None:
        connue = _EMPREINTES_VUES.get(cle)
        if connue is not None and connue[0] == _signature(avant):
            return connue[1]
    debut_ns = time.time_ns()
    h = hashlib.sha256()
    with open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(1024 * 1024), b""):
            h.update(bloc)
    empreinte = h.hexdigest()
    if avant is not None and debut_ns - avant.st_mtime_ns >= MARGE_REPOS_NS:
        with suppress(OSError):
            if _signature(os.stat(chemin)) == _signature(avant):
                if len(_EMPREINTES_VUES) >= _EMPREINTES_MAX:
                    _EMPREINTES_VUES.clear()
                _EMPREINTES_VUES[cle] = (_signature(avant), empreinte)
    return empreinte


def _publier_jsonl(
    chemin: Path, lignes: Iterable[Mapping[str, Any]], *, calculer_empreinte: bool
) -> tuple[int, str]:
    """Publie atomiquement et calcule, si demande, le SHA-256 des octets ecrits."""
    h = hashlib.sha256() if calculer_empreinte else None
    compte = 0
    temporaire: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="wb", dir=chemin.parent, prefix=f".{chemin.name}.", suffix=".en-cours", delete=False
        ) as flux:
            temporaire = Path(flux.name)
            for ligne in lignes:
                if not isinstance(ligne, Mapping):
                    raise ValueError(f"{chemin.name}: enregistrement non objet")
                bloc = (json.dumps(dict(ligne), separators=(",", ":"), sort_keys=True,
                                   allow_nan=False) + "\n").encode("utf-8")
                flux.write(bloc)
                if h is not None:
                    h.update(bloc)
                compte += 1
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(temporaire, chemin)
    except BaseException:
        if temporaire is not None:
            with suppress(OSError):
                temporaire.unlink()
        raise
    return compte, h.hexdigest() if h is not None else ""


def _ecrire_jsonl(chemin: Path, lignes: Iterable[Mapping[str, Any]]) -> int:
    return _publier_jsonl(chemin, lignes, calculer_empreinte=False)[0]


def _ecrire_jsonl_avec_empreinte(
    chemin: Path, lignes: Iterable[Mapping[str, Any]]
) -> tuple[int, str]:
    return _publier_jsonl(chemin, lignes, calculer_empreinte=True)


def _lire_jsonl(chemin: Path) -> list[dict[str, Any]]:
    """Matérialise un JSONL réservé aux petits manifestes."""
    return list(_flux_jsonl(chemin))


def _constante_invalide(valeur: str):
    raise ValueError(f"constante JSON non finie : {valeur}")


def _flux_jsonl(chemin: Path) -> Iterator[dict[str, Any]]:
    """Lit des objets JSONL en flux, avec un refus localisable pour tout autre contenu."""
    with open(chemin, "rb") as flux:
        for numero, ligne in enumerate(flux, 1):
            if not ligne.strip():
                continue
            try:
                valeur = json.loads(ligne, parse_constant=_constante_invalide)
            except ValueError as exc:
                raise ValueError(f"{chemin.name}: ligne {numero} illisible") from exc
            if not isinstance(valeur, dict):
                raise ValueError(f"{chemin.name}: ligne {numero} non objet")
            yield valeur
