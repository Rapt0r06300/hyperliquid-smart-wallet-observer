"""Le labo se dimensionne a la memoire libre au lieu de l'attendre (2/12/2026).

POURQUOI. Florent, le 2/12/2026 : « Enleve la limite des 8 Go. Adapte-toi toujours a ma RAM. » Sa machine tourne en
permanence entre 1,5 et 7 Go libres sur 34 (certificateur du coffre, collecteurs). Le moteur, sur tout le corpus du 19
au 28/11, depasse 4 Go avant son premier essai : attendre 8 Go libres, c'etait ne jamais tourner.

QUEL LEVIER. Mesures du 2/12/2026 sur ce corpus (plans exacts, 12 secondes chacun) :
  * le NOMBRE DE LEADERS ne sert a rien : les 8 plus actifs gardent encore 626 191 carnets sur 665 582, parce qu'ils
    traitent a toute heure et que chaque signal garde une heure de carnets ;
  * les JOURS ne gagnent que 23 % : les signaux sont concentres sur six jours, le minimum que le moteur demande ;
  * le NOTIONNEL MINIMUM DU LEADER marche : 665 582 carnets sans minimum, 410 450 a 1 000 USD, 295 308 a 3 000 USD,
    183 341 a 10 000 USD. C'est le levier que le moteur porte deja (« un plafond economiquement fonde, pas un
    echantillonnage » : avec 100 USD on copie des mouvements significatifs, pas des micro-ajustements).

COMMENT. Avant de charger quoi que ce soit, le labo demande a ``entrees_de_phase_2(plan_seulement=True)`` combien de
carnets chaque minimum ferait entrer en memoire (un passage en flux, qui ne retient rien), et garde le minimum LE PLUS
BAS dont l'estimation tient dans sa part de la memoire libre. Le choix ne regarde aucun gain.

CE QUE CA VAUT. L'estimation (5 700 octets par carnet, tout compris) vient de deux mesures : le garde memoire reste
le filet (``tools/garde_memoire_labo.py --adapter`` : pause et restitution, pas d'arret). Un labo sur les ordres d'au
moins 3 000 USD n'explore pas la meme population qu'un labo sur tous les ordres : le minimum retenu est ecrit et dit.
"""
from __future__ import annotations

import statistics
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

#: Tout compris (carnets, metaordres). Mesures du 2/12/2026 : 1,63 a 1,70 Go une fois charges 295 308 carnets et
#: 23 684 metaordres (5 700 octets par carnet) ; 3,0 Go pour 665 582 carnets en rejeu (4 500). On retient le plus
#: large. Les « 3,95 Go avant le premier essai » ne venaient PAS du corpus : le moteur chargeait 5,2 Go d'anciens
#: registres pour les compter (corrige le meme jour, `copy_vault_prior_campaign_count`).
OCTETS_PAR_CARNET = 5_700
#: Le labo ne prend pas toute la memoire libre : elle oscille, et le reste appartient aux collecteurs.
PART_DE_LA_MEMOIRE_LIBRE = 0.4
#: Du corpus le plus large au plus etroit. ``None`` = aucun minimum : tous les ordres des leaders.
ECHELLE_DU_NOTIONNEL_MIN: tuple[float | None, ...] = (None, 300.0, 1_000.0, 3_000.0, 10_000.0, 30_000.0)


def memoire_estimee_go(carnets: int) -> float:
    return int(carnets) * OCTETS_PAR_CARNET / 1e9


def budget_go(libre_go: float) -> float:
    """La part de la memoire libre que le labo s'autorise."""
    return PART_DE_LA_MEMOIRE_LIBRE * float(libre_go)


def mediane_de_la_memoire_libre(lire: Callable[[], float] | None = None, *, lectures: int = 7, pas_s: float = 2.0,
                                dormir: Callable[[float], None] = time.sleep) -> float:
    """La memoire libre en Go, lue plusieurs fois : sur cette machine elle passe de 2 a 7 Go en une minute."""
    if lire is None:
        import psutil

        lire = lambda: psutil.virtual_memory().available / 1e9  # noqa: E731
    valeurs = []
    for rang in range(int(lectures)):
        if rang:
            dormir(pas_s)
        valeurs.append(float(lire()))
    return float(statistics.median(valeurs))


def choisir_la_taille(planifier: Callable[[float | None], dict[str, Any]], budget: float, *,
                      echelle: Sequence[float | None] = ECHELLE_DU_NOTIONNEL_MIN) -> dict[str, Any]:
    """Le notionnel minimum LE PLUS BAS dont l'estimation tient dans ``budget`` (Go). ``planifier(minimum)`` rend le
    plan de ce minimum ({"carnets": ..}) ; on en demande peu (recherche par moities sur l'echelle, qui va du plus
    lourd au plus leger). Rien ne tient : le minimum le plus haut, et ``tient`` est faux."""
    essais: list[dict[str, Any]] = []

    def tient(rang: int) -> bool:
        plan = planifier(echelle[rang])
        estimation = memoire_estimee_go(plan["carnets"])
        essais.append({"min_notionnel_leader_usd": echelle[rang], "carnets": int(plan["carnets"]),
                       "metaordres": plan.get("metaordres"), "leaders": plan.get("leaders"),
                       "memoire_estimee_go": round(estimation, 3), "tient": estimation <= budget})
        return estimation <= budget

    gagnant: int | None = 0 if tient(0) else None
    if gagnant is None:
        bas, haut = 1, len(echelle) - 1
        while bas <= haut:
            milieu = (bas + haut) // 2
            if tient(milieu):
                gagnant, haut = milieu, milieu - 1
            else:
                bas = milieu + 1
    rang = len(echelle) - 1 if gagnant is None else gagnant
    retenu = next((essai for essai in essais if essai["min_notionnel_leader_usd"] == echelle[rang]), None)
    if retenu is None:                                             # le plus etroit n'a pas ete planifie : on le demande
        tient(rang)
        retenu = essais[-1]
    return {"min_notionnel_leader_usd": echelle[rang], "tient": gagnant is not None, "carnets": retenu["carnets"],
            "metaordres": retenu["metaordres"], "leaders": retenu["leaders"],
            "memoire_estimee_go": retenu["memoire_estimee_go"], "budget_go": budget,
            "octets_par_carnet": OCTETS_PAR_CARNET, "essais": essais}


def planifier_sur(corpus: str | Path, *, max_leaders: int | None = None,
                  dire: Any = None) -> Callable[[float | None], dict[str, Any]]:
    """Le planificateur d'un corpus prepare : pour un notionnel minimum, ce que la phase 2 chargerait, sans le charger."""
    from hl_observer.backtesting.copy_vault_labo_deux_phases import entrees_de_phase_2

    def planifier(min_notionnel_leader: float | None) -> dict[str, Any]:
        return entrees_de_phase_2(corpus, max_leaders=max_leaders, min_notionnel_leader=min_notionnel_leader,
                                  plan_seulement=True, dire=dire)[2]["plan"]

    return planifier
