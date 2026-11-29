"""Validation en mémoire des composants requis pour un checkpoint.

Ce helper ne lit ni n'écrit de fichier et ne fournit aucune atomicité durable. Il construit un
record en mémoire uniquement; le composant appelant reste responsable de l'écriture atomique et de
sa synchronisation disque. Un record incomplet est refusé. Pur, 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

from typing import Any

_COMPOSANTS = ("offset", "state_hash", "dataset_position")


def commit(offset: Any, state_hash: Any, dataset_position: Any) -> dict[str, Any]:
    """Validate and assemble one in-memory record; this function does not persist a checkpoint.

    ``atomique`` describes only the all-or-nothing in-memory record construction. Callers must not
    interpret ``commit=True`` as a durable disk commit; ``persisted`` is therefore always false.
    """
    valeurs = {"offset": offset, "state_hash": state_hash, "dataset_position": dataset_position}
    manquants = [c for c in _COMPOSANTS if valeurs[c] is None]
    if manquants:
        return {
            "commit": False,
            "raison": "COMPOSANT_MANQUANT",
            "manquants": manquants,
            "atomique": False,
            "commit_scope": "IN_MEMORY_ONLY",
            "persisted": False,
        }
    return {
        "commit": True,
        "record": dict(valeurs),
        "atomique": True,
        "commit_scope": "IN_MEMORY_ONLY",
        "persisted": False,
    }


__all__ = ["commit"]
