"""Faux ``hl_observer.datasets.coffre_en_ligne`` pour les tests H (aucun reseau).

Index NDJSON : une ligne {"chemin": "runtime/...", "sha256": "...", "octets": N} par fichier.
Modes (variable H_COFFRE) : normal | casse (lire_index leve) | absent (module introuvable).
"""
from __future__ import annotations

import json
from pathlib import Path

INDEX_DEFAUT = Path("runtime/donnees_en_ligne/EN_LIGNE.ndjson")
INDEX_TICKS = Path("runtime/donnees_en_ligne/EN_LIGNE_TICKS.ndjson")
APPELS: list[str] = []


def lire_index(racine, index=None):
    index = Path(index) if index is not None else INDEX_DEFAUT
    APPELS.append(index.as_posix())
    table = {}
    chemin = Path(racine) / index
    if not chemin.is_file():
        return table
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        if ligne.strip():
            e = json.loads(ligne)
            table[e["chemin"]] = {"sha256": e["sha256"], "octets": e["octets"]}
    return table


def inscrire(racine: Path, entrees: list[dict], *, ticks: bool = False) -> None:
    chemin = Path(racine) / (INDEX_TICKS if ticks else INDEX_DEFAUT)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8") as h:
        for e in entrees:
            h.write(json.dumps(e) + "\n")


class _Casse:
    INDEX_TICKS = INDEX_TICKS

    @staticmethod
    def lire_index(racine, index=None):
        raise OSError("index en ligne illisible (test)")


def installer(mode: str) -> None:
    import sys
    nom = "hl_observer.datasets.coffre_en_ligne"
    if mode == "normal":
        sys.modules[nom] = sys.modules[__name__]
    elif mode == "casse":
        sys.modules[nom] = _Casse
    elif mode == "absent":
        sys.modules[nom] = None  # import -> ImportError
    else:
        raise ValueError(mode)
