"""Banc chronologique de prédiction du cerveau du labo (PAPER, lecture seule).

Chaque méthode n'apprend que sur les essais antérieurs au bloc évalué. Le rapport sépare l'état du modèle, la
couverture des données et la qualité prédictive : un repli additif n'est jamais présenté comme une prédiction du
substitut, les égalités reçoivent des rangs moyens et un lot sans résultat discriminant n'a pas de score de quart.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "tools", RACINE / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.backtesting import copy_vault_labo_apprenant as A  # noqa: E402
from hl_observer.backtesting import copy_vault_labo_substitut as S  # noqa: E402

SORTIE = Path("runtime") / "reports" / "labo_ia" / "BANC_PREDICTION.json"
MESURES_MIN_PAR_BLOC = 12
FENETRE_RECENTE = 96  # Essais antérieurs, fixés avant la comparaison.


def _nombre_fini(valeur: Any) -> bool:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return False
    try:
        return math.isfinite(float(valeur))
    except (OverflowError, TypeError, ValueError):
        return False


def _rang(valeurs: Sequence[float]) -> np.ndarray:
    """Rangs moyens (1-indexés) stables pour toutes les observations ex æquo."""
    arr = np.asarray(valeurs, dtype=float)
    if arr.ndim != 1 or not np.isfinite(arr).all():
        raise ValueError("rangs refusés: vecteur non fini ou non unidimensionnel")
    ordre = np.argsort(arr, kind="mergesort")
    rangs = np.empty(len(arr), dtype=float)
    debut = 0
    while debut < len(ordre):
        fin = debut + 1
        while fin < len(ordre) and arr[ordre[fin]] == arr[ordre[debut]]:
            fin += 1
        rangs[ordre[debut:fin]] = ((debut + 1) + fin) / 2.0
        debut = fin
    return rangs


def _correlation_de_rang(prevu: Sequence[float], vrai: Sequence[float]) -> float | None:
    """Spearman avec rangs moyens; ``None`` signifie que le score est impossible à mesurer."""
    if len(prevu) != len(vrai) or len(vrai) < 3:
        return None
    try:
        rp, rv = _rang(prevu), _rang(vrai)
    except (TypeError, ValueError, OverflowError):
        return None
    if np.ptp(rp) == 0 or np.ptp(rv) == 0:
        return None
    valeur = float(np.corrcoef(rp, rv)[0, 1])
    return valeur if math.isfinite(valeur) else None


def _taux_meilleur_quart(prevu: Sequence[float], vrai: Sequence[float]) -> tuple[float | None, str | None]:
    """Précision top-quart avec fractionnement équitable des ex æquo à la frontière."""
    if len(prevu) != len(vrai) or not vrai:
        return None, "VECTEURS_INCOMPATIBLES"
    if not all(_nombre_fini(v) for v in prevu) or not all(_nombre_fini(v) for v in vrai):
        return None, "VALEURS_NON_FINIES"
    predictions = [float(v) for v in prevu]
    cibles = [float(v) for v in vrai]
    if len(set(cibles)) < 2:
        return None, "CIBLE_NON_DISCRIMINANTE"
    if len(set(predictions)) < 2:
        return None, "PREDICTIONS_NON_DISCRIMINANTES"
    nombre = max(1, math.ceil(len(vrai) * 0.25))
    seuil_cible = sorted(cibles, reverse=True)[nombre - 1]
    # Une égalité à la frontière de la cible partage aussi les places. Compter
    # tous les ex æquo comme gagnants gonflerait le score et sa référence aléatoire.
    au_dessus = sum(v > seuil_cible for v in cibles)
    a_la_frontiere = sum(v == seuil_cible for v in cibles)
    part_cible = (nombre - au_dessus) / a_la_frontiere
    meilleur = [1.0 if v > seuil_cible else part_cible if v == seuil_cible else 0.0 for v in cibles]

    poids = [0.0] * len(predictions)
    reste = float(nombre)
    ordre = sorted(range(len(predictions)), key=lambda i: predictions[i], reverse=True)
    debut = 0
    while debut < len(ordre) and reste > 0:
        fin = debut + 1
        while fin < len(ordre) and predictions[ordre[fin]] == predictions[ordre[debut]]:
            fin += 1
        groupe = ordre[debut:fin]
        part = min(1.0, reste / len(groupe))
        for i in groupe:
            poids[i] = part
        reste -= part * len(groupe)
        debut = fin
    score = sum(p * b for p, b in zip(poids, meilleur, strict=True)) / nombre
    return (score, None) if math.isfinite(score) else (None, "SCORE_NON_FINI")


def _methodes(domaines: Mapping[str, Sequence[Any]], strates: Sequence[str]):
    def hasard(_passe, bloc, graine):
        rng = random.Random(graine)
        return [rng.random() for _ in bloc]

    def penchants(passe, bloc, _graine):
        profil = A.profil_des_reglages([(passe, 1.0)], domaines, strates=strates)
        return [A.noter({n: e["parameters"][n] for n in domaines}, profil, domaines) for e in bloc]

    def penchants_recents(passe, bloc, _graine):
        # Même modèle additif, ajusté sur une fenêtre passée fixe pour tester une dérive.
        profil = A.profil_des_reglages([(passe[-FENETRE_RECENTE:], 1.0)], domaines, strates=strates)
        return [A.noter({n: e["parameters"][n] for n in domaines}, profil, domaines) for e in bloc]

    return {"hasard": hasard, "penchants": penchants, "penchants_recents": penchants_recents}


def _preparer_bloc_causal(passe: Sequence[Mapping[str, Any]], bloc: Sequence[Mapping[str, Any]],
                          strates: Sequence[str]) -> tuple[list[float | None], list[float | None]]:
    """Ajuste la mise égale sur le seul préfixe, puis applique ces facteurs gelés au préfixe et au bloc futur."""
    facteurs = A.ajuster_echelle_egale(passe, strates)
    notes_passe = A.appliquer_echelle_egale(passe, strates, facteurs)
    notes_bloc = A.appliquer_echelle_egale(bloc, strates, facteurs)
    return notes_passe, notes_bloc


def _resumer(valeurs: Sequence[float | None]) -> tuple[float | None, float | None]:
    finis = [float(v) for v in valeurs if v is not None and math.isfinite(float(v))]
    if not finis:
        return None, None
    erreur = statistics.stdev(finis) / math.sqrt(len(finis)) if len(finis) > 1 else None
    return round(statistics.mean(finis), 4), round(erreur, 4) if erreur is not None else None


def _comparer_rangs(rangs: Mapping[str, Mapping[int, float]], reference: str = "penchants") -> dict[str, Any]:
    """Compare les méthodes sur les mêmes blocs, sans transformer une absence en score."""
    disponibles = {nom: blocs for nom, blocs in rangs.items() if blocs}
    communs = sorted(set.intersection(*(set(b) for b in disponibles.values()))) if disponibles else []
    moyennes = {nom: statistics.mean(blocs[i] for i in communs) if communs else None
                for nom, blocs in disponibles.items()}
    meilleurs = []
    if communs:
        maximum = max(moyennes.values())
        meilleurs = [nom for nom, valeur in moyennes.items()
                     if math.isclose(valeur, maximum, rel_tol=0.0, abs_tol=1e-12)]
    base = rangs.get(reference, {})
    paires = {}
    for nom, blocs in rangs.items():
        partages = sorted(set(base) & set(blocs))
        ecarts = [blocs[i] - base[i] for i in partages]
        paires[nom] = {"blocs_communs": len(partages),
                       "ecart_moyen": statistics.mean(ecarts) if ecarts else None}
    return {"portee": "DESCRIPTIF_NON_PROBANT", "blocs_communs": len(communs),
            "moyennes_sur_blocs_communs": moyennes, "reference": reference,
            "comparaisons_appariees": paires,
            "methodes_sans_rang": [nom for nom, blocs in rangs.items() if not blocs],
            "meilleure": meilleurs[0] if len(meilleurs) == 1 and len(disponibles) >= 2 else None}


def evaluer(essais: Sequence[Mapping[str, Any]], domaines: Mapping[str, Sequence[Any]], *, strates: Sequence[str] = (),
            bloc: int = 64, blocs_d_apprentissage: int = 3) -> dict[str, Any]:
    """Rejeu temporel avec comptabilité de couverture et abstention explicite sur les fenêtres non mesurables."""
    if isinstance(bloc, bool) or not isinstance(bloc, int) or bloc <= 0:
        raise ValueError("bloc doit être un entier strictement positif")
    if (isinstance(blocs_d_apprentissage, bool) or not isinstance(blocs_d_apprentissage, int)
            or blocs_d_apprentissage < 0):
        raise ValueError("blocs_d_apprentissage doit être un entier positif ou nul")

    validateur = S.Substitut(domaines)
    lignes: list[dict[str, Any]] = []
    refus_global: Counter[str] = Counter()
    seqs: list[int | None] = []
    for position, essai in enumerate(essais):
        if not isinstance(essai, Mapping):
            refus_global["ESSAI_INVALIDE"] += 1
            lignes.append({"position": position, "essai": {}, "sequence": None, "parametres_ok": False,
                           "motif_parametres": "ESSAI_INVALIDE", "note_brute_ok": False, "cible": None})
            seqs.append(None)
            continue
        sequence = essai.get("sequence_index")
        if isinstance(sequence, bool) or not isinstance(sequence, int):
            seq = None
            motif_sequence = "SEQUENCE_INDEX_INVALIDE"
        else:
            seq = sequence
            motif_sequence = None
        seqs.append(seq)
        params = essai.get("parameters")
        motif_params = validateur._valider_reglages(params)
        note_brute = essai.get("note")
        note_ok = _nombre_fini(note_brute)
        ligne = {"position": position, "essai": essai, "sequence": seq, "motif_sequence": motif_sequence,
                 "parametres_ok": motif_params is None, "motif_parametres": motif_params,
                 "note_brute_ok": note_ok, "cible": None}
        lignes.append(ligne)
        if motif_sequence:
            refus_global[motif_sequence] += 1
        if motif_params:
            refus_global[motif_params] += 1
        if "note" not in essai or note_brute is None:
            refus_global["RESULTAT_ABSENT"] += 1
        elif not note_ok:
            refus_global["RESULTAT_INVALIDE"] += 1

    comptes_seq = Counter(seq for seq in seqs if seq is not None)
    for ligne in lignes:
        seq = ligne["sequence"]
        if seq is not None and comptes_seq[seq] > 1:
            ligne["motif_sequence"] = "SEQUENCE_INDEX_DUPLIQUE"
            refus_global["SEQUENCE_INDEX_DUPLIQUE"] += 1

    ordonnees = sorted((ligne for ligne in lignes if ligne["sequence"] is not None
                        and ligne.get("motif_sequence") is None), key=lambda ligne: ligne["sequence"])
    joues = sum(ligne["note_brute_ok"] for ligne in lignes)
    mesurables = sum(ligne["parametres_ok"] and ligne["note_brute_ok"] for ligne in ordonnees)
    warmup = blocs_d_apprentissage * bloc
    methodes = _methodes(domaines, strates)
    noms_methodes = (*methodes.keys(), "substitut")
    resultats: dict[str, dict[str, Any]] = {
        nom: {"rang": [], "quart": [], "blocs_predits": 0, "refus": Counter(), "par_bloc": []}
        for nom in noms_methodes
    }
    rangs_par_bloc: dict[str, dict[int, float]] = {nom: {} for nom in noms_methodes}
    couvertures_blocs: list[dict[str, Any]] = []
    blocs_non_discriminants = 0
    blocs_mesurables = 0

    for index, debut in enumerate(range(warmup, len(ordonnees), bloc), start=1):
        lignes_bloc = ordonnees[debut:debut + bloc]
        bruts_bloc = [ligne for ligne in lignes_bloc if ligne["parametres_ok"] and ligne["note_brute_ok"]]
        passe_brut = [{**ligne["essai"], "note": float(ligne["essai"]["note"])
                       if ligne["note_brute_ok"] else None}
                       for ligne in ordonnees[:debut] if ligne["parametres_ok"]]
        entrees_bloc = [{**ligne["essai"], "note": float(ligne["essai"]["note"])} for ligne in bruts_bloc]
        try:
            _notes_passe, notes_bloc = _preparer_bloc_causal(passe_brut, entrees_bloc, strates)
        except (ArithmeticError, TypeError, ValueError, OverflowError):
            notes_bloc = [None] * len(entrees_bloc)
        mesurables_bloc = [(ligne, cible) for ligne, cible in zip(bruts_bloc, notes_bloc, strict=True)
                           if _nombre_fini(cible)]
        nb_cibles_refusees = len(bruts_bloc) - len(mesurables_bloc)
        if nb_cibles_refusees:
            refus_global["NOTE_A_MISE_EGALE_NON_FINIE"] += nb_cibles_refusees
        refus_bloc: Counter[str] = Counter()
        for ligne in lignes_bloc:
            if ligne["motif_parametres"]:
                refus_bloc[ligne["motif_parametres"]] += 1
            if not ligne["note_brute_ok"]:
                refus_bloc["RESULTAT_ABSENT" if ligne["essai"].get("note") is None
                           else "RESULTAT_INVALIDE"] += 1
        refus_bloc["NOTE_A_MISE_EGALE_NON_FINIE"] += nb_cibles_refusees
        joue_bloc = sum(ligne["note_brute_ok"] for ligne in lignes_bloc)
        etat = "INSUFFISANT_MOINS_DE_12_MESURES"
        if len(mesurables_bloc) >= MESURES_MIN_PAR_BLOC:
            blocs_mesurables += 1
            valeurs_vraies = [cible for _ligne, cible in mesurables_bloc]
            if len(set(valeurs_vraies)) < 2:
                etat = "CIBLE_NON_DISCRIMINANTE"
                blocs_non_discriminants += 1
            else:
                etat = "MESURABLE"
        couvertures_blocs.append({"bloc": index, "planifies": len(lignes_bloc), "joues": joue_bloc,
                                  "mesurables": len(mesurables_bloc), "etat": etat,
                                  "normalisation": "PREFIXE_PRECEDENT_SEULEMENT",
                                  "refus_par_motif": dict(sorted(refus_bloc.items()))})

        if len(mesurables_bloc) < MESURES_MIN_PAR_BLOC:
            for nom in noms_methodes:
                resultats[nom]["refus"]["FENETRE_CIBLE_INSUFFISANTE"] += 1
                resultats[nom]["par_bloc"].append({"bloc": index, "etat": etat, "rang": None, "quart": None})
            continue

        vrai = [float(cible) for _ligne, cible in mesurables_bloc]
        bloc_a_prevoir = [ligne["essai"] for ligne, _cible in mesurables_bloc]
        # Les méthodes reçoivent les notes brutes du préfixe et ajustent elles-mêmes le même transformateur de mise.
        # Leur passer les notes déjà ajustées ici conduirait à normaliser deux fois leur cible d'apprentissage.
        passe = [{**ligne["essai"], "note": float(ligne["essai"]["note"])
                  if ligne["note_brute_ok"] else None}
                  for ligne in ordonnees[:debut] if ligne["parametres_ok"]]
        fonctions = _methodes(domaines, strates)
        predictions: dict[str, list[float] | None] = {}
        motifs: dict[str, str | None] = {}
        for nom, methode in fonctions.items():
            try:
                prevu = methode(passe, bloc_a_prevoir, index)
                if (not isinstance(prevu, Sequence) or len(prevu) != len(vrai)
                        or not all(_nombre_fini(v) for v in prevu)):
                    raise ValueError("prédiction absente, mal formée ou non finie")
                predictions[nom] = [float(v) for v in prevu]
                motifs[nom] = None
            except Exception as exc:
                predictions[nom] = None
                motifs[nom] = f"PREDICTION_INDISPONIBLE:{type(exc).__name__}"

        modele = S.Substitut(domaines)
        if modele.ajuster(S.essais_a_mise_egale(passe, strates)):
            try:
                prevues, _incertitudes = modele.prevoir([ligne["parameters"] for ligne in bloc_a_prevoir])
                if len(prevues) != len(vrai) or not np.isfinite(prevues).all():
                    raise ValueError("prédiction du substitut non finie ou de longueur incorrecte")
                predictions["substitut"] = [float(v) for v in prevues]
                motifs["substitut"] = None
            except (ArithmeticError, TypeError, ValueError, RuntimeError):
                predictions["substitut"] = None
                motifs["substitut"] = modele.motif_refus or "PREDICTION_INDISPONIBLE"
        else:
            predictions["substitut"] = None
            motifs["substitut"] = modele.motif_refus or "AJUSTEMENT_REFUSE"

        for nom in noms_methodes:
            prevu = predictions[nom]
            if prevu is None:
                resultats[nom]["refus"][motifs[nom] or "PREDICTION_INDISPONIBLE"] += 1
                resultats[nom]["par_bloc"].append({"bloc": index, "etat": "PREDICTION_REFUSEE",
                                                    "motif": motifs[nom], "rang": None, "quart": None})
                continue
            resultats[nom]["blocs_predits"] += 1
            rang = _correlation_de_rang(prevu, vrai)
            quart, motif_quart = _taux_meilleur_quart(prevu, vrai)
            if rang is not None:
                resultats[nom]["rang"].append(rang)
                rangs_par_bloc[nom][index] = rang
            else:
                resultats[nom]["refus"]["RANG_NON_MESURABLE"] += 1
            if quart is not None:
                resultats[nom]["quart"].append(quart)
            else:
                resultats[nom]["refus"][motif_quart or "QUART_NON_MESURABLE"] += 1
            resultats[nom]["par_bloc"].append({"bloc": index, "etat": "MESURE" if rang is not None else "RANG_NON_MESURABLE",
                                                "rang": round(rang, 4) if rang is not None else None,
                                                "quart": round(quart, 4) if quart is not None else None,
                                                "motif_quart": motif_quart})

    methodes_rapport: dict[str, dict[str, Any]] = {}
    for nom, donnees in resultats.items():
        rang_moyen, erreur_type = _resumer(donnees["rang"])
        quart_moyen, _ = _resumer(donnees["quart"])
        methodes_rapport[nom] = {
            "role": {"penchants": "REPLI_ADDITIF", "penchants_recents": "ADDITIF_FENETRE_RECENTE",
                     "substitut": "MODELE_GAUSSIEN", "hasard": "TEMOIN_ALEATOIRE"}[nom],
            "rang_moyen": rang_moyen,
            "erreur_type": erreur_type,
            "meilleur_quart_juste": quart_moyen,
            "blocs_predits": donnees["blocs_predits"],
            "blocs_mesures_rang": len(donnees["rang"]),
            "blocs_mesures_quart": len(donnees["quart"]),
            "refus_par_motif": dict(sorted(donnees["refus"].items())),
            "par_bloc": donnees["par_bloc"],
        }

    comparaison = _comparer_rangs(rangs_par_bloc)
    rapport: dict[str, Any] = {
        "blocs": len(couvertures_blocs),
        "bloc": bloc,
        "essais": len(essais),
        "cible": "note_a_mise_egale" if strates else "note",
        "normalisation_cible": "FACTEURS_AJUSTES_SUR_LE_PREFIXE_SEULEMENT",
        "fenetre_additive_recente": FENETRE_RECENTE,
        "methodes": methodes_rapport,
        "meilleure": comparaison["meilleure"],
        "comparaison_rang_appariee": comparaison,
        "couverture": {
            "planifies": len(essais),
            "ordonnes": len(ordonnees),
            "joues": joues,
            "mesurables": mesurables,
            "refus_par_motif": dict(sorted(refus_global.items())),
            "blocs_mesurables": blocs_mesurables,
            "blocs_non_discriminants": blocs_non_discriminants,
            "blocs_insuffisants": sum(b["etat"] == "INSUFFISANT_MOINS_DE_12_MESURES" for b in couvertures_blocs),
            "par_bloc": couvertures_blocs,
        },
    }
    return rapport


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(description="Banc de prédiction du cerveau du labo (rejeu chronologique, lecture seule).")
    parseur.add_argument("espace", help="dossier d'un rejeu du labo (runtime\\labo_deux_phases_<date>)")
    parseur.add_argument("--bloc", type=int, default=64)
    args = parseur.parse_args(argv)
    import labo_cerveau as C

    domaines, _tirage = C.moteur_du_labo()
    campagne = C.juge.campagne_de(Path(args.espace).resolve(), RACINE)
    rapport = evaluer(C.lire_la_campagne(campagne / "TRIALS.jsonl"), C.domaines_utiles(domaines),
                      strates=C.strates(domaines), bloc=args.bloc)
    rapport["espace"] = str(args.espace)
    cible = RACINE / SORTIE
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_text(json.dumps(rapport, ensure_ascii=False, indent=2), encoding="utf-8")
    for nom, mesure in rapport["methodes"].items():
        score = mesure["rang_moyen"]
        rendu = f"{score:+.3f}" if score is not None else "NON MESURABLE"
        print(f"{nom:10s} rang moyen {rendu} ; meilleur quart {mesure['meilleur_quart_juste']}")
    print(f"Meilleure méthode : {rapport['meilleure']} ({rapport['blocs']} blocs, "
          f"{rapport['couverture']['mesurables']}/{rapport['couverture']['planifies']} essais mesurables). "
          f"Rapport : {SORTIE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
