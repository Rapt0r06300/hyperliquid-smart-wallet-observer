"""LE BANC D'ESSAI DE L'IA DU LABO : noter une facon de questionner le modele local, sur la vraie tache. PAPER.

POURQUOI. Florent, le 3/12/2026 : « je pense que la l'ia n'est vraiment pas performante, ameliore la le maximum
possible pour un pnl ultra positif », puis « on ameliore celui qu'on a ! » (pas d'autre modele : la place manque).
On ameliore donc la consigne et les reglages de ``qwen3:8b``, et on ne garde un changement que s'il se MESURE meilleur.

CE QUE LE BANC FAIT. Il donne au modele la vraie consigne du labo (vraies lecons, vrais meilleurs essais du corpus en
cours), sous plusieurs variantes, trois fois chacune, et note chaque reponse :
  * valides      : part des propositions qui tiennent dans le domaine du moteur (les autres sont refusees) ;
  * distinctes   : part de propositions differentes les unes des autres ;
  * meilleur groupe : quand un reglage a un effet NET, part des propositions qui restent dans son meilleur groupe ;
  * hors muets   : part qui evite les valeurs qui ne produisent presque aucun trade ;
  * variete      : sur les reglages sans effet net, part des valeurs possibles reellement essayees ;
  * chemin       : 0 = comme le hasard, 1 = la valeur que les essais preferent, sur chaque reglage propose.
La note d'ensemble exige d'abord des propositions valides et distinctes, puis pese la qualite et la variete.

CE QUE LE BANC NE DIT PAS. Il mesure si l'IA lit bien les lecons du labo et suit sa consigne : la condition pour etre
utile. Il ne dit pas si ses essais rapportent : cela, seul le labo le mesure, lot apres lot (carnet du labo).
Aucun ordre, aucune cle ; le modele ne parle qu'a la machine et s'eteint apres le banc.

    python tools/labo_ia_banc.py --mesurer            (une quinzaine de minutes, carte graphique)
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

SORTIE = Path("runtime") / "reports" / "labo_ia"
GRAINES = (1, 2, 3)
#: Les facons de questionner comparees. « actuel » = la consigne en service ; les autres changent la derniere consigne.
VARIANTES: tuple[dict[str, Any], ...] = (
    {"nom": "en service (réflexion, température 0,7)", "reflexion": True, "temperature": 0.7, "style": "actuel"},
    {"nom": "plus sage (réflexion, température 0,3)", "reflexion": True, "temperature": 0.3, "style": "actuel"},
    {"nom": "sans réflexion (température 0,7)", "reflexion": False, "temperature": 0.7, "style": "actuel"},
    {"nom": "la raison d'abord (réflexion, température 0,5)", "reflexion": True, "temperature": 0.5, "style": "raison"},
    {"nom": "variantes des meilleurs essais, un réglage à la fois (réflexion, température 0,3)", "reflexion": True,
     "temperature": 0.3, "style": "voisinage"},
)
#: PÉRIMÉ (3/12/2026, 15:40) : le banc mesure désormais les consignes du labo lui-même (`labo_cerveau_textes.STYLES`),
#: sans quoi la façon adoptée ne serait pas celle qui a été mesurée. Gardé pour relire les bancs d'avant
#: (`runtime/reports/labo_ia/BANC_20261203_011201.json` a été mesuré avec ces textes, identiques à STYLES).
CONSIGNES = {
    "raison": ("CONSIGNE. Propose {n} combinaisons DIFFÉRENTES : pour chaque réglage, UNE valeur exacte de sa liste. Pour chacune, "
               "écris D'ABORD dans « raison », en une courte phrase, de quel meilleur essai tu pars et ce que tu changes, PUIS les "
               "valeurs. Pour les réglages à différence nette, reste dans le meilleur groupe. N'utilise jamais une valeur qui ne "
               "produit presque aucun trade. Dans « idee », dis en une phrase ce que tu cherches."),
    "voisinage": ("CONSIGNE. Propose {n} combinaisons DIFFÉRENTES en partant des MEILLEURS ESSAIS ci-dessus : recopie le n° 1 en "
                  "changeant UN SEUL réglage (une valeur voisine dans sa liste), puis encore le n° 1 en changeant un AUTRE réglage, "
                  "puis fais de même avec le n° 2, le n° 3, et ainsi de suite. Pour un réglage à différence nette, ne sors pas du "
                  "meilleur groupe. N'utilise jamais une valeur qui ne produit presque aucun trade. Dans « idee », dis en une phrase "
                  "ce que tu cherches."),
}


# ====================================================================================== les notes (pures)
def _muettes(lecons: Mapping[str, Mapping[str, Any]], seuil: float, essayes_min: int) -> dict[str, set[Any]]:
    return {nom: {valeur for groupe in lecon.get("groupes") or [] if (groupe.get("sans_resultat") or 0.0) >= seuil
                  and int(groupe.get("essayes") or 0) >= essayes_min for valeur in groupe["valeurs"]}
            for nom, lecon in lecons.items()}


def part_dans_le_meilleur_groupe(propositions: Sequence[Mapping[str, Any]], lecons: Mapping[str, Mapping[str, Any]]) -> float | None:
    """Quand un reglage a un effet NET, la part des propositions qui prennent sa valeur dans le meilleur groupe."""
    dedans = total = 0
    for proposition in propositions:
        for nom, valeur in proposition.items():
            lecon = lecons.get(nom)
            if lecon and lecon.get("net"):
                total += 1
                dedans += valeur in lecon["groupes"][lecon["meilleur"]]["valeurs"]
    return dedans / total if total else None


def part_hors_des_groupes_muets(propositions: Sequence[Mapping[str, Any]], lecons: Mapping[str, Mapping[str, Any]], *,
                                seuil: float = 0.5, essayes_min: int = 5) -> float | None:
    """La part des propositions qui n'utilisent AUCUNE valeur ne produisant presque aucun trade."""
    if not propositions:
        return None
    muettes = _muettes(lecons, seuil, essayes_min)
    saines = sum(1 for proposition in propositions
                 if not any(valeur in muettes.get(nom, ()) for nom, valeur in proposition.items()))
    return saines / len(propositions)


def variete(propositions: Sequence[Mapping[str, Any]], lecons: Mapping[str, Mapping[str, Any]],
            domaines: Mapping[str, Sequence[Any]]) -> float | None:
    """Sur les reglages SANS effet net : valeurs differentes essayees / valeurs qu'on pouvait essayer (moyenne)."""
    parts = []
    for nom in sorted({nom for proposition in propositions for nom in proposition}):
        if (lecons.get(nom) or {}).get("net") or nom not in domaines:
            continue
        vues = {proposition[nom] for proposition in propositions if nom in proposition}
        parts.append(len(vues) / min(len(domaines[nom]), len(propositions)))
    return statistics.fmean(parts) if parts else None


def chemin_vers_le_meilleur(propositions: Sequence[Mapping[str, Any]], profil: Mapping[str, Sequence[float]],
                            domaines: Mapping[str, Sequence[Any]]) -> float | None:
    """0 = les propositions valent le hasard ; 1 = elles prennent, sur chaque reglage, la valeur que les essais
    preferent (le penchant le plus haut du profil appris). Negatif : pire que le hasard."""
    gagne = possible = 0.0
    for proposition in propositions:
        for nom, valeur in proposition.items():
            if nom not in profil or nom not in domaines or valeur not in domaines[nom]:
                continue
            penchants = list(profil[nom])
            base = statistics.fmean(penchants)
            gagne += penchants[list(domaines[nom]).index(valeur)] - base
            possible += max(penchants) - base
    return gagne / possible if possible > 1e-12 else None


def resumer(appels: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """La moyenne des appels d'une meme facon de questionner."""
    if not appels:
        return {"appels": 0}
    demandees = sum(int(a["demandees"]) for a in appels) or 1

    def moyenne(cle: str) -> float | None:
        valeurs = [float(a[cle]) for a in appels if a.get(cle) is not None]
        return statistics.fmean(valeurs) if valeurs else None

    valides = sum(int(a["valides"]) for a in appels) / demandees
    distinctes = sum(int(a["distinctes"]) for a in appels) / demandees
    return {"appels": len(appels),
            "appels_mesurables": sum(1 for a in appels if a.get("reponse_forme_valide") is True),
            "valides": min(1.0, max(0.0, valides)),
            "distinctes": min(1.0, max(0.0, distinctes)),
            "hors_quota": sum(max(0, int(a.get("rendues") or 0) - int(a["demandees"])) for a in appels),
            "meilleur_groupe": moyenne("meilleur_groupe"), "hors_muets": moyenne("hors_muets"), "variete": moyenne("variete"),
            "chemin": moyenne("chemin"), "duree_s": moyenne("duree_s"), "muets": sum(1 for a in appels if not int(a["valides"]))}


def note_d_ensemble(resume: Mapping[str, Any]) -> float:
    """Une seule note pour classer les facons de questionner : des propositions valides et distinctes d'abord, puis
    la qualite (meilleur groupe, hors muets, chemin) pour 60 % et la variete pour 40 %."""
    if not resume.get("appels"):
        return 0.0
    qualites = [v for v in (resume.get("meilleur_groupe"), resume.get("hors_muets"),
                            None if resume.get("chemin") is None else max(0.0, float(resume["chemin"]))) if v is not None]
    qualite = statistics.fmean(qualites) if qualites else 0.0
    fiables = 1.0 - int(resume.get("muets") or 0) / int(resume["appels"])
    return float(resume.get("valides") or 0.0) * float(resume.get("distinctes") or 0.0) * fiables * (
        0.6 * qualite + 0.4 * float(resume.get("variete") or 0.0))


# ====================================================================================== le banc (appelle le modele)
def _messages(base: list[dict[str, str]], style: str, combien: int) -> list[dict[str, str]]:
    if style == "actuel":
        return base
    lignes = base[-1]["content"].split("\n")
    rang = max(i for i, ligne in enumerate(lignes) if ligne.startswith("CONSIGNE."))
    return [*base[:-1], {"role": "user", "content": "\n".join([*lignes[:rang], CONSIGNES[style].format(n=combien)])}]


def _schema(base: Mapping[str, Any], style: str) -> dict[str, Any]:
    if style != "raison":
        return dict(base)
    schema = json.loads(json.dumps(base))
    element = schema["properties"]["propositions"]["items"]
    element["properties"] = {"raison": {"type": "string"}, **element["properties"]}
    element["required"] = ["raison", *element["required"]]
    return schema


def _propositions_reponse(
    reponse: Any,
    noms: Sequence[str],
    domaines: Mapping[str, Sequence[Any]],
    cerveau: Any,
) -> tuple[list[dict[str, Any]], int, int, bool]:
    """Validate the outer response before counting or scoring its proposals."""
    if not isinstance(reponse, Mapping) or not isinstance(reponse.get("propositions"), list):
        return [], 0, 0, False
    valides, refusees = cerveau.propositions_valides(reponse, noms, domaines)
    if not isinstance(valides, list) or isinstance(refusees, bool) or not isinstance(refusees, int):
        return [], 0, len(reponse["propositions"]), False
    return valides, refusees, len(reponse["propositions"]), True


#: Une facon n'est adoptee que si sa note depasse celle en service d'au moins cette marge (trois appels, c'est peu).
MARGE_D_ADOPTION = 0.02


def _cle(facon: Mapping[str, Any]) -> tuple[Any, float, bool]:
    return facon.get("style"), float(facon.get("temperature") or 0.0), bool(facon.get("reflexion"))


def _unite_finie(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and 0.0 <= number <= 1.0 else None


def _note_reproductible(resultat: Mapping[str, Any]) -> float | None:
    """Accept only a bounded score that can be recomputed from a measured receipt."""
    resume = resultat.get("resume")
    if not isinstance(resume, Mapping):
        return None
    appels, mesurables, muets = resume.get("appels"), resume.get("appels_mesurables"), resume.get("muets")
    if (
        not isinstance(appels, int) or isinstance(appels, bool) or appels <= 0
        or not isinstance(mesurables, int) or isinstance(mesurables, bool) or not 1 <= mesurables <= appels
        or not isinstance(muets, int) or isinstance(muets, bool) or not 0 <= muets <= appels
    ):
        return None
    for field in ("valides", "distinctes"):
        if _unite_finie(resume.get(field)) is None:
            return None
    for field in ("meilleur_groupe", "hors_muets", "variete"):
        value = resume.get(field)
        if value is not None and _unite_finie(value) is None:
            return None
    chemin = resume.get("chemin")
    if chemin is not None:
        if isinstance(chemin, bool):
            return None
        try:
            if not math.isfinite(float(chemin)):
                return None
        except (TypeError, ValueError, OverflowError):
            return None
    note = _unite_finie(resultat.get("note"))
    if note is None:
        return None
    try:
        recomputed = note_d_ensemble(resume)
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None
    if not math.isfinite(recomputed) or not math.isclose(note, recomputed, rel_tol=0.0, abs_tol=1e-9):
        return None
    return note


def _cle_valide(facon: Any) -> tuple[str, float, bool] | None:
    if not isinstance(facon, Mapping) or not isinstance(facon.get("style"), str):
        return None
    styles_connus = {str(v.get("style")) for v in VARIANTES} | set(CONSIGNES)
    if facon["style"] not in styles_connus:
        return None
    temperature = facon.get("temperature")
    if isinstance(temperature, bool):
        return None
    try:
        temperature = float(temperature)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(temperature) or not 0.0 <= temperature <= 1.5 or not isinstance(facon.get("reflexion"), bool):
        return None
    return facon["style"], temperature, facon["reflexion"]


def _evaluer_file_labo(
    cerveau: Any,
    propositions: Sequence[Mapping[str, Any]],
    *,
    lecons: Mapping[str, Mapping[str, Any]],
    essais: Sequence[Mapping[str, Any]],
    passe: Sequence[tuple[Sequence[Mapping[str, Any]], float]],
    domaines: Mapping[str, Sequence[Any]],
    tirage: Any,
    taille: int,
    resultats_des_sources: Mapping[str, Mapping[str, Any]],
    exclus_du_jugement: set[int],
    graine: int,
    voisins_geles: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Measure domain-valid ideas through the same lesson guard and lot composer."""
    gardees, rejetees_garde = cerveau.filtrer_selon_les_lecons(propositions, lecons)
    plan = cerveau.composer_le_lot(
        essais=essais,
        passe=passe,
        domaines=domaines,
        tirage=tirage,
        taille=taille,
        resultats_des_sources=resultats_des_sources,
        exclus_du_jugement=exclus_du_jugement,
        propositions_ia=gardees,
        graine=graine,
        voisins_geles=voisins_geles,
    )
    parts = plan.get("parts") if isinstance(plan, Mapping) else None
    ia = plan.get("ia") if isinstance(plan, Mapping) else None
    if not isinstance(parts, Mapping) or not isinstance(ia, Mapping):
        raise ValueError("le compositeur n'a pas rendu les comptes du lot")
    budget = parts.get("ia")
    retenues = ia.get("retenues")
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in (budget, retenues)):
        raise ValueError("budget ou retenues IA invalides dans le reçu du lot")
    if not isinstance(rejetees_garde, int) or isinstance(rejetees_garde, bool) or not 0 <= rejetees_garde <= len(propositions):
        raise ValueError("compte de rejets du garde invalide")
    proposition_budgetee = min(len(gardees), budget)
    if retenues > proposition_budgetee:
        raise ValueError("le compositeur déclare plus de propositions retenues que le budget")
    return {
        "propositions_conformes_domaine": len(propositions),
        "gardees_par_le_garde": len(gardees),
        "rejetees_par_le_garde": rejetees_garde,
        "budget_ia_du_lot": budget,
        "propositions_jouables_au_budget": proposition_budgetee,
        "retenues_dans_le_lot": retenues,
        "part_jouable": (retenues / proposition_budgetee if proposition_budgetee else None),
        "part_du_lot": (retenues / taille if taille > 0 else None),
    }


def _interpreter_classement(resultats: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    mesurats = [r for r in resultats if _note_reproductible(r) is not None]
    if not mesurats:
        return {"statut": "UNMEASURABLE", "raison": "aucun score reproductible"}
    if len(mesurats) < 2:
        return {"statut": "INSUFFICIENT_COMPARISON", "raison": "moins de deux variantes mesurables"}
    notes = [_note_reproductible(r) for r in mesurats]
    assert all(note is not None for note in notes)
    if max(notes) - min(notes) <= 1e-12:
        return {"statut": "NO_DISCRIMINATING_SCORE", "raison": "toutes les variantes mesurables ont la même note"}
    meilleure = max(mesurats, key=lambda r: float(r["note"]))
    return {"statut": "RANKED", "variante": meilleure["variante"], "note": meilleure["note"]}


def facon_a_adopter(resultats: Sequence[Mapping[str, Any]], en_service: Mapping[str, Any], *,
                    marge: float = MARGE_D_ADOPTION) -> dict[str, Any] | None:
    """La facon de questionner a mettre en service, ou ``None`` s'il n'y a pas de raison mesuree de changer : celle en
    service doit avoir ete mesuree dans le meme banc, et la meilleure doit la battre d'au moins ``marge``."""
    cle_service = _cle_valide(en_service)
    if cle_service is None or isinstance(marge, bool):
        return None
    try:
        marge = float(marge)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(marge) or marge < 0.0:
        return None
    notes: dict[tuple[str, float, bool], float] = {}
    for resultat in resultats:
        if not isinstance(resultat, Mapping):
            continue
        cle = _cle_valide(resultat.get("variante"))
        note = _note_reproductible(resultat)
        if cle is None or note is None:
            continue
        if cle in notes and not math.isclose(notes[cle], note, rel_tol=0.0, abs_tol=1e-9):
            return None
        notes[cle] = note
    actuelle = notes.get(cle_service)
    if actuelle is None:
        return None
    mesurats = [r for r in resultats if isinstance(r, Mapping)
                and _cle_valide(r.get("variante")) is not None and _note_reproductible(r) is not None]
    if not mesurats:
        return None
    meilleure = max(mesurats, key=lambda r: float(r["note"]))
    if _cle_valide(meilleure["variante"]) == cle_service or float(meilleure["note"]) < actuelle + marge:
        return None
    variante = meilleure["variante"]
    return {"style": variante["style"], "temperature": float(variante["temperature"]), "reflexion": bool(variante["reflexion"])}


def variantes_a_mesurer(en_service: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Les façons comparées, celle en service toujours comprise (ajoutée en tête si elle n'est pas déjà dans la liste)."""
    variantes = [dict(v) for v in VARIANTES]
    if not any(_cle(v) == _cle(en_service) for v in variantes):
        variantes.insert(0, {"nom": f"en service ({'réflexion, ' if en_service.get('reflexion') else 'sans réflexion, '}"
                                    f"température {float(en_service.get('temperature') or 0):.1f})".replace(".", ","),
                             "style": en_service.get("style"), "temperature": float(en_service.get("temperature") or 0.0),
                             "reflexion": bool(en_service.get("reflexion"))})
    return variantes


def ecrire_le_reglage(racine: Path, choix: Mapping[str, Any], *, note: float, banc_json: str, modele: str) -> Path:
    """Met en service une façon de questionner : écrit le fichier que le cerveau relit à chaque lot (écriture atomique)."""
    import labo_cerveau as cerveau

    fichier = Path(racine) / cerveau.REGLAGE
    fichier.parent.mkdir(parents=True, exist_ok=True)
    provisoire = fichier.with_name(fichier.name + ".tmp")
    provisoire.write_text(json.dumps({**dict(choix), "note": note, "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                      "modele": modele, "banc": str(banc_json),
                                      "a_lire": "Façon de questionner l'IA du labo, choisie par le banc d'essai "
                                                "(tools/labo_ia_banc.py --mesurer --adopter). Relue par le cerveau à chaque lot."},
                                     ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    provisoire.replace(fichier)
    return fichier


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Le banc d'essai de l'IA du labo : noter des facons de questionner le modele local.")
    ap.add_argument("--mesurer", action="store_true", required=True)
    ap.add_argument("--root", type=Path, default=RACINE)
    ap.add_argument("--combien", type=int, default=16)
    ap.add_argument("--taille-lot", type=int, default=64,
                    help="budget d'essais du lot utilise pour mesurer les propositions réellement jouables")
    ap.add_argument("--adopter", action="store_true",
                    help="mettre en service la meilleure façon si elle bat nettement celle en service (docs/labo/REGLAGE_DE_L_IA.json)")
    a = ap.parse_args(argv)
    if a.combien <= 0 or a.taille_lot <= 0:
        ap.error("--combien et --taille-lot doivent être positifs")
    import labo_cerveau as cerveau
    import labo_ia_locale as ia

    from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant

    etat = json.loads((a.root / "runtime" / "labo_autonome" / "ETAT.json").read_text(encoding="utf-8"))
    espace = Path(etat["exploration"]["espace"])
    domaines, tirage = cerveau.moteur_du_labo()
    campagne = cerveau.juge.campagne_de(espace, a.root)
    essais = cerveau.lire_la_campagne(campagne / "TRIALS.jsonl")
    lecons, nets = cerveau._lecons(essais, domaines)
    noms = cerveau.noms_pour_l_ia(lecons, domaines)
    if not noms:
        sortie = a.root / SORTIE / f"BANC_{time.strftime('%Y%m%d_%H%M%S')}.json"
        sortie.parent.mkdir(parents=True, exist_ok=True)
        sortie.write_text(json.dumps({
            "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "statut": "NOT_APPLICABLE_NO_TESTABLE_AXES",
            "modele": None,
            "essais_du_corpus": len(essais),
            "reglages": [],
            "resultats": [],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Banc non applicable : aucun réglage testable. Aucun appel IA. Détail : {sortie}")
        return 3
    meilleurs = cerveau.meilleurs_essais(essais, noms, domaines)
    utiles = cerveau.domaines_utiles(domaines)
    passe = cerveau.campagnes_du_passe(a.root, campagne, domaines)
    profil = apprenant.profil_des_reglages([(essais, 1.0), *passe], utiles,
                                           strates=cerveau.strates(domaines))
    print(f"Banc : {len(essais)} essais du corpus, réglages soumis : {noms}, à effet net : {nets or 'aucun'}", flush=True)
    assez, raison = ia.place_suffisante()
    if not assez:
        print(f"Pas de place pour allumer l'IA ({raison}) : banc remis à plus tard.")
        return 3
    en_service = cerveau.reglage_de_l_ia(a.root)
    variantes = variantes_a_mesurer(en_service)
    resultats: list[dict[str, Any]] = []
    memoire = cerveau._lire_json(a.root / cerveau.MEMOIRE) or {}
    resultats_des_sources = memoire.get("sources") if isinstance(memoire, Mapping) else {}
    if not isinstance(resultats_des_sources, Mapping):
        resultats_des_sources = {}
    exclus_du_jugement = set(cerveau.juge.indices_choisis(espace))
    registre = cerveau.lire_le_registre(espace)
    graine_lot = int(registre[-1].get("lot") or 0) + 1 if registre else 1
    voisins_geles = cerveau.voisins_des_gels(cerveau.reglages_geles(a.root), domaines)
    with ia.serveur_a_la_demande() as joignable:
        if not joignable:
            print("IA injoignable : banc impossible.")
            return 3
        modele = ia.meilleur_modele()
        contexte = ia.contexte_pour(modele)
        for variante in variantes:
            appels = []
            valides_du_lot: list[dict[str, Any]] = []
            for graine in GRAINES:
                debut = time.time()
                erreur_appel = None
                try:
                    reponse = ia.demander(cerveau.textes.consigne_pour_l_ia(lecons, noms, domaines, [], combien=a.combien,
                                                                             meilleurs=meilleurs, style=variante["style"]),
                                          cerveau.textes.schema_des_propositions(noms, domaines, combien=a.combien, style=variante["style"]),
                                          reflexion=variante["reflexion"], temperature=variante["temperature"], graine=graine,
                                          delai_s=420.0, garder_s=180, modele=modele, contexte=contexte)
                except Exception as exc:
                    reponse = None
                    erreur_appel = f"{type(exc).__name__}: {exc}"
                valides, refusees, rendues, forme_valide = _propositions_reponse(reponse, noms, domaines, cerveau)
                valides_du_lot.extend(valides)
                idee = reponse.get("idee") if isinstance(reponse, Mapping) else ""
                appels.append({"graine": graine, "demandees": a.combien, "rendues": rendues,
                               "valides": len(valides), "distinctes": len(valides), "refusees_domaine": refusees,
                               "reponse_forme_valide": forme_valide,
                               "erreur_forme": (None if forme_valide else type(reponse).__name__),
                               "erreur_appel": erreur_appel,
                               "meilleur_groupe": part_dans_le_meilleur_groupe(valides, lecons),
                               "hors_muets": part_hors_des_groupes_muets(valides, lecons), "variete": variete(valides, lecons, domaines),
                               "chemin": chemin_vers_le_meilleur(valides, profil, utiles), "duree_s": round(time.time() - debut, 1),
                               "idee": str(idee or "")[:160]})
                print(f"   {variante['nom'][:44]:<44} graine {graine} : {len(valides):>2} valides sur {a.combien}, "
                      f"{appels[-1]['duree_s']:.0f} s", flush=True)
            resume = resumer(appels)
            note = note_d_ensemble(resume) if resume["appels_mesurables"] else None
            selection: dict[str, Any] | None = None
            selection_error: str | None = None
            if resume["appels_mesurables"]:
                uniques, _ = cerveau.propositions_valides({"propositions": valides_du_lot}, noms, domaines)
                try:
                    selection = _evaluer_file_labo(
                        cerveau, uniques, lecons=lecons, essais=essais, passe=passe, domaines=domaines,
                        tirage=tirage, taille=a.taille_lot, resultats_des_sources=resultats_des_sources,
                        exclus_du_jugement=exclus_du_jugement, graine=graine_lot,
                        voisins_geles=voisins_geles,
                    )
                except Exception as exc:
                    selection_error = f"{type(exc).__name__}: {exc}"
            resultats.append({"variante": variante, "appels": appels, "resume": resume, "note": note,
                              "selection": selection, "selection_erreur": selection_error})
    if not any(r["resume"]["appels_mesurables"] for r in resultats):
        sortie = a.root / SORTIE / f"BANC_{time.strftime('%Y%m%d_%H%M%S')}.json"
        sortie.parent.mkdir(parents=True, exist_ok=True)
        sortie.write_text(json.dumps({
            "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "statut": "UNMEASURABLE_NO_VALID_RESPONSES",
            "classement": _interpreter_classement(resultats),
            "modele": modele,
            "contexte": contexte,
            "essais_du_corpus": len(essais),
            "reglages": noms,
            "resultats": resultats,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Banc non mesurable : aucun appel n'a fourni une réponse de forme valide. Aucun classement adopté. Détail : {sortie}")
        return 3
    resultats.sort(key=lambda r: (r["note"] is None, -(r["note"] or 0.0)))

    def pc(valeur: float | None) -> str:
        return "  n/a" if valeur is None else f"{100 * valeur:4.0f}%"

    print("\nfaçon de questionner                           | note | valides | gardées | retenues/budget | garde rejet | jouable | temps")
    for r in resultats:
        s = r["resume"]
        selection = r.get("selection") or {}
        note_texte = "n/a" if r["note"] is None else f"{r['note']:.3f}"
        retenues = selection.get("retenues_dans_le_lot")
        budget = selection.get("budget_ia_du_lot")
        retenues_texte = "n/a" if retenues is None else f"{retenues}/{budget}"
        print(f"{r['variante']['nom'][:46]:<46} | {note_texte:>4} | {pc(s.get('valides'))} | "
              f"{selection.get('gardees_par_le_garde', 'n/a'):>6} | {retenues_texte:>14} | "
              f"{selection.get('rejetees_par_le_garde', 'n/a'):>11} | {pc(selection.get('part_jouable')):>7} | {s.get('duree_s') or 0:4.0f} s")
    sortie = a.root / SORTIE / f"BANC_{time.strftime('%Y%m%d_%H%M%S')}.json"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(json.dumps({"mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "statut": "MEASURED",
                                  "classement": _interpreter_classement(resultats),
                                  "modele": modele, "contexte": contexte, "taille_lot": a.taille_lot,
                                  "essais_du_corpus": len(essais), "reglages": noms, "reglages_nets": nets,
                                  "resultats": resultats}, ensure_ascii=False, indent=1), encoding="utf-8")
    classement = _interpreter_classement(resultats)
    if classement["statut"] == "RANKED":
        meilleure = classement["variante"]
        resume_classement = f"meilleure mesure : {meilleure.get('nom', meilleure.get('style'))} (note {classement['note']:.3f})"
    else:
        resume_classement = f"pas de meilleure variante déclarable ({classement['raison']})"
    print(f"\nClassement : {resume_classement}. Détail : {sortie}")
    choix = facon_a_adopter(resultats, en_service)
    if choix is None:
        print(f"Aucune façon ne bat nettement celle en service (marge {MARGE_D_ADOPTION}) : rien ne change.")
    elif a.adopter:
        fichier = ecrire_le_reglage(a.root, choix, note=resultats[0]["note"], banc_json=str(sortie), modele=modele)
        print(f"Mise en service : {choix} ({fichier}). Le cerveau la prend au prochain lot.")
    else:
        print(f"Une façon bat celle en service : {choix}. Relancer avec --adopter pour la mettre en service.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
