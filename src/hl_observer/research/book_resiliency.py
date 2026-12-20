"""ALPHA P26 — RÉSILIENCE du carnet après choc (burst agressif / slice TWAP / liquidation / spread shock).

Après un choc, on mesure la vitesse de reconstitution de la profondeur : demi-vie de récupération, fraction
de profondeur restaurée, tilt de côté. Sert à distinguer CONTINUATION (le carnet ne se reconstitue pas, le
prix continue) vs REVERSAL (il se reconstitue, le prix revient). Pur, 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

UNMEASURABLE = "UNMEASURABLE"


def fraction_restauree_depuis_creux(profondeurs: Sequence[float]) -> float | None:
    """Part du creux récupérée depuis la première observation de la fenêtre.

    Une absence de baisse observable ne définit pas de fraction. Une profondeur
    finale supérieure à l'initiale peut produire une fraction supérieure à un.
    """
    if not profondeurs:
        return None
    try:
        if any(isinstance(p, bool) or not math.isfinite(p) or p < 0 for p in profondeurs):
            return None
        avant, creux, finale = profondeurs[0], min(profondeurs), profondeurs[-1]
        if avant <= 0 or creux >= avant:
            return None
        fraction = (finale - creux) / (avant - creux)
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None
    return fraction if math.isfinite(fraction) else None


def resilience(profondeur_apres: Sequence[float], *, profondeur_avant: float, dt_s: float = 1.0) -> dict[str, Any]:
    """Depuis la profondeur post-choc (série) et la profondeur pré-choc, calcule récupération + demi-vie."""
    if not profondeur_apres or profondeur_avant <= 0:
        return {"fraction_restauree": UNMEASURABLE, "demi_vie_s": UNMEASURABLE, "regime": UNMEASURABLE}
    finale = profondeur_apres[-1]
    frac = finale / profondeur_avant
    creux = min(profondeur_apres)
    # demi-vie de récupération : temps pour combler la moitié du creux vers l'avant
    cible = creux + 0.5 * (profondeur_avant - creux)
    demi_vie = None
    for t, p in enumerate(profondeur_apres):
        if p >= cible:
            demi_vie = t * dt_s
            break
    regime = "REVERSAL" if frac >= 0.8 else ("CONTINUATION" if frac <= 0.4 else "MIXTE")
    return {"fraction_restauree": round(frac, 4),
            "demi_vie_s": (round(demi_vie, 3) if demi_vie is not None else UNMEASURABLE),
            "creux": round(creux, 4), "regime": regime}


__all__ = ["fraction_restauree_depuis_creux", "resilience", "UNMEASURABLE"]
