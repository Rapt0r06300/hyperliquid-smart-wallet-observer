"""Empreinte conservatrice des sources d'une étude locale hors ligne."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def identite_etude(racine: Path, outils: tuple[str, ...]) -> dict:
    """Inclut tout le code Python du runtime et les outils explicitement utilisés.

    Une modification sans rapport peut invalider l'identité. Ce choix conservateur
    évite d'omettre un import indirect ou différé du moteur.
    """
    racine = racine.resolve()
    runtime = racine / "src" / "hl_observer"
    if not runtime.is_dir() or not outils:
        raise ValueError("sources de l'étude absentes")
    fichiers = set(runtime.rglob("*.py"))
    fichiers.add(racine / "pyproject.toml")
    for nom in (*outils, "tools/codex_identite_etude.py"):
        chemin = (racine / nom).resolve()
        if not chemin.is_relative_to(racine):
            raise ValueError("outil hors du dépôt")
        fichiers.add(chemin)
    empreintes = {}
    for chemin in sorted(fichiers):
        if not chemin.is_file() or not chemin.resolve().is_relative_to(racine):
            raise ValueError("fichier de source absent ou hors du dépôt")
        empreintes[chemin.relative_to(racine).as_posix()] = hashlib.sha256(chemin.read_bytes()).hexdigest()
    if not any(n.startswith("src/hl_observer/") for n in empreintes):
        raise ValueError("runtime vide")
    contenu = {"python": sys.version, "fichiers": empreintes}
    canonique = json.dumps(contenu, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"sha256": hashlib.sha256(canonique).hexdigest(), "nombre_fichiers": len(empreintes),
            "python": sys.version, "schema": "alina.etude_sources.v1"}
