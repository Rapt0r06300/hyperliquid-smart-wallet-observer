"""Planificateur de recherche : quelle expérience mérite la suite, et combien de données lui manquent ?

Le registre des expériences dit, pour chaque hypothèse, un statut. Il ne dit pas laquelle regarder
ensuite. Ce module lit le DERNIER enregistrement de chaque hypothèse et calcule, sans modèle ni
appel extérieur, de quoi décider :

* l'effet mesuré et son incertitude, en USD par jour au capital paper CANONIQUE (`PAPER_EQUITY_USD`,
  100 USD). Un montant mesuré sur un AUTRE capital (les anciens essais à 350 USD) n'est jamais
  transposé : ordres minimaux et places finançables ne sont pas linéaires (sur 350 USD les 144 paires
  étaient finançables, sur 100 seules 28). Il reste affiché avec son capital, hors priorité ;
* la probabilité que l'effet soit positif — d'abord telle que les données la donnent, puis avec un
  a priori SCEPTIQUE centré sur zéro (une stratégie de copie rentable est rare : un effet mal
  mesuré est ramené vers zéro d'autant plus que son incertitude est grande) ;
* le nombre de jours de données encore nécessaires pour trancher : celui qu'exige l'étude, et
  celui qu'il faudrait pour que l'intervalle exclue zéro si l'effet restait le même ;
* une priorité = valeur attendue (probabilité sceptique × gain) rapportée au temps d'attente.

Une hypothèse rejetée a une priorité nulle : le calcul va ailleurs. Une hypothèse non mesurable
est listée avec la collecte à activer. Rien ici ne promeut un candidat : le planificateur ordonne
le travail, il ne produit aucune preuve. Déterministe : même registre, même plan.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from scipy.stats import norm

from hl_observer.backtesting.copy_vault_protocol import PAPER_EQUITY_USD

SCHEMA_VERSION = "hypersmart.copy_vault_research_plan.v2"
Z95 = 1.959963984540054
#: écart-type de l'a priori sceptique (centré sur zéro), par unité d'effet
A_PRIORI = {"usd_par_jour": 1.0, "bps_par_jour": 30.0, "bps_par_decision": 20.0}
HORIZON_DE_PATIENCE_JOURS = 30.0
#: au-delà, attendre n'est plus un plan : l'effet est indiscernable de zéro à l'échelle du projet
HORIZON_MAXIMAL_JOURS = 365
LECTURES = (
    "SIGNAL_PROMETTEUR",
    "SIGNAL_FRAGILE",
    "DONNEES_INSUFFISANTES",
    "ABSENCE_D_AVANTAGE_DEMONTRE",
    "HORS_PERIMETRE",
)

Preuve = dict[str, Any]


def _depuis_persistance(resume: Mapping[str, Any] | None, config: Mapping[str, Any]) -> Preuve | None:
    if not resume or resume.get("exces_tete_bps_jour") is None:
        return None
    periode = int((config.get("period_days") or [7])[0])
    return {"effet": resume["exces_tete_bps_jour"], "intervalle": resume.get("exces_tete_intervalle_bps_jour"),
            "niveau": resume.get("niveau_intervalle", 0.95), "unite": "bps_par_jour",
            "usd_par_jour": resume["exces_tete_bps_jour"] / 1e4 * PAPER_EQUITY_USD,
            "capital_usd_de_la_mesure": PAPER_EQUITY_USD,      # conversion d'un excès en bps du capital
            "jours": int(resume.get("dates") or 0) * periode,
            "jours_requis": int(config.get("min_dates") or 12) * periode,
            "note": "excès brut du meilleur quantile, avant coût de réplication"}


def _persistance(record: Mapping[str, Any]) -> Preuve | None:
    return _depuis_persistance(record.get("primary"), record.get("config") or {})


def _modele(record: Mapping[str, Any]) -> Preuve | None:
    return _depuis_persistance((record.get("leader_model") or {}).get("summary"), record.get("config") or {})


def _replication(record: Mapping[str, Any]) -> Preuve | None:
    resume = record.get("summary") or {}
    if resume.get("net_usd_per_day") is None:
        return {"effet": None, "jours": int(resume.get("distinct_days") or 0), "jours_requis": 20,
                "unite": "usd_par_jour", "note": "aucune journée où le leader est assez observé"}
    return {"effet": resume["net_usd_per_day"], "intervalle": resume.get("interval_95"), "niveau": 0.95,
            "unite": "usd_par_jour", "usd_par_jour": resume["net_usd_per_day"],
            "capital_usd_de_la_mesure": (record.get("config") or {}).get("capital_usd"),
            "jours": int(resume.get("distinct_days") or 0), "jours_requis": 20,
            "note": "net de frais, écart, funding et ordre minimal"}


def _ouvertures(record: Mapping[str, Any]) -> Preuve | None:
    primaire = record.get("primary") or {}
    net = primaire.get("net") or {}
    capital = (record.get("compte_paper") or record.get("capital_350")) or {}
    requis = int((record.get("config") or {}).get("min_days") or 30)
    # l'espérance au débit du compte, pas le parcours réalisé sur quelques trades (surtout du hasard)
    usd = capital.get("esperance_usd_par_jour", capital.get("net_usd_par_jour"))
    return {"effet": net.get("moyenne_bps"), "intervalle": net.get("intervalle_bps"),
            "niveau": primaire.get("niveau_intervalle", 0.95), "unite": "bps_par_decision",
            "usd_par_jour": usd, "capital_usd_de_la_mesure": capital.get("capital_usd"),
            "jours": int(net.get("jours") or 0),
            "jours_requis": requis, "note": "net de frais et d'écart, décisions observées en direct"}


def _selection(record: Mapping[str, Any]) -> Preuve | None:
    choix = (record.get("selection") or {}).get("primaire") or {}
    retenus = choix.get("retenus") or {}
    net = retenus.get("net") or {}
    capital = (choix.get("compte_paper") or choix.get("capital_350")) or {}
    return {"effet": net.get("moyenne_bps"), "intervalle": net.get("intervalle_bps"),
            "niveau": retenus.get("niveau_intervalle", 0.95), "unite": "bps_par_decision",
            "usd_par_jour": capital.get("esperance_usd_par_jour"),
            "capital_usd_de_la_mesure": capital.get("capital_usd"), "jours": int(net.get("jours") or 0),
            "jours_requis": int((record.get("config") or {}).get("min_days") or 30),
            "note": "leaders retenus sur leurs décisions passées, net de frais et d'écart, observés en direct"}


def _ordres(record: Mapping[str, Any]) -> Preuve | None:
    entrees = record.get("inputs") or {}
    return {"effet": None, "unite": "part_du_notionnel", "jours": int(entrees.get("jours") or 0),
            "jours_requis": int((record.get("config") or {}).get("min_days") or 5),
            "note": "précondition d'information (part des exécutions visible à l'avance), pas un gain"}


def _portage(record: Mapping[str, Any]) -> Preuve | None:
    p = record.get("primary") or {}
    if p.get("effet_bps_jour_capital") is None:
        return None
    return {"effet": p["effet_bps_jour_capital"], "intervalle": p.get("intervalle_bps_jour_capital"),
            "niveau": 0.95, "unite": "bps_par_jour",
            "usd_par_jour": p["effet_bps_jour_capital"] / 1e4 * PAPER_EQUITY_USD,
            "capital_usd_de_la_mesure": PAPER_EQUITY_USD, "jours": int(p.get("jours") or 0),
            "jours_requis": int(p.get("jours_requis") or 360),
            "note": "portage couvert sur funding (short perp + comptant), net de frais, couverture parfaite supposee"}


def _decouverte(record: Mapping[str, Any]) -> Preuve | None:
    """27/11/2026 : moteur de decouverte -- le meilleur candidat (gele, sinon meilleur DSR), lu en VALIDATION.

    Aucun montant en USD : il dependrait du nombre de decisions copiees par jour, que la campagne ne mesure pas ;
    jamais fabrique (la priorite reste donc nulle tant que le suivi apres gel n'a rien prouve)."""
    p = record.get("primary") or {}
    if p.get("effet_bps_par_decision") is None:
        return None
    return {"effet": p["effet_bps_par_decision"], "intervalle": p.get("intervalle_bps_par_decision"),
            "niveau": 0.95, "unite": "bps_par_decision", "usd_par_jour": None,
            "jours": int(p.get("jours") or 0), "jours_requis": int(p.get("jours_requis") or 30),
            "note": (f"moteur de decouverte : {p.get('direction')} {p.get('horizon_h')} h {p.get('predicats')}, "
                     f"{'gele' if p.get('gele') else 'non gele'}, validation (leader deja suivi)")}


EXTRACTEURS: dict[str, Callable[[Mapping[str, Any]], Preuve | None]] = {
    "copy_vault_leader_skill_persistence": _persistance,
    "copy_vault_leader_selection_model": _modele,
    "copy_vault_slow_replication_paper": _replication,
    "copy_vault_slow_replication_350usd": _replication,  # reçus historiques
    "copy_vault_aggressive_open_drift": _ouvertures,
    "copy_vault_aggressive_open_selected_leaders": _selection,
    "copy_vault_leader_order_intent": _ordres,
    "funding_hedged_carry_majors": _portage,          # 26/11/2026 : portage couvert, rouvert en PAPER
    "copy_vault_discovery_engine": _decouverte,       # 27/11/2026 : moteur de decouverte (campagnes + suivi)
}
HYPOTHESE_CANONIQUE = {
    "copy_vault_slow_replication_350usd": "copy_vault_slow_replication_paper",
}
ACTIONS = {
    "REJECTED": "abandonner : ne plus y consacrer de calcul ; garder le résultat comme connaissance acquise",
    "PROVEN": "confier au moteur PAPER en marche avant ; ne plus modifier le candidat",
    "PROMISING": "geler le candidat tel quel et le confirmer sur des jours NOUVEAUX (jamais ceux qui l'ont fait naître)",
    "UNMEASURABLE": "activer la collecte de la donnée manquante, puis relancer l'étude",
}


def _float_fini(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _intervalle_valide(value: Any) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    borne_basse, borne_haute = (_float_fini(bound) for bound in value)
    if borne_basse is None or borne_haute is None or borne_haute <= borne_basse:
        return None
    return borne_basse, borne_haute


def _entier_non_negatif(value: Any) -> int | None:
    number = _float_fini(value)
    if number is None or number < 0 or not number.is_integer():
        return None
    return int(number)


def _lecture(preuve: Preuve) -> dict[str, Any]:
    """Probabilités depuis un effet/intervalle normal; toute entrée mal formée reste non mesurable."""
    effet = _float_fini(preuve.get("effet"))
    intervalle = _intervalle_valide(preuve.get("intervalle"))
    niveau_brut = preuve.get("niveau", 0.95)
    niveau = _float_fini(niveau_brut)
    jours_bruts = preuve.get("jours")
    jours = 0 if jours_bruts is None and effet is None and intervalle is None else _entier_non_negatif(jours_bruts)
    invalid = (
        (preuve.get("effet") is not None and effet is None)
        or (preuve.get("intervalle") is not None and intervalle is None)
        or (niveau is None or not 0.0 < niveau < 1.0)
        or (jours is None)
    )
    sortie: dict[str, Any] = {
        "p_positif": None,
        "p_positif_sceptique": None,
        "jours_pour_trancher": None,
        "donnees_invalides": invalid,
        "eta_non_representable": False,
    }
    if invalid or effet is None or intervalle is None:
        return sortie
    z = float(norm.ppf((1.0 + niveau) / 2.0))
    if not math.isfinite(z) or z <= 0:
        sortie["donnees_invalides"] = True
        return sortie
    erreur = (intervalle[1] - intervalle[0]) / (2.0 * z)
    if not math.isfinite(erreur) or erreur <= 0:
        sortie["donnees_invalides"] = True
        return sortie
    sortie["erreur_type"] = erreur
    sortie["p_positif"] = float(norm.cdf(effet / erreur))
    a_priori = A_PRIORI.get(str(preuve.get("unite")))
    if a_priori:
        poids = a_priori ** 2 / (a_priori ** 2 + erreur ** 2)        # part de l'effet mesuré que l'on croit
        p_sceptique = float(norm.cdf(effet * math.sqrt(poids) / erreur))
        effet_sceptique = float(effet * poids)
        if math.isfinite(p_sceptique) and math.isfinite(effet_sceptique):
            sortie["p_positif_sceptique"] = p_sceptique
            sortie["effet_sceptique"] = effet_sceptique
    if effet != 0 and jours > 0:
        try:
            jours_necessaires = jours * (Z95 * erreur / abs(effet)) ** 2
        except OverflowError:
            jours_necessaires = math.inf
        if math.isfinite(jours_necessaires):
            sortie["jours_pour_trancher"] = int(math.ceil(jours_necessaires))
        else:
            sortie["eta_non_representable"] = True
    return sortie


#: 26/11/2026 : hypotheses mesurees par le labo mais HORS famille CopyVault (la seule active). Elles restent listees,
#: avec leur mesure, mais n'ont JAMAIS de priorite ni de « prochaine action » dans ce plan, et rien ne les promeut.
HORS_FAMILLE_COPYVAULT = frozenset({"funding_hedged_carry_majors"})


def build_plan(records: Iterable[Mapping[str, Any]], *, capital_usd: float = PAPER_EQUITY_USD) -> dict[str, Any]:
    """Plan de recherche depuis les enregistrements du registre (dans l'ordre d'écriture)."""
    capital_plan = _float_fini(capital_usd)
    if capital_plan is None or capital_plan <= 0:
        raise ValueError("capital_usd must be finite and positive")
    derniers: dict[str, tuple[Mapping[str, Any], Mapping[str, Any]]] = {}
    essais: dict[str, int] = {}
    for record in records:
        for verdict in record.get("verdicts") or ():
            hypothese_source = str(verdict.get("hypothesis") or "")
            hypothese = HYPOTHESE_CANONIQUE.get(hypothese_source, hypothese_source)
            if hypothese:
                derniers[hypothese] = (record, verdict)
                essais[hypothese] = essais.get(hypothese, 0) + 1
    lignes: list[dict[str, Any]] = []
    for hypothese, (record, verdict) in derniers.items():
        statut_historique = str(verdict.get("status") or "")
        hors_famille = hypothese in HORS_FAMILLE_COPYVAULT
        extracteur = EXTRACTEURS.get(hypothese)
        try:
            preuve = (extracteur(record) if extracteur else None) or {}
        except (IndexError, KeyError, OverflowError, TypeError, ValueError):
            preuve = {}
            extraction_invalide = True
        else:
            extraction_invalide = False
        mesure = _lecture(preuve)
        jours_bruts = preuve.get("jours", 0)
        requis_brut = preuve.get("jours_requis", 0)
        jours = _entier_non_negatif(jours_bruts)
        requis = _entier_non_negatif(requis_brut)
        invalid = extraction_invalide or mesure["donnees_invalides"] or jours is None or requis is None
        eta_non_representable = mesure["eta_non_representable"]
        non_mesurable = invalid or eta_non_representable
        if non_mesurable and not hors_famille:
            statut = "UNMEASURABLE"
        else:
            statut = "DISABLED_BY_SCOPE" if hors_famille else statut_historique
        jours_effectifs = jours if jours is not None else 0
        requis_effectifs = requis if requis is not None else 0
        cible = max(requis_effectifs, mesure["jours_pour_trancher"] or 0)
        restants = (
            max(0, cible - jours_effectifs)
            if (not eta_non_representable and jours is not None and requis is not None
                    and (requis_effectifs or mesure["jours_pour_trancher"]))
            else None
        )
        effet_affiche = _float_fini(preuve.get("effet"))
        intervalle_valide = _intervalle_valide(preuve.get("intervalle"))
        intervalle_affiche = list(intervalle_valide) if intervalle_valide is not None else None
        usd_mesure = _float_fini(preuve.get("usd_par_jour"))
        capital_mesure = _float_fini(preuve.get("capital_usd_de_la_mesure"))
        # 23/11/2026 : un montant en USD/jour ne vaut que pour le capital sur lequel il a ete MESURE.
        # Avant, des esperances mesurees sur 350 USD etaient classees a cote de montants a 100 USD.
        au_capital_du_plan = (
            usd_mesure is not None
            and capital_mesure is not None
            and abs(capital_mesure - capital_plan) < 1e-9
        )
        usd = usd_mesure if au_capital_du_plan else None
        if usd is not None and mesure.get("effet_sceptique") is not None and effet_affiche not in (None, 0.0):
            usd_sceptique = usd * mesure["effet_sceptique"] / effet_affiche
        else:
            usd_sceptique = None
        priorite = 0.0
        if (not non_mesurable and not hors_famille and statut not in ("REJECTED", "UNMEASURABLE")
                and usd_sceptique is not None
                and mesure["p_positif_sceptique"] is not None):
            attente = 1.0 + (restants or 0) / HORIZON_DE_PATIENCE_JOURS
            priorite = mesure["p_positif_sceptique"] * max(0.0, usd_sceptique) / attente
        # Lecture en quatre cas : prometteur, fragile, données insuffisantes, absence d'avantage démontré.
        echantillon_atteint = requis_effectifs > 0 and jours_effectifs >= requis_effectifs
        if hors_famille:
            lecture = "HORS_PERIMETRE"
        elif non_mesurable:
            lecture = LECTURES[2]
        elif statut in ("PROVEN", "PROMISING"):
            lecture = LECTURES[0]
        elif statut == "REJECTED":
            lecture = LECTURES[3]
        elif echantillon_atteint and mesure["p_positif"] is not None and (
                mesure["p_positif"] <= 0.05 or (mesure["jours_pour_trancher"] or 0) > HORIZON_MAXIMAL_JOURS):
            # échantillon exigé atteint, et l'effet est soit nettement négatif, soit trop proche de zéro
            # pour être tranché avant des années : attendre n'apprendrait rien d'utile
            lecture = LECTURES[3]
        elif priorite > 0 and (mesure["p_positif_sceptique"] or 0.0) >= 0.75:
            lecture = LECTURES[1]
        else:
            lecture = LECTURES[2]
        if eta_non_representable and not hors_famille:
            action = ("ETA statistique inconnu : le nombre de jours dépasse la plage numérique représentable ; "
                      "aucune priorité n'est calculée à partir de cette estimation")
        elif invalid and not hors_famille:
            action = ("reçu statistique invalide : vérifier l'effet, l'intervalle de confiance et le nombre de jours ; "
                      "aucune priorité n'est calculée tant que ces valeurs ne sont pas mesurables")
        elif statut == "MORE_DATA" and lecture == LECTURES[3]:
            action = ("ne pas attendre : avec l'échantillon exigé déjà atteint, l'effet mesuré reste indiscernable "
                      "de zéro (ou négatif) ; chercher un autre mécanisme plutôt que plus de jours")
        elif statut == "MORE_DATA":
            action = (f"attendre environ {restants} jour(s) de données de plus, puis relancer l'étude"
                      if restants else "relancer l'étude : l'échantillon exigé est atteint, l'intervalle ne tranche pas encore")
        else:
            action = ACTIONS.get(statut, "relancer l'étude")
        if hors_famille:
            action = ("famille désactivée par le scope : conserver le reçu historique pour traçabilité ; "
                      "ne pas relancer, prioriser ni promouvoir cette hypothèse dans le plan Copy-Vault")
        if usd_mesure is not None and not au_capital_du_plan and statut not in ("REJECTED",):
            action += (f" ; montant mesuré sur {capital_mesure if capital_mesure is not None else 'un capital inconnu'}"
                       f" USD, non transposable : remesurer au capital paper de {capital_usd:.0f} USD")
        note = preuve.get("note")
        note = (f"{note}; " if note else "") + (
            "scores d'effet exploratoires, non des probabilités calibrées ou des preuves; "
            "aucune correction des essais multiples ou de l'autocorrélation"
        )
        if restants is not None:
            note = (f"{note}; " if note else "") + (
                "jours restants = exigence la plus forte connue (minimum de l'étude/projection statistique) "
                "moins les jours observés; jours d'observation dense, pas une durée calendaire"
            )
        if mesure["jours_pour_trancher"] is not None:
            note = (f"{note}; " if note else "") + (
                "ETA statistique = projection indicative sous effet constant et observations indépendantes "
                "(incertitude en √n); autocorrélation, multiplicité, changement de régime et débit réel de "
                "collecte non modélisés; ce n'est pas un ETA garanti"
            )
        lignes.append({
            "hypothesis": hypothese, "status": statut, "historical_status": statut_historique,
            "lecture": lecture, "reason": verdict.get("reason"),
            "run_id": record.get("run_id"), "evidence_tier": record.get("evidence_tier"),
            "essais_enregistres": essais[hypothese],
            "effet": effet_affiche, "intervalle": intervalle_affiche, "unite": preuve.get("unite"),
            "usd_par_jour": usd, "usd_par_jour_sceptique": usd_sceptique, "note": note,
            "usd_par_jour_mesure": usd_mesure, "capital_usd_de_la_mesure": capital_mesure,
            "p_positif": mesure["p_positif"], "p_positif_sceptique": mesure["p_positif_sceptique"],
            "jours_mesures": jours, "jours_requis": requis if requis else None,
            "jours_pour_trancher": mesure["jours_pour_trancher"], "jours_restants": restants,
            "priorite": round(priorite, 6), "action": action, "hors_famille_copyvault": hors_famille,
        })
    # priorité d'abord ; à priorité égale, ce qui peut encore apprendre quelque chose le plus vite
    lignes.sort(key=lambda ligne: (-ligne["priorite"], LECTURES.index(ligne["lecture"]),
                                   ligne["jours_restants"] if ligne["jours_restants"] is not None else 10 ** 9,
                                   ligne["hypothesis"]))
    return {
        "schema_version": SCHEMA_VERSION, "capital_usd": capital_plan,
        "a_priori_sceptique": A_PRIORI, "horizon_de_patience_jours": HORIZON_DE_PATIENCE_JOURS,
        "hypotheses": lignes,
        "resume": {statut: sum(1 for ligne in lignes if ligne["status"] == statut)
                   for statut in ("PROVEN", "PROMISING", "MORE_DATA", "UNMEASURABLE", "REJECTED",
                                  "DISABLED_BY_SCOPE")},
        "prochaine_action": lignes[0]["hypothesis"] if lignes and lignes[0]["priorite"] > 0 else None,
        "paper_read_only": True, "real_execution": False, "economically_proven": False,
    }


def _usd_cellule(h: Mapping[str, Any], num: Callable[..., str]) -> str:
    """Montant au capital du plan ; sinon le montant MESURÉ, annoncé avec son capital (jamais transposé)."""
    if h.get("usd_par_jour") is not None:
        return num(h["usd_par_jour"], 3)
    if h.get("usd_par_jour_mesure") is not None:
        cap = h.get("capital_usd_de_la_mesure")
        return f"n/d (sur {float(cap):.0f} USD : {num(h['usd_par_jour_mesure'], 3)})" if cap else "n/d (capital inconnu)"
    return "n/d"


def render_plan(plan: Mapping[str, Any]) -> str:
    def num(value: Any, digits: int = 2, signe: bool = True) -> str:
        if value is None:
            return "n/d"
        return f"{float(value):+.{digits}f}" if signe else f"{float(value):.{digits}f}"

    resume = plan["resume"]
    lignes = [
        "# Plan de recherche Copy-Vault", "",
        "Classement heuristique des hypothèses par valeur estimée rapportée au temps d'attente. Ce plan "
        "choisit quoi examiner ensuite ; il ne prouve rien et ne promeut aucun candidat.", "",
        "- " + " · ".join(f"{statut} : {n}" for statut, n in resume.items()) + ".",
        f"- Score rétréci : heuristique centrée sur zéro (écart-type {plan['a_priori_sceptique']}).",
        "- Les scores normal et rétréci sont exploratoires, pas des probabilités calibrées ou des preuves ; "
        "ils ne corrigent ni les essais multiples ni l'autocorrélation.", "",
        f"| rang | hypothèse | statut | lecture | effet mesuré | USD/jour ({float(plan['capital_usd']):.0f} USD) | score normal non corrigé | score rétréci heuristique | jours mesurés | jours restants | priorité heuristique |",
        "|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for rang, h in enumerate(plan["hypotheses"], 1):
        effet = "n/d" if h["effet"] is None else f"{num(h['effet'])} {str(h['unite']).replace('_', ' ')}"
        lignes.append(
            f"| {rang} | `{h['hypothesis']}` | {h['status']} | {h['lecture'].replace('_', ' ').lower()} | {effet} | "
            f"{_usd_cellule(h, num)} | "
            f"{num(h['p_positif'], 2, False)} | {num(h['p_positif_sceptique'], 2, False)} | {h['jours_mesures']} | "
            f"{'n/d' if h['jours_restants'] is None else h['jours_restants']} | {h['priorite']:.4f} |")
    lignes += ["", "## Que faire, hypothèse par hypothèse", ""]
    for h in plan["hypotheses"]:
        lignes.append(f"- `{h['hypothesis']}` — **{h['status']}** : {h['action']}."
                      + (f" ({h['note']})" if h.get("note") else ""))
    prochaine = plan.get("prochaine_action")
    lignes += ["", f"Priorité actuelle : `{prochaine}`." if prochaine else
               "Aucune hypothèse n'a aujourd'hui de valeur attendue positive : la priorité est la collecte.", ""]
    return "\n".join(lignes)


__all__ = ["A_PRIORI", "EXTRACTEURS", "HORS_FAMILLE_COPYVAULT", "LECTURES", "SCHEMA_VERSION", "build_plan",
           "render_plan"]
