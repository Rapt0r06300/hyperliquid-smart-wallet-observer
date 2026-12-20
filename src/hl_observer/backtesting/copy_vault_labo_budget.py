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

import hashlib
import json
import math
import statistics
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from hl_observer.alerts.durability import SingleWriterFileLock, WriterBusy

#: Tout compris (carnets, metaordres). Mesures du 2/12/2026 : 1,63 a 1,70 Go une fois charges 295 308 carnets et
#: 23 684 metaordres (5 700 octets par carnet) ; 3,0 Go pour 665 582 carnets en rejeu (4 500). On retient le plus
#: large. Les « 3,95 Go avant le premier essai » ne venaient PAS du corpus : le moteur chargeait 5,2 Go d'anciens
#: registres pour les compter (corrige le meme jour, `copy_vault_prior_campaign_count`).
OCTETS_PAR_CARNET = 5_700
#: Le labo ne prend pas toute la memoire libre : elle oscille, et le reste appartient aux collecteurs.
PART_DE_LA_MEMOIRE_LIBRE = 0.4
#: Du corpus le plus large au plus etroit. ``None`` = aucun minimum : tous les ordres des leaders.
ECHELLE_DU_NOTIONNEL_MIN: tuple[float | None, ...] = (None, 300.0, 1_000.0, 3_000.0, 10_000.0, 30_000.0)


class BudgetLaboInvalide(ValueError):
    """Le périmètre, le reçu ou la mesure de RAM n'est pas exploitable."""


class BudgetLaboInsuffisant(RuntimeError):
    """Le corpus admissible doit attendre de la RAM plutôt que changer de composition."""


CHOIX_DE_LA_TAILLE = "TAILLE_SELON_LA_MEMOIRE.json"
_SCHEMA_CHOIX = "hypersmart.labo_deux_phases.taille_selon_la_memoire.v2"


def _go_positifs(valeur: Any) -> float:
    if isinstance(valeur, bool):
        raise BudgetLaboInvalide("budget/mémoire non numérique")
    try:
        nombre = float(valeur)
    except (TypeError, ValueError, OverflowError) as exc:
        raise BudgetLaboInvalide("budget/mémoire non numérique") from exc
    if not math.isfinite(nombre) or nombre <= 0:
        raise BudgetLaboInvalide("budget/mémoire doit être fini et strictement positif")
    return nombre


def memoire_estimee_go(carnets: int) -> float:
    if type(carnets) is not int or carnets < 0:
        raise BudgetLaboInvalide("nombre de carnets invalide")
    try:
        return carnets * OCTETS_PAR_CARNET / 1e9
    except OverflowError as exc:
        raise BudgetLaboInvalide("nombre de carnets hors limites") from exc


def budget_go(libre_go: float) -> float:
    """La part de la memoire libre que le labo s'autorise."""
    return PART_DE_LA_MEMOIRE_LIBRE * _go_positifs(libre_go)


def mediane_de_la_memoire_libre(lire: Callable[[], float] | None = None, *, lectures: int = 7, pas_s: float = 2.0,
                                dormir: Callable[[float], None] = time.sleep) -> float:
    """La memoire libre en Go, lue plusieurs fois : sur cette machine elle passe de 2 a 7 Go en une minute."""
    if lire is None:
        import psutil

        lire = lambda: psutil.virtual_memory().available / 1e9  # noqa: E731
    if type(lectures) is not int or lectures <= 0:
        raise BudgetLaboInvalide("aucune mesure de RAM")
    valeurs = []
    for rang in range(lectures):
        if rang:
            dormir(pas_s)
        valeurs.append(_go_positifs(lire()))
    return float(statistics.median(valeurs))


def choisir_la_taille(planifier: Callable[[float | None], dict[str, Any]], budget: float, *,
                      echelle: Sequence[float | None] = ECHELLE_DU_NOTIONNEL_MIN) -> dict[str, Any]:
    """Le notionnel minimum LE PLUS BAS dont l'estimation tient dans ``budget`` (Go). ``planifier(minimum)`` rend le
    plan de ce minimum ({"carnets": ..}) ; on en demande peu (recherche par moities sur l'echelle, qui va du plus
    lourd au plus leger). Rien ne tient : le minimum le plus haut, et ``tient`` est faux."""
    budget = _go_positifs(budget)
    if not echelle:
        raise BudgetLaboInvalide("aucun seuil de recherche")
    essais: list[dict[str, Any]] = []

    def tient(rang: int) -> bool:
        plan = planifier(echelle[rang])
        if not isinstance(plan, dict) or "carnets" not in plan:
            raise BudgetLaboInvalide("plan sans compte de carnets")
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


def _empreinte_preparation(corpus: Path | None, max_leaders: int | None) -> str | None:
    if corpus is None:  # pour les appels historiques directs et les tests, pas pour le lanceur
        return None
    inventaire = []
    for dossier in sorted(p for p in corpus.iterdir() if p.is_dir()):
        m = dossier / "MANIFESTE.json"
        inventaire.append((dossier.name, hashlib.sha256(m.read_bytes()).hexdigest()))
    if not inventaire:
        raise BudgetLaboInvalide("aucune tranche à dimensionner")
    contrat = (str(corpus.resolve()), max_leaders, inventaire)
    return hashlib.sha256(json.dumps(contrat, separators=(",", ":")).encode("utf-8")).hexdigest()


def taille_selon_la_memoire(espace: Path, demande: str, *, planifier: Any, memoire_libre: Any,
                             corpus: Path | None = None, max_leaders: int | None = None) -> float | None:
    """Réutilise le seuil du même corpus sans redimensionner ni dépasser la RAM actuelle."""
    texte = str(demande).strip().lower()
    plafond = None if texte == "auto" else _go_positifs(texte)
    libre = _go_positifs(memoire_libre())
    budget = min(plafond, budget_go(libre)) if plafond is not None else budget_go(libre)
    fichier = Path(espace) / CHOIX_DE_LA_TAILLE
    try:
        with SingleWriterFileLock(fichier.with_suffix(".lock")):
            empreinte = _empreinte_preparation(corpus, max_leaders)
            if fichier.is_file():
                choix = json.loads(fichier.read_text(encoding="utf-8"))
                if not isinstance(choix, dict) or (
                    choix.get("schema") != _SCHEMA_CHOIX or choix.get("demande_go") != plafond
                    or choix.get("corpus_sha256") != empreinte or choix.get("tient") is not True
                ):
                    raise BudgetLaboInvalide("ancien choix RAM ou choix d'un autre corpus/budget ; utiliser un espace neuf")
                seuil = choix["min_notionnel_leader_usd"]
                if seuil is not None and _go_positifs(seuil) != seuil:
                    raise BudgetLaboInvalide("seuil de reprise invalide")
                estimation = memoire_estimee_go(choix["carnets"])
                if estimation > budget:
                    raise BudgetLaboInsuffisant("la sélection déjà figée dépasse la RAM disponible")
                return seuil

            choix = choisir_la_taille(planifier, budget)
            if choix["tient"] is not True:
                raise BudgetLaboInsuffisant("même le plus petit corpus dépasse la RAM disponible")
            if empreinte != _empreinte_preparation(corpus, max_leaders):
                raise BudgetLaboInvalide("corpus modifié pendant le dimensionnement")
            provisoire = fichier.with_suffix(".tmp")
            provisoire.write_text(json.dumps({
                "schema": _SCHEMA_CHOIX, "demande_go": plafond, "corpus_sha256": empreinte,
                "memoire_libre_go": round(libre, 2), **choix,
            }, ensure_ascii=False, indent=1, allow_nan=False) + "\n", encoding="utf-8")
            provisoire.replace(fichier)
            return choix["min_notionnel_leader_usd"]
    except WriterBusy as exc:
        raise BudgetLaboInvalide("dimensionnement déjà en cours") from exc
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise BudgetLaboInvalide("contrat de dimensionnement illisible") from exc


def planifier_sur(corpus: str | Path, *, max_leaders: int | None = None,
                  dire: Any = None) -> Callable[[float | None], dict[str, Any]]:
    """Le planificateur d'un corpus prepare : pour un notionnel minimum, ce que la phase 2 chargerait, sans le charger.

    19/12/2026 — au premier appel, les plans de TOUTE l'echelle sont faits en un seul passage
    (``copy_vault_labo_plans``) : la recherche par moities ne relit plus le corpus a chaque seuil. Un seuil hors
    echelle coute un passage de plus. Meme plan que ``entrees_de_phase_2(plan_seulement=True)`` (tests).
    """
    from hl_observer.backtesting.copy_vault_labo_plans import plans_de_tous_les_seuils

    faits: dict[float | None, dict[str, Any]] = {}

    def planifier(min_notionnel_leader: float | None) -> dict[str, Any]:
        if min_notionnel_leader not in faits:
            a_faire = [s for s in (*ECHELLE_DU_NOTIONNEL_MIN, min_notionnel_leader) if s not in faits]
            faits.update(plans_de_tous_les_seuils(corpus, a_faire, max_leaders=max_leaders, dire=dire))
        return dict(faits[min_notionnel_leader])

    return planifier
