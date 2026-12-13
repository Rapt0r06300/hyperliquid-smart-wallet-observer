"""Jours UTC deduits des manifestes de tranches preparees (extrait de copy_vault_labo_deux_phases.py).

12/12/2026 : extrait tel quel, octet pour octet, pour ramener le module des deux phases sous le plafond de
800 lignes (tests/test_invariants_architecture.py). Aucun comportement ne change : le module des deux
phases importe ces deux fonctions d'ici.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

_MS_PER_UTC_DAY = 86_400_000


def jours_utc_dans_fenetres_manifestes(
    manifestes: Sequence[Mapping[str, Any]],
) -> tuple[list[int], str]:
    """Dérive les jours inclus dans les fenêtres de préparation, PAS la couverture des sources.

    Les bornes de tranche sont inclusives dans le manifeste. Les intervalles sont donc convertis en
    demi-ouvert avant fusion; un trou d'une seule milliseconde empêche de certifier le jour.
    L'absence d'une borne dans n'importe quel manifeste rend la couverture globale inconnue.
    """
    fenetres: list[tuple[int, int]] = []
    for manifeste in manifestes:
        debut = manifeste.get("tranche_debut_ms")
        fin = manifeste.get("tranche_fin_ms")
        if (
            type(debut) is not int
            or type(fin) is not int
            or debut < 0
            or fin < debut
        ):
            return [], "UNMEASURABLE_MISSING_OR_INVALID_TRANCHE_WINDOWS"
        fenetres.append((debut, fin + 1))
    if not fenetres:
        return [], "UNMEASURABLE_NO_VERIFIED_TRANCHE_WINDOWS"

    fenetres.sort()
    fusionnees: list[list[int]] = []
    for debut, fin_exclusif in fenetres:
        if fusionnees and debut <= fusionnees[-1][1]:
            fusionnees[-1][1] = max(fusionnees[-1][1], fin_exclusif)
        else:
            fusionnees.append([debut, fin_exclusif])

    jours: list[int] = []
    for debut, fin_exclusif in fusionnees:
        jour = ((debut + _MS_PER_UTC_DAY - 1) // _MS_PER_UTC_DAY) * _MS_PER_UTC_DAY
        while jour + _MS_PER_UTC_DAY <= fin_exclusif:
            jours.append(jour)
            jour += _MS_PER_UTC_DAY
    return jours, "PREPARATION_WINDOWS_ONLY"


def jours_utc_complets_depuis_manifestes(
    manifestes: Sequence[Mapping[str, Any]],
) -> tuple[list[int], str]:
    """Les tranches préparées ne prouvent ni les abonnements ni l'absence de trous sources.

    Même un manifeste SHA-256 valide ne permet pas de transformer une fenêtre demandée
    en journée complète, ni une absence de fills en PnL nul. Le format phase 1 actuel
    ne transporte aucune preuve indépendante de continuité de toutes les sources.
    """
    _, statut = jours_utc_dans_fenetres_manifestes(manifestes)
    if statut != "PREPARATION_WINDOWS_ONLY":
        return [], statut
    return [], "UNMEASURABLE_SOURCE_CONTINUITY_NOT_PROVEN"
