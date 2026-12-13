"""La liste « shards » de l'index LOCAL du coffre, sans lire le reste du fichier (12/12/2026).

``runtime/coffre_certifie/LOCAL_INDEX.json`` pèse 2,7 Go, dont 37 Mo de « shards » : le reste est l'historique du
dédoublonnage. Les lecteurs qui ne veulent que les shards (magasin de barres, funding horaire, catalogue du labo) le
relisaient en entier, plusieurs Go de mémoire à chaque fois (9 fois par étape 3ter du Certificateur). Le Certificateur
l'écrit avec ``indent=2`` : la clé est au premier niveau, le tableau finit à la première ligne « ␣␣] » (un retour à la
ligne n'existe jamais brut dans une chaîne JSON). Toute autre mise en page : le fichier entier, comme avant.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_CLE_DES_SHARDS = b'\n  "shards": ['
_FIN_DES_SHARDS = b"\n  ]"
_BLOC_DE_LECTURE = 1 << 22


def _tout_le_fichier(chemin: Path) -> list[dict[str, Any]]:
    return list(json.loads(Path(chemin).read_text(encoding="utf-8")).get("shards", []))


def shards_de_l_index(chemin: Path) -> list[dict[str, Any]]:
    """Les shards de l'index, identiques à ``json.loads(fichier)["shards"]`` (``[]`` sans la clé). Fichier absent ou
    illisible : l'exception de ``json.loads``/``open``, comme avant."""
    with open(chemin, "rb") as h:
        vu = b""
        while True:                                  # la clé, sans garder en mémoire ce qui la précède
            bloc = h.read(_BLOC_DE_LECTURE)
            if not bloc:
                return _tout_le_fichier(chemin)
            vu = vu[-len(_CLE_DES_SHARDS):] + bloc
            i = vu.find(_CLE_DES_SHARDS)
            if i >= 0:
                tableau = bytearray(vu[i + len(_CLE_DES_SHARDS) - 1:])
                break
        cherche = 0
        while True:                                  # le tableau seul, jusqu'à sa fin
            if tableau.startswith(b"[]"):
                return []
            j = tableau.find(_FIN_DES_SHARDS, cherche)
            if j >= 0:
                try:
                    shards = json.loads(bytes(tableau[:j + len(_FIN_DES_SHARDS)]).decode("utf-8"))
                except ValueError:
                    shards = None
                return shards if isinstance(shards, list) else _tout_le_fichier(chemin)
            cherche = max(0, len(tableau) - len(_FIN_DES_SHARDS))
            bloc = h.read(_BLOC_DE_LECTURE)
            if not bloc:
                return _tout_le_fichier(chemin)
            tableau += bloc
