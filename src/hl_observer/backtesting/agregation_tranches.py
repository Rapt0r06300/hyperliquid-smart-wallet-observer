"""COMBINER LES RAPPORTS DE PLUSIEURS TRANCHES, sans jamais fabriquer un résultat.

POURQUOI CE MODULE EXISTE À PART. Le labo sait désormais tourner sur une tranche de temps
(`run_local_campaign(..., tranche=...)`), parce que charger le corpus entier demandait ~52 Go :
31,8 Go de fills (8 464 251 lignes à 3 754 octets) et 20,4 Go de carnets (7 527 878 à 2 713), ce
qui faisait couper l'enveloppe du rejeu. Restait à recombiner les tranches — et c'est là que se
trouve le vrai danger, bien plus que dans la découpe.

LES QUATRE FAÇONS DE MENTIR EN AGRÉGEANT, et ce que ce module fait à la place :

1. **La moyenne de moyennes.** Faire la moyenne de six taux de réussite journaliers donne un
   nombre qui ne correspond à aucune population : une journée de 40 signaux y pèse autant qu'une de
   40 000. Ici, un ratio se recompose en sommant le NUMÉRATEUR et le DÉNOMINATEUR
   (`ratio_global`), et le dénominateur est toujours publié avec lui.

2. **Le trou qui devient un zéro.** Si une tranche n'a pas été évaluée, sa contribution n'est pas
   nulle : elle est INCONNUE. `combiner` refuse de rendre un total tant qu'une tranche manque,
   recouvre une autre ou laisse un intervalle non couvert (`couverture`).

3. **Le verdict optimiste.** Cinq tranches `MORE_DATA` et une `UNMEASURABLE` ne font pas un
   `MORE_DATA` : elles font un ensemble dont une partie n'est pas mesurable. `verdict_global` prend
   toujours l'état le PLUS FAIBLE présent, et nomme la tranche responsable.

4. **La preuve par juxtaposition.** Des rapports qui se déclarent tous NON CONCLUANTS ne font
   pas une conclusion en s'additionnant. `combiner` compte les rapports partiels et publie
   `preuve_possible: False` dès qu'il en voit un — il continue de rendre son verdict et ses
   totaux, qui sont des mesures et qui valent, mais il refuse de laisser croire qu'ils prouvent.
   Il publie aussi `essais_totaux`, pour qu'on juge la multiplicité à l'échelle de l'ensemble au
   lieu de la deviner (le labo la corrige déjà par tranche, essais des autres tranches compris).

5. **Le total qui oublie son périmètre.** Un PnL sommé sur six tranches dont deux ont été
   écourtées n'est pas comparable à un PnL sur six journées pleines. Chaque sortie porte donc le
   nombre de tranches, leur étendue réelle en millisecondes et la liste des jours UTC couverts.

PAPER / LECTURE SEULE : ce module ne lit aucun fichier et n'écrit rien. Il ne prend que des
rapports déjà produits.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from hashlib import sha256
import math
from typing import Any

SCHEMA = "hypersmart.agregation_tranches.v1"
RAPPORT_SCHEMA = "hypersmart.agregation_tranches.receipt.v1"

#: Du plus faible au plus fort. L'agrégat prend toujours le plus faible présent : une preuve ne
#: peut pas naître de la juxtaposition de morceaux dont un n'est pas mesurable.
ORDRE_DES_ETATS: tuple[str, ...] = (
    "UNMEASURABLE",
    "REJECTED",
    "MORE_DATA",
    "PROMISING",
    "PROVEN",
)

#: Un état absent ou inconnu est traité comme le plus faible, jamais ignoré.
ETAT_PAR_DEFAUT = "UNMEASURABLE"


def _rang(etat: object) -> int:
    texte = str(etat or "").strip().upper()
    return ORDRE_DES_ETATS.index(texte) if texte in ORDRE_DES_ETATS else 0


def verdict_global(rapports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """L'état le plus FAIBLE présent, avec la tranche qui le porte.

    Sans rapport, le verdict est `UNMEASURABLE` : une liste vide ne prouve rien, et surtout elle ne
    vaut pas « rien à signaler ».
    """
    if not rapports:
        return {"status": ETAT_PAR_DEFAUT, "reason": "AUCUNE_TRANCHE", "tranche_la_plus_faible": None}
    pire = min(range(len(rapports)), key=lambda i: (_rang(rapports[i].get("status")), i))
    faible = rapports[pire]
    etats: dict[str, int] = {}
    for rapport in rapports:
        etat = str(rapport.get("status") or ETAT_PAR_DEFAUT).strip().upper()
        if etat not in ORDRE_DES_ETATS:
            etat = ETAT_PAR_DEFAUT
        etats[etat] = etats.get(etat, 0) + 1
    return {
        "status": str(faible.get("status") or ETAT_PAR_DEFAUT).strip().upper()
        if str(faible.get("status") or "").strip().upper() in ORDRE_DES_ETATS
        else ETAT_PAR_DEFAUT,
        "reason": faible.get("reason"),
        "tranche_la_plus_faible": pire,
        "etats_par_tranche": dict(sorted(etats.items())),
        "unanime": len(etats) == 1,
    }


def sommer(rapports: Iterable[Mapping[str, Any]], cle: str) -> dict[str, Any]:
    """Somme une grandeur ADDITIVE, en comptant les tranches où elle manque.

    Une clé absente n'est pas un zéro : elle est signalée dans `tranches_sans_la_cle`. Le total
    reste rendu — il est juste incomplet, et le dit.
    """
    valeurs: list[float] = []
    total_entier = 0
    entiers = True
    presentes = manquantes = 0
    for rapport in rapports:
        valeur = rapport.get(cle)
        nombre = _finite_measure(valeur)
        if nombre is None:
            manquantes += 1
            continue
        if type(valeur) is int:
            total_entier += valeur
        else:
            entiers = False
        valeurs.append(nombre)
        presentes += 1
    try:
        total: int | float | None = (
            total_entier if entiers else math.fsum(valeurs)
        )
        representable = total is not None and (
            isinstance(total, int) or math.isfinite(total)
        )
    except (OverflowError, ValueError):
        total = None
        representable = False
    return {
        "total": total if representable else None,
        "tranches_avec_la_cle": presentes,
        "tranches_sans_la_cle": manquantes,
        "complet": manquantes == 0 and presentes > 0 and representable,
        "raison": None if representable else "SOMME_NON_REPRESENTABLE",
    }


def ratio_global(
    rapports: Sequence[Mapping[str, Any]], *, numerateur: str, denominateur: str
) -> dict[str, Any]:
    """Un taux recomposé en sommant les DEUX termes — jamais la moyenne des taux.

    La moyenne de six taux journaliers donne autant de poids à une journée de 40 signaux qu'à une de
    40 000 : elle ne décrit aucune population réelle. Le dénominateur est publié avec le taux, pour
    qu'on ne puisse pas citer l'un sans l'autre.
    """
    num_total: list[float] = []
    den_total: list[float] = []
    missing_num = missing_den = unpaired = 0
    for rapport in rapports:
        num = rapport.get(numerateur)
        den = rapport.get(denominateur)
        valid_num = _finite_measure(num)
        valid_den = _finite_measure(den)
        if valid_num is None:
            missing_num += 1
        if valid_den is None:
            missing_den += 1
        if valid_num is None or valid_den is None:
            unpaired += 1
            continue
        num_total.append(valid_num)
        den_total.append(valid_den)
    try:
        paired_num = math.fsum(num_total)
        paired_den = math.fsum(den_total)
    except (OverflowError, ValueError):
        return {
            "taux": None, "numerateur": None, "denominateur": None,
            "tranches_avec_paire": len(num_total),
            "tranches_sans_paire": unpaired,
            "numerateurs_absents": missing_num,
            "denominateurs_absents": missing_den,
            "mesurable": False, "raison": "SOMME_NON_REPRESENTABLE",
        }
    if not math.isfinite(paired_num) or not math.isfinite(paired_den):
        return {
            "taux": None, "numerateur": None, "denominateur": None,
            "tranches_avec_paire": len(num_total),
            "tranches_sans_paire": unpaired,
            "numerateurs_absents": missing_num,
            "denominateurs_absents": missing_den,
            "mesurable": False, "raison": "SOMME_NON_REPRESENTABLE",
        }
    complete = bool(rapports) and unpaired == 0
    if not complete:
        reason = (
            "NUMERATEUR_INCOMPLET" if missing_num and not missing_den
            else "DENOMINATEUR_INCOMPLET" if missing_den and not missing_num
            else "COUVERTURE_NUMERATEUR_DENOMINATEUR_DIFFERENTE"
        )
        return {
            "taux": None,
            "numerateur": paired_num, "denominateur": paired_den,
            "tranches_avec_paire": len(num_total),
            "tranches_sans_paire": unpaired,
            "numerateurs_absents": missing_num,
            "denominateurs_absents": missing_den,
            "mesurable": False,
            "raison": reason,
        }
    if paired_den <= 0:
        return {
            "taux": None,
            "numerateur": paired_num, "denominateur": paired_den,
            "tranches_avec_paire": len(num_total), "tranches_sans_paire": 0,
            "numerateurs_absents": 0, "denominateurs_absents": 0,
            "mesurable": False,
            "raison": "DENOMINATEUR_ABSENT_OU_NUL",
        }
    taux = paired_num / paired_den
    if not math.isfinite(taux):
        return {
            "taux": None,
            "numerateur": paired_num, "denominateur": paired_den,
            "tranches_avec_paire": len(num_total), "tranches_sans_paire": 0,
            "numerateurs_absents": 0, "denominateurs_absents": 0,
            "mesurable": False, "raison": "TAUX_NON_REPRESENTABLE",
        }
    return {
        "taux": taux,
        "numerateur": int(paired_num) if paired_num.is_integer() else paired_num,
        "denominateur": int(paired_den) if paired_den.is_integer() else paired_den,
        "tranches_avec_paire": len(num_total), "tranches_sans_paire": 0,
        "numerateurs_absents": 0, "denominateurs_absents": 0,
        "mesurable": True,
        "raison": None,
    }


def _finite_measure(value: object) -> float | None:
    # Les reçus JSON économiques ne doivent pas convertir silencieusement les chaînes,
    # booléens ou objets en nombres.
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _bornes(tranche: object) -> tuple[int, int] | None:
    try:
        debut, fin = tranche  # type: ignore[misc]
    except (TypeError, ValueError):
        return None
    if type(debut) is not int or type(fin) is not int or debut <= 0 or fin < debut:
        return None
    return debut, fin


def identifiant_tranche(tranche: object) -> str | None:
    bornes = _bornes(tranche)
    if bornes is None:
        return None
    return sha256(f"{bornes[0]}:{bornes[1]}".encode("ascii")).hexdigest()


def _jour_utc(value: object) -> date | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def jours_valides_dans_tranche(jours: object, tranche: object) -> tuple[list[str], list[str]]:
    bornes = _bornes(tranche)
    if not isinstance(jours, (list, tuple)) or bornes is None:
        return [], ["UTC_DAYS_ABSENT_OU_ILLISIBLE"]
    try:
        debut = datetime.fromtimestamp(bornes[0] / 1000, UTC).date()
        fin = datetime.fromtimestamp(bornes[1] / 1000, UTC).date()
    except (OverflowError, OSError, ValueError):
        return [], ["BORNES_HORS_CALENDRIER_UTC"]
    valides: set[str] = set()
    rejetees: list[str] = []
    for item in jours:
        jour = _jour_utc(item)
        if jour is None:
            rejetees.append(str(item))
        elif jour < debut or jour > fin:
            rejetees.append(f"HORS_TRANCHE:{item}")
        else:
            valides.add(jour.isoformat())
    return sorted(valides), rejetees


def preparer_rapport(
    rapport: object,
    tranche: object,
    *,
    tranche_data_identity: str | None = None,
    champs_mesures: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(rapport, Mapping) or _bornes(tranche) is None:
        return None, "RAPPORT_OU_TRANCHE_ILLISIBLE"
    bornes = _bornes(tranche)
    assert bornes is not None
    if "tranche" in rapport and _bornes(rapport.get("tranche")) != bornes:
        return None, "TRANCHE_SOURCE_INATTENDUE"
    if "tranche_id" in rapport and rapport.get("tranche_id") != identifiant_tranche(bornes):
        return None, "IDENTITE_TRANCHE_SOURCE_INVALIDE"
    source_identity = rapport.get("tranche_data_identity")
    if source_identity is not None and source_identity != tranche_data_identity:
        return None, "IDENTITE_DONNEES_SOURCE_INATTENDUE"
    status = rapport.get("status")
    if not isinstance(status, str) or status.strip().upper() not in ORDRE_DES_ETATS:
        return None, "STATUT_RAPPORT_INVALIDE"
    candidates = rapport.get("candidates_tested")
    if candidates is not None and (type(candidates) is not int or candidates < 0):
        return None, "CANDIDATES_TESTED_INVALIDE"
    normalized_status = status.strip().upper()
    if normalized_status in {"REJECTED", "UNMEASURABLE"} and not str(
        rapport.get("reason") or ""
    ).strip():
        return None, "MOTIF_RAPPORT_ABSENT"
    coverage = rapport.get("signal_coverage")
    if coverage is not None and not isinstance(coverage, Mapping):
        return None, "SIGNAL_COVERAGE_ILLISIBLE"
    if isinstance(coverage, Mapping) and "utc_days" in coverage:
        days, invalid_days = jours_valides_dans_tranche(coverage.get("utc_days"), bornes)
        if invalid_days:
            return None, "JOURNEES_UTC_INVALIDES"
        coverage = {**coverage, "utc_days": days}
    for champ in set(champs_mesures) | {"net_pnl_usd"}:
        if champ in rapport and rapport[champ] is not None:
            if _finite_measure(rapport[champ]) is None:
                return None, f"MESURE_INVALIDE:{champ}"
    if "verdict_partiel" in rapport and type(rapport["verdict_partiel"]) is not bool:
        return None, "VERDICT_PARTIEL_INVALIDE"
    if rapport.get("paper_read_only") is False or rapport.get("real_execution") is True:
        return None, "CONTRAT_PAPER_INVALIDE"
    prepared = dict(rapport)
    if coverage is not None:
        prepared["signal_coverage"] = coverage
    prepared.update(
        {
            "receipt_schema": RAPPORT_SCHEMA,
            "tranche": list(bornes),
            "tranche_id": identifiant_tranche(bornes),
        }
    )
    if tranche_data_identity is not None:
        prepared["tranche_data_identity"] = str(tranche_data_identity)
    return prepared, None


def valider_rapport(
    rapport: object,
    tranche_attendue: object,
    *,
    identite_donnees_attendue: str | None = None,
    champs_mesures: Sequence[str] = (),
) -> str | None:
    bornes = _bornes(tranche_attendue)
    if not isinstance(rapport, Mapping) or bornes is None:
        return "RAPPORT_OU_TRANCHE_ILLISIBLE"
    if rapport.get("receipt_schema") != RAPPORT_SCHEMA:
        return "SCHEMA_RECU_INVALIDE"
    if _bornes(rapport.get("tranche")) != bornes:
        return "TRANCHE_RAPPORT_INATTENDUE"
    if rapport.get("tranche_id") != identifiant_tranche(bornes):
        return "IDENTITE_TRANCHE_INVALIDE"
    source_identity = rapport.get("tranche_data_identity")
    if (
        not isinstance(source_identity, str)
        or len(source_identity) != 64
        or any(char not in "0123456789abcdef" for char in source_identity)
    ):
        return "IDENTITE_DONNEES_TRANCHE_ABSENTE_OU_INVALIDE"
    if identite_donnees_attendue is not None and (
        rapport.get("tranche_data_identity") != identite_donnees_attendue
    ):
        return "IDENTITE_DONNEES_TRANCHE_INVALIDE"
    status = rapport.get("status")
    if not isinstance(status, str) or status.strip().upper() not in ORDRE_DES_ETATS:
        return "STATUT_RAPPORT_INVALIDE"
    candidates = rapport.get("candidates_tested")
    if candidates is not None and (type(candidates) is not int or candidates < 0):
        return "CANDIDATES_TESTED_INVALIDE"
    if status.strip().upper() in {"REJECTED", "UNMEASURABLE"} and not str(
        rapport.get("reason") or ""
    ).strip():
        return "MOTIF_RAPPORT_ABSENT"
    coverage = rapport.get("signal_coverage")
    if coverage is not None and not isinstance(coverage, Mapping):
        return "SIGNAL_COVERAGE_ILLISIBLE"
    if isinstance(coverage, Mapping) and "utc_days" in coverage:
        _, invalid_days = jours_valides_dans_tranche(coverage.get("utc_days"), bornes)
        if invalid_days:
            return "JOURNEES_UTC_INVALIDES"
    for champ in set(champs_mesures) | {"net_pnl_usd"}:
        if champ in rapport and rapport[champ] is not None:
            if _finite_measure(rapport[champ]) is None:
                return f"MESURE_INVALIDE:{champ}"
    if "verdict_partiel" in rapport and type(rapport["verdict_partiel"]) is not bool:
        return "VERDICT_PARTIEL_INVALIDE"
    if rapport.get("paper_read_only") is False or rapport.get("real_execution") is True:
        return "CONTRAT_PAPER_INVALIDE"
    return None


def couverture(tranches: Sequence[object]) -> dict[str, Any]:
    """Les tranches couvrent-elles un intervalle continu, sans trou ni recouvrement ?

    Un trou laisserait croire qu'une période a été évaluée à zéro alors qu'elle n'a pas été lue ; un
    recouvrement compterait deux fois les mêmes signaux. Les deux sont nommés, pas corrigés.
    """
    bornes = [_bornes(t) for t in tranches]
    if not bornes or any(b is None for b in bornes):
        return {
            "continue": False, "raison": "TRANCHE_ILLISIBLE",
            "tranches_illisibles": [i for i, b in enumerate(bornes) if b is None],
            "etendue_ms": 0, "trous": [], "recouvrements": [],
        }
    ordonnees = sorted(bornes)  # type: ignore[arg-type]
    trous: list[list[int]] = []
    recouvrements: list[list[int]] = []
    for (d1, f1), (d2, _f2) in zip(ordonnees, ordonnees[1:], strict=False):
        if d2 <= f1:
            recouvrements.append([d2, f1])
        elif d2 > f1 + 1:
            trous.append([f1 + 1, d2 - 1])
    etendue = sum(fin - debut + 1 for debut, fin in ordonnees)
    return {
        "continue": not trous and not recouvrements,
        "raison": None if not trous and not recouvrements
        else ("TROU" if trous else "RECOUVREMENT"),
        "tranches_illisibles": [],
        "etendue_ms": etendue,
        "trous": trous,
        "recouvrements": recouvrements,
        "premier_ms": ordonnees[0][0],
        "dernier_ms": ordonnees[-1][1],
    }


def unir_les_jours(
    rapports: Iterable[Mapping[str, Any]],
    *,
    tranches_par_rapport: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    """Les jours UTC distincts de toutes les tranches, en UNION.

    Les sommer compterait deux fois un jour présent dans deux tranches, et c'est exactement ce que
    le seuil du labo (six journées distinctes) ne doit pas pouvoir franchir par découpage.
    """
    jours: set[str] = set()
    sans = illisibles = hors_tranche = 0
    sans_signaux = 0
    for index, rapport in enumerate(rapports):
        couv = rapport.get("signal_coverage")
        liste = couv.get("utc_days") if isinstance(couv, Mapping) else None
        if not isinstance(liste, (list, tuple)):
            sans += 1
            continue
        if not liste:
            # Une liste vide explicitement mesurée signifie zéro jour avec signal,
            # pas une couverture absente. Le seuil de jours échouera séparément.
            sans_signaux += 1
            continue
        tranche = (
            tranches_par_rapport.get(str(index))
            if tranches_par_rapport is not None
            else rapport.get("tranche")
        )
        if tranche is None:
            valid: set[str] = set()
            invalid: list[str] = []
            for item in liste:
                parsed = _jour_utc(item)
                if parsed is None:
                    invalid.append(str(item))
                else:
                    valid.add(parsed.isoformat())
        else:
            values, invalid = jours_valides_dans_tranche(liste, tranche)
            valid = set(values)
        illisibles += sum(1 for item in invalid if not item.startswith("HORS_TRANCHE:"))
        hors_tranche += len(invalid) - sum(
            1 for item in invalid if not item.startswith("HORS_TRANCHE:")
        )
        jours.update(valid)
    return {
        "jours": sorted(jours),
        "distincts": len(jours),
        "tranches_sans_jours_declares": sans,
        "tranches_sans_signaux": sans_signaux,
        "jours_illisibles": illisibles,
        "jours_hors_tranche": hors_tranche,
    }


def _marquer_incomplet(mesure: dict[str, Any], tranches_sans_rapport: int) -> dict[str, Any]:
    """Une mesure calculee sur des rapports PRESENTS ignore les tranches qui n'en ont pas rendu.

    `sommer` et `ratio_global` ne voient que ce qu'on leur donne : si une tranche entiere a echoue,
    ils annoncent `complet` / `mesurable` en toute bonne foi, et c'est le trou qui devient un zero.
    Seul `combiner` sait combien de tranches etaient ATTENDUES, donc c'est lui qui invalide.

    Defaut trouve le 18/11/2026 par un test ecrit pour ce piege, dans mon propre module : une
    tranche levant `MemoryError` laissait un total declare complet.
    """
    if tranches_sans_rapport <= 0:
        return mesure
    marquee = dict(mesure)
    marquee["tranches_sans_rapport"] = tranches_sans_rapport
    if "complet" in marquee:
        marquee["complet"] = False
    if "mesurable" in marquee:
        marquee["mesurable"] = False
    if "taux" in marquee:
        marquee["taux"] = None
    marquee["raison"] = "TRANCHE_SANS_RAPPORT"
    return marquee


def combiner(
    rapports: Sequence[Mapping[str, Any]],
    *,
    tranches: Sequence[object],
    additifs: Sequence[str] = (),
    ratios: Sequence[tuple[str, str]] = (),
    jours_minimum: int | None = None,
    identites_tranches: Mapping[tuple[int, int], str] | None = None,
) -> dict[str, Any]:
    """L'agrégat complet : verdict, couverture, totaux et taux, chacun avec son périmètre.

    `exploitable` ne devient vrai que si la couverture est continue, que chaque tranche a rendu
    un rapport, ET que l'union des journées UTC atteint `jours_minimum`. Un agrégat non
    exploitable est rendu quand même — avec sa raison — parce que le cacher reviendrait à laisser
    l'appelant inventer le total lui-même.

    `jours_minimum` EST LE SEUIL DU LABO, APPLIQUÉ ICI. Une tranche de quelques heures ne couvre
    jamais six journées : la porte du labo a donc été déplacée au niveau de l'ensemble, et c'est ce
    paramètre qui la referme. Sans lui, les tranches exploreraient et personne ne vérifierait que
    l'ensemble couvre assez de jours — un desserrage sans contrepartie.
    """
    bornes_plan = [_bornes(tranche) for tranche in tranches]
    plan_unique = (
        bool(bornes_plan)
        and all(borne is not None for borne in bornes_plan)
        and len(set(bornes_plan)) == len(bornes_plan)
    )
    couv = couverture(tranches)
    plan = [borne for borne in bornes_plan if borne is not None]
    plan_set = set(plan)
    groupes: dict[tuple[int, int], list[Mapping[str, Any]]] = {}
    hors_plan = invalides = rapports_illisibles = 0
    for rapport in rapports:
        if not isinstance(rapport, Mapping):
            rapports_illisibles += 1
            continue
        identite = _bornes(rapport.get("tranche"))
        if identite is None:
            invalides += 1
            continue
        if identite not in plan_set:
            hors_plan += 1
            continue
        groupes.setdefault(identite, []).append(rapport)
    doublons = sum(max(0, len(lignes) - 1) for lignes in groupes.values())
    acceptes: dict[tuple[int, int], Mapping[str, Any]] = {}
    erreurs_recu: list[dict[str, Any]] = []
    for identite, lignes in groupes.items():
        if len(lignes) != 1:
            continue
        attendu = (
            identites_tranches.get(identite)
            if identites_tranches is not None
            else None
        )
        champs_mesures = tuple(dict.fromkeys(
            (*additifs, *(champ for ratio in ratios for champ in ratio))
        ))
        erreur = valider_rapport(
            lignes[0], identite, identite_donnees_attendue=attendu,
            champs_mesures=champs_mesures,
        )
        if erreur is not None:
            invalides += 1
            erreurs_recu.append({"tranche": list(identite), "raison": erreur})
        else:
            acceptes[identite] = lignes[0]
    manquantes = [tranche for tranche in plan if tranche not in acceptes]
    manquants = len(manquantes)
    rapports_valides = [acceptes[tranche] for tranche in plan if tranche in acceptes]
    correspondance_exacte = bool(
        plan_unique
        and len(acceptes) == len(plan)
        and hors_plan == 0
        and doublons == 0
        and invalides == 0
        and rapports_illisibles == 0
    )
    raisons_preuve: list[str] = []
    if not plan_unique:
        raisons_preuve.append("PLAN_TRANCHE_INVALIDE_OU_DUPLIQUE")
    if manquants:
        raisons_preuve.append("TRANCHE_SANS_RAPPORT")
    if hors_plan:
        raisons_preuve.append("RAPPORT_HORS_PLAN")
    if doublons:
        raisons_preuve.append("RAPPORT_DUPLIQUE")
    if invalides or rapports_illisibles:
        raisons_preuve.append("RAPPORT_INVALIDE")
    if not couv["continue"]:
        raisons_preuve.append("COUVERTURE_PLAN_INVALIDE")

    rapports_partiels = sum(
        1 for rapport in rapports_valides if rapport.get("verdict_partiel") is True
    )
    if rapports_partiels:
        raisons_preuve.append("RAPPORTS_PARTIELS")
    alignment_invalid: list[dict[str, Any]] = []
    for rapport in rapports_valides:
        if ("temporally_aligned_add_signals", "entries") not in ratios:
            break
        aligned = rapport.get("temporally_aligned_add_signals")
        entries = rapport.get("entries")
        if (
            type(aligned) is not int
            or type(entries) is not int
            or aligned < 0
            or entries < 0
            or aligned > entries
        ):
            alignment_invalid.append(
                {"tranche": rapport.get("tranche"), "alignes": aligned, "entries": entries}
            )
    if alignment_invalid:
        raisons_preuve.append("COMPTEURS_ALIGNEMENT_INVALIDES")

    identity_by_index = {
        str(index): rapport.get("tranche")
        for index, rapport in enumerate(rapports_valides)
    }
    jours = unir_les_jours(
        rapports_valides, tranches_par_rapport=identity_by_index
    )
    couverture_jours_complete = (
        len(rapports_valides) == len(plan)
        and jours["tranches_sans_jours_declares"] == 0
        and jours["jours_illisibles"] == 0
        and jours["jours_hors_tranche"] == 0
    )
    if not couverture_jours_complete:
        raisons_preuve.append("COUVERTURE_JOURNEES_INCOMPLETE")
    sortie: dict[str, Any] = {
        "schema": SCHEMA,
        "tranches_demandees": len(tranches),
        "rapports_recus": len(rapports),
        "rapports_valides": len(rapports_valides),
        "tranches_sans_rapport": manquants,
        "tranches_manquantes": [list(tranche) for tranche in manquantes],
        "rapports_hors_plan": hors_plan,
        "rapports_dupliques": doublons,
        "rapports_illisibles": rapports_illisibles,
        "rapports_invalides": invalides,
        "erreurs_recu": erreurs_recu,
        "correspondance_plan_rapports_exacte": correspondance_exacte,
        "couverture": couv,
        "verdict": verdict_global(rapports_valides),
        "jours": jours,
        "totaux": {
            cle: _marquer_incomplet(sommer(rapports_valides, cle), manquants)
            for cle in additifs
        },
        "taux": {
            f"{num}/{den}": _marquer_incomplet(
                ratio_global(rapports_valides, numerateur=num, denominateur=den), manquants
            )
            for num, den in ratios
        },
        "paper_read_only": True,
        "real_execution": False,
    }
    partiels = rapports_partiels
    essais = sommer(rapports_valides, "candidates_tested")
    sortie["rapports_partiels"] = partiels
    sortie["essais_totaux"] = essais["total"]
    measures_complete = (
        essais["complet"]
        and all(value.get("complet") is True for value in sortie["totaux"].values())
        and all(value.get("mesurable") is True for value in sortie["taux"].values())
    )
    if not measures_complete and (additifs or ratios):
        raisons_preuve.append("MESURES_ESSENTIELLES_INCOMPLETES")
    sortie["preuve_possible"] = (
        not raisons_preuve
        and measures_complete
        and correspondance_exacte
        and couverture_jours_complete
        and rapports_partiels == 0
    )
    sortie["raisons_preuve_impossible"] = list(dict.fromkeys(raisons_preuve))
    if not sortie["preuve_possible"]:
        sortie["raison_preuve_impossible"] = (
            sortie["raisons_preuve_impossible"][0]
            if sortie["raisons_preuve_impossible"]
            else "MESURES_ESSENTIELLES_INCOMPLETES"
        )
    if not correspondance_exacte:
        sortie["verdict"] = {
            **sortie["verdict"],
            "status": ETAT_PAR_DEFAUT,
            "reason": sortie["raison_preuve_impossible"],
            "tranche_la_plus_faible": None,
        }
    assez_de_jours = (
        jours_minimum is None
        or (
            not jours["tranches_sans_jours_declares"]
            and jours["distincts"] >= int(jours_minimum)
        )
    )
    sortie["jours_minimum"] = jours_minimum
    sortie["assez_de_jours"] = bool(assez_de_jours)
    sortie["exploitable"] = bool(
        plan
        and correspondance_exacte
        and couv["continue"]
        and assez_de_jours
        and measures_complete
        and couverture_jours_complete
        and rapports_partiels == 0
        and not alignment_invalid
    )
    if not sortie["exploitable"]:
        sortie["raison_non_exploitable"] = (
            "AUCUNE_TRANCHE" if not plan
            else "TRANCHE_SANS_RAPPORT" if manquants > 0
            else "RAPPORTS_HORS_PLAN" if hors_plan
            else "RAPPORT_DUPLIQUE" if doublons
            else "RAPPORT_INVALIDE" if invalides or rapports_illisibles
            else couv["raison"] if not couv["continue"]
            else "JOURNEES_INSUFFISANTES" if not assez_de_jours
            else "RAPPORTS_PARTIELS" if rapports_partiels
            else "COUVERTURE_JOURNEES_INCOMPLETE" if not couverture_jours_complete
            else "COMPTEURS_ALIGNEMENT_INVALIDES" if alignment_invalid
            else "MESURES_ESSENTIELLES_INCOMPLETES"
        )
    return sortie


__all__ = [
    "SCHEMA", "ORDRE_DES_ETATS", "ETAT_PAR_DEFAUT",
    "verdict_global", "sommer", "ratio_global", "couverture", "unir_les_jours", "combiner",
]
