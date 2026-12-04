"""Remplacer un fichier sans tomber quand un autre programme le lit (4/12/2026).

Trace du Certificateur à 07:34:18 : PermissionError [WinError 5] « Accès refusé » au renommage LOCAL_INDEX.json.partial
-> LOCAL_INDEX.json. Sous Windows, un fichier ouvert par un lecteur (le labo relit l'index de 34 Mo à chaque tranche ;
l'antivirus ; l'indexeur) ne peut pas être remplacé à cet instant. Trois passages du Certificateur en sont morts (2/12
20:03, 4/12 06:07 et 07:34). ``remplacer`` réessaie avec des attentes croissantes (au total ~1 min par défaut), puis
rend l'erreur d'origine : la source reste en place, la cible garde son ancien contenu, rien n'est perdu.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

ESSAIS = 25


def remplacer(source: Any, cible: Any, *, essais: int = ESSAIS, dormir: Callable[[float], Any] | None = None) -> None:
    """``os.replace(source, cible)``, réessayé tant que Windows refuse l'accès (fichier tenu par un lecteur)."""
    attendre = dormir if dormir is not None else time.sleep
    for essai in range(max(1, int(essais))):
        try:
            os.replace(source, cible)
            return
        except PermissionError:
            if essai >= int(essais) - 1:
                raise
            attendre(min(5.0, 0.25 * (essai + 1)))


__all__ = ["ESSAIS", "remplacer"]
