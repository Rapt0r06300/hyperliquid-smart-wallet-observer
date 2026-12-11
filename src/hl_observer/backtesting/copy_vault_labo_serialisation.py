"""Entrées/sorties JSONL du labo en tranches, avec écriture streamée et traçable."""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import suppress
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


def _empreinte(chemin: Path) -> str:
    """Calcule le SHA-256 d'un fichier en blocs pour borner la mémoire."""
    h = hashlib.sha256()
    with open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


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
                bloc = (json.dumps(ligne, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
                flux.write(bloc)
                if h is not None:
                    h.update(bloc)
                compte += 1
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
    with open(chemin, "rb") as flux:
        return [json.loads(ligne) for ligne in flux if ligne.strip()]


def _flux_jsonl(chemin: Path) -> Iterator[dict[str, Any]]:
    """Lit un JSONL ligne par ligne sans accumuler le corpus en mémoire."""
    with open(chemin, "rb") as flux:
        for ligne in flux:
            if ligne.strip():
                yield json.loads(ligne)
