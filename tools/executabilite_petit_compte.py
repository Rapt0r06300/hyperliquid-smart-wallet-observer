r"""Les regles d'ordre d'Hyperliquid appliquees a un petit compte (« Survie » 31 et 33, 30/11/2026). Lecture seule.

Regles officielles (docs Hyperliquid « Tick and lot size » et messages d'erreur MinTradeNtl, lus le 30/11/2026) :
  - prix : 5 chiffres significatifs au plus, et au plus 6 - szDecimals decimales (contrats) ou 8 - szDecimals (comptant) ;
    un prix entier est toujours accepte ;
  - taille : arrondie a szDecimals decimales ;
  - valeur minimale d'un ordre : 10 $ sur les contrats, 10 USDC au comptant, 100 $ pour un TWAP.

Question posee : les pistes gelees du compte PAPER de 100 USDC peuvent-elles EXISTER avec ces minimums ? Un suivi PAPER
qui simule des positions de 0,40 USDC mesure une strategie que personne ne peut executer.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from hl_observer.fees.hyperliquid_fees import MIN_ORDER_VALUE_USD  # noqa: E402  -- « Survie » 46 : une seule source

#: Contrats et comptant lisent la source unique du projet ; le TWAP (100 $ au total) n'y figure pas encore.
MIN_ORDRE_USD = {"perp": MIN_ORDER_VALUE_USD, "spot": MIN_ORDER_VALUE_USD, "twap": 100.0}
MAX_DECIMALES = {"perp": 6, "spot": 8}


def arrondir_prix(px: float, sz_decimals: int, marche: str = "perp") -> float:
    """Prix accepte le plus proche (meme formule que le SDK officiel)."""
    if float(px).is_integer():
        return float(px)
    return round(float(f"{px:.5g}"), MAX_DECIMALES[marche] - sz_decimals)


def arrondir_taille(sz: float, sz_decimals: int) -> float:
    """Taille arrondie VERS LE BAS au pas du marche (on n'achete jamais plus que voulu)."""
    pas = 10 ** -sz_decimals
    return round(math.floor(sz / pas + 1e-9) * pas, sz_decimals)


def ordre_valide(px: float, sz: float, marche: str = "perp") -> bool:
    return px * sz >= MIN_ORDRE_USD[marche] - 1e-9


def executabilite(capital: float, repartition: dict[str, float], *, coins_portage: int, positions_4h: float) -> dict:
    """Constat par piste : la taille de chaque ordre respecte-t-elle le minimum, et quel capital faudrait-il ?"""
    sortie: dict[str, dict] = {}
    part = capital * repartition.get("portage_couvert", 0.0)
    if part > 0 and coins_portage:
        jambe = part / (2 * coins_portage)                                  # capital immobilise = deux fois le notionnel
        sortie["portage_couvert"] = {
            "notionnel_par_jambe_usdc": round(jambe, 2), "executable": jambe >= MIN_ORDRE_USD["spot"],
            "coins_possibles_avec_cette_part": int(part // (2 * MIN_ORDRE_USD["spot"])),
            "capital_minimum_pour_les_coins_geles_usdc": 2 * MIN_ORDRE_USD["spot"] * coins_portage,
            "note": "chaque jambe (comptant achete, contrat vendu) doit valoir au moins 10 ; reajuster une jambe aussi"}
    part = capital * repartition.get("surprise_de_volume_4h", 0.0)
    if part > 0 and positions_4h:
        moyenne = part / positions_4h
        sortie["surprise_de_volume_4h"] = {
            "positions_tenues_en_moyenne": positions_4h, "taille_moyenne_usdc": round(moyenne, 2),
            "executable": moyenne >= MIN_ORDRE_USD["perp"],
            "capital_minimum_a_parts_egales_usdc": round(positions_4h * MIN_ORDRE_USD["perp"]),
            "note": "poids par rang : les positions proches du centre sont bien plus petites que la moyenne ; il faut en pratique "
                    "plusieurs fois ce minimum, et chaque reequilibrage quotidien est un ordre qui doit lui aussi valoir 10"}
    return sortie
