"""Entrées/sorties JSONL du labo en tranches, avec écriture streamée et traçable."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any


def _empreinte(chemin: Path) -> str:
    """Calcule le SHA-256 d'un fichier en blocs pour borner la mémoire."""
    h = hashlib.sha256()
    with open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def _ecrire_jsonl(chemin: Path, lignes: Iterable[Mapping[str, Any]]) -> int:
    """Écrit un JSONL dans un temporaire puis le publie par remplacement atomique."""
    temporaire = Path(str(chemin) + ".en-cours")
    compte = 0
    with open(temporaire, "wb") as flux:
        for ligne in lignes:
            flux.write(json.dumps(ligne, separators=(",", ":"), sort_keys=True).encode("utf-8"))
            flux.write(b"\n")
            compte += 1
    os.replace(temporaire, chemin)
    return compte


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
