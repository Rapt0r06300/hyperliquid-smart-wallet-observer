"""CROISSANCE COMPOSÉE PAR PALIERS : réinvestir les gains, monter la mise petit à petit vers le max. PAPER, pur.

DEMANDE DE FLORENT (20/12/2026) : « Il faut qu'on adopte une genre de technique de croissance exponentielle avec le
pnl, petit à petit vers le max ».

LA RÈGLE, jour après jour, avec les SEULS jours passés (aucune fuite temporelle) :

1. Mise du jour = capital courant × multiplicateur × (taille de référence du labo pour 100 $). Les gains sont
   réinvestis : c'est ce qui rend la croissance exponentielle. Les pertes réduisent d'elles-mêmes la mise suivante.
2. Cible du multiplicateur = demi-Kelly calculé sur l'estimation PRUDENTE du rendement quotidien
   (moyenne − z·écart-type/√n), jamais sur la moyenne seule : peu de jours = estimation prudente basse = petite mise.
3. Le max = ``plafond`` (la taille de référence du labo : 100 $ de capital, levier 1). Le demi-Kelly garde environ
   les trois quarts de la croissance du Kelly entier avec bien moins de replis ; au-delà du Kelly entier, la croissance
   BAISSE et la ruine guette.
4. Petit à petit : le multiplicateur monte d'au plus ``palier`` (+20 %) par jour depuis la mise d'essai ; il descend
   aussitôt si la cible baisse.
5. Pas de preuve (moins de ``jours_min`` jours, ou estimation prudente ≤ 0) : mise d'essai seulement, jamais plus.
6. Frein : en repli de plus de ``repli_frein`` sous le plus haut, la mise est divisée par deux.

Les réglages sont fixés d'avance, jamais ajustés sur les données (sinon surapprentissage).

CE QUE ÇA NE FAIT PAS : une stratégie qui perd n'est pas sauvée ; grossie, elle perdrait plus vite. Le sizing multiplie,
il ne change pas le signe (loi ``rendement_negatif_domine``). Rien ici ne passe d'ordre.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Regle:
    z: float = 1.645                    # estimation prudente : borne basse unilatérale à 95 %
    fraction_kelly: float = 0.5         # demi-Kelly
    jours_min: int = 5                  # moins de jours mesurés : pas de preuve
    multiplicateur_essai: float = 0.1   # mise d'essai : 10 % de la taille de référence
    plafond: float = 1.0                # le max : la taille de référence du labo
    palier: float = 0.2                 # au plus +20 % de mise par jour
    repli_frein: float = 0.2            # au-delà de 20 % sous le plus haut : mise divisée par deux

    def __post_init__(self) -> None:
        if not (_fini(self.z) and self.z >= 0.0):
            raise ValueError("z doit être un nombre positif ou nul")
        if not (_fini(self.fraction_kelly) and 0.0 < self.fraction_kelly <= 1.0):
            raise ValueError("fraction_kelly doit être dans ]0, 1] : au-delà du Kelly entier, la croissance baisse")
        if type(self.jours_min) is not int or self.jours_min < 2:
            raise ValueError("jours_min doit être un entier d'au moins 2 (un écart-type demande 2 jours)")
        if not (_fini(self.plafond) and self.plafond > 0.0):
            raise ValueError("plafond doit être strictement positif")
        if not (_fini(self.multiplicateur_essai) and 0.0 <= self.multiplicateur_essai <= self.plafond):
            raise ValueError("multiplicateur_essai doit être entre 0 et le plafond")
        if not (_fini(self.palier) and self.palier > 0.0):
            raise ValueError("palier doit être strictement positif")
        if not (_fini(self.repli_frein) and 0.0 < self.repli_frein < 1.0):
            raise ValueError("repli_frein doit être dans ]0, 1[")


@dataclass(frozen=True, slots=True)
class Parcours:
    jours: int
    capital_final_usd: float
    capital_mise_fixe_usd: float        # même départ, taille de référence constante, gains NON réinvestis
    repli_max: float                    # pire baisse sous le plus haut, en fraction du plus haut
    ruine: bool
    multiplicateurs: tuple[float, ...]  # la mise de chaque jour, décidée avant ce jour
    capitaux: tuple[float, ...]         # le capital à la fin de chaque jour


def _fini(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def multiplicateur(rendements_passes: Sequence[float], *, precedent: float, repli: float,
                   regle: Regle = Regle()) -> float:
    """La mise du jour (fois la taille de référence par 100 $ de capital), à partir des seuls jours PASSÉS.

    ``rendements_passes`` : PnL de chaque jour passé à la taille de référence, divisé par le capital de référence.
    ``precedent`` : le multiplicateur de la veille. ``repli`` : baisse actuelle sous le plus haut (0 à 1)."""
    n = len(rendements_passes)
    cible = regle.multiplicateur_essai
    if n >= regle.jours_min:
        moyenne = math.fsum(rendements_passes) / n
        variance = math.fsum((r - moyenne) ** 2 for r in rendements_passes) / (n - 1)
        prudente = moyenne - regle.z * math.sqrt(variance / n)
        if prudente > 0.0:
            cible = regle.plafond if variance == 0.0 else min(regle.plafond,
                                                              regle.fraction_kelly * prudente / variance)
    depart = max(precedent, regle.multiplicateur_essai)
    mise = min(cible, depart * (1.0 + regle.palier))      # monte par paliers, descend aussitôt
    if repli > regle.repli_frein:
        mise /= 2.0
    return mise


def simuler(pnl_par_jour_usd: Sequence[float], *, capital_reference_usd: float = 100.0,
            capital_depart_usd: float = 100.0, regle: Regle = Regle()) -> Parcours:
    """Rejoue une série de PnL quotidiens (mesurée à la taille de référence) avec la croissance composée par paliers."""
    if not (_fini(capital_reference_usd) and capital_reference_usd > 0.0):
        raise ValueError("capital_reference_usd doit être strictement positif")
    if not (_fini(capital_depart_usd) and capital_depart_usd > 0.0):
        raise ValueError("capital_depart_usd doit être strictement positif")
    if not all(_fini(x) for x in pnl_par_jour_usd):
        raise ValueError("série de PnL invalide : chaque jour doit être un nombre fini")
    rendements = [float(x) / capital_reference_usd for x in pnl_par_jour_usd]
    capital = plus_haut = float(capital_depart_usd)
    precedent, repli_max, ruine = regle.multiplicateur_essai, 0.0, False
    multiplicateurs: list[float] = []
    capitaux: list[float] = []
    for jour, r in enumerate(rendements):
        if ruine:
            multiplicateurs.append(0.0)
            capitaux.append(0.0)
            continue
        mise = multiplicateur(rendements[:jour], precedent=precedent, repli=1.0 - capital / plus_haut, regle=regle)
        facteur = 1.0 + mise * r
        if facteur <= 0.0:
            capital, ruine = 0.0, True
        else:
            capital *= facteur
        plus_haut = max(plus_haut, capital)
        repli_max = max(repli_max, 1.0 - capital / plus_haut)
        multiplicateurs.append(mise)
        capitaux.append(capital)
        precedent = mise
    mise_fixe = capital_depart_usd * (1.0 + math.fsum(rendements))
    return Parcours(jours=len(rendements), capital_final_usd=capital, capital_mise_fixe_usd=mise_fixe,
                    repli_max=repli_max, ruine=ruine, multiplicateurs=tuple(multiplicateurs),
                    capitaux=tuple(capitaux))


__all__ = ["Regle", "Parcours", "multiplicateur", "simuler"]
