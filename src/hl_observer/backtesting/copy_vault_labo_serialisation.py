"""Entrées/sorties JSONL du labo en tranches, avec écriture streamée et traçable."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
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
    """Publie un temporaire unique et synchronisé, sans abîmer la version précédente."""
    temporaire: Path | None = None
    compte = 0
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{chemin.name}.", suffix=".en-cours",
                                         dir=chemin.parent, delete=False) as flux:
            temporaire = Path(flux.name)
            for ligne in lignes:
                if not isinstance(ligne, Mapping):
                    raise ValueError(f"{chemin.name}: enregistrement non objet")
                flux.write(json.dumps(dict(ligne), separators=(",", ":"), sort_keys=True,
                                      allow_nan=False).encode("utf-8") + b"\n")
                compte += 1
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(temporaire, chemin)
    finally:
        if temporaire is not None:
            temporaire.unlink(missing_ok=True)
    return compte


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
