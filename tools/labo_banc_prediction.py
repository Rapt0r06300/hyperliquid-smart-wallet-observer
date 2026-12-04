"""BANC DE PRÉDICTION DU CERVEAU DU LABO : qui classe le mieux les essais AVANT qu'ils soient joués ? PAPER, lecture seule.

DEMANDE DE FLORENT, le 4/12/2026 : « Il faut améliorer l'ia, elle doit être ultra intelligente pour le labo ».
On ne garde une façon de choisir que si elle se MESURE meilleure. Ce banc rejoue l'histoire d'un corpus : les essais
sont rangés dans l'ordre de la suite et coupés en blocs ; pour chaque bloc, chaque méthode n'apprend que sur les essais
d'AVANT, puis classe ceux du bloc. Toutes sont jugées sur la note à MISE ÉGALE (l'objectif du cerveau : une partie des
réglages ne change que la taille réelle de la mise, de 0,5 à 1,5 fois, et fausse la note brute) :
  * rang moyen : corrélation de rang entre le classement prévu et la note réelle (0 = hasard) ;
  * meilleur quart : part de son meilleur quart prévu qui est vraiment dans le meilleur quart (le hasard fait 25 %).
Méthodes, entraînées comme en service : hasard ; penchants additifs à mise égale (le cerveau d'avant le 4/12) ;
substitut (processus gaussien appris à mise égale, le cerveau actuel).

Mesure du 4/12/2026 sur 704 essais (corpus du 19/11 au 01/12, 8 blocs) : hasard −0,02 / 25 % ; penchants +0,13 / 28 % ;
substitut +0,24 / 29 %, meilleur dans 7 blocs sur 8. Gain réel mais modeste. ⚠ Une première mesure, jugée sur la note
brute, avait annoncé +0,46 contre +0,09 : comparaison inéquitable, corrigée le jour même.

    tools\\python\\python.exe tools\\labo_banc_prediction.py runtime\\labo_deux_phases_<date>
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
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


def _rang(valeurs: Sequence[float]) -> np.ndarray:
    return np.argsort(np.argsort(np.asarray(valeurs, dtype=float)))


def _correlation_de_rang(prevu: Sequence[float], vrai: Sequence[float]) -> float:
    if len(vrai) < 3 or len(set(prevu)) < 2:
        return 0.0
    return float(np.corrcoef(_rang(prevu), _rang(vrai))[0, 1])


def _methodes(domaines: Mapping[str, Sequence[Any]], strates: Sequence[str]):
    def hasard(passe, bloc, graine):
        rng = random.Random(graine)
        return [rng.random() for _ in bloc]

    def penchants(passe, bloc, graine):
        profil = A.profil_des_reglages([(passe, 1.0)], domaines, strates=strates)
        return [A.noter({n: e["parameters"].get(n) for n in domaines}, profil, domaines) for e in bloc]

    def substitut(passe, bloc, graine):
        modele = S.Substitut(domaines)
        if not modele.ajuster(S.essais_a_mise_egale(passe, strates)):
            return [0.0] * len(bloc)
        return list(modele.prevoir([e["parameters"] for e in bloc])[0])

    return {"hasard": hasard, "penchants": penchants, "substitut": substitut}


def evaluer(essais: Sequence[Mapping[str, Any]], domaines: Mapping[str, Sequence[Any]], *, strates: Sequence[str] = (),
            bloc: int = 64, blocs_d_apprentissage: int = 3) -> dict[str, Any]:
    """Rejeu chronologique ; rend, par méthode, le rang moyen (et son erreur type) et la part juste du meilleur quart,
    jugés sur la note à mise égale (la note brute s'il n'y a pas de ``strates``)."""
    ranges = sorted((e for e in essais if isinstance(e.get("parameters"), Mapping)), key=lambda e: int(e.get("sequence_index") or 0))
    cible = dict(zip((id(e) for e in ranges), A.notes_a_echelle_egale(ranges, strates), strict=True))
    methodes = _methodes(domaines, strates)
    resultats: dict[str, dict[str, list[float]]] = {nom: {"rang": [], "quart": []} for nom in methodes}
    blocs = 0
    for debut in range(blocs_d_apprentissage * bloc, len(ranges), bloc):
        passe = ranges[:debut]
        a_venir = [e for e in ranges[debut:debut + bloc] if isinstance(cible[id(e)], (int, float))]
        if len(a_venir) < 12:
            continue
        vrai = [float(cible[id(e)]) for e in a_venir]
        seuil = float(np.quantile(vrai, 0.75))
        blocs += 1
        for nom, methode in methodes.items():
            rangs, quarts = [], []
            for graine in ((1, 2, 3, 4, 5) if nom == "hasard" else (1,)):
                prevu = methode(passe, a_venir, graine)
                rangs.append(_correlation_de_rang(prevu, vrai))
                tete = np.argsort(prevu)[::-1][: max(1, len(a_venir) // 4)]
                quarts.append(float(np.mean([vrai[i] >= seuil for i in tete])))
            resultats[nom]["rang"].append(statistics.mean(rangs))
            resultats[nom]["quart"].append(statistics.mean(quarts))
    sortie: dict[str, Any] = {"blocs": blocs, "bloc": bloc, "essais": len(ranges), "cible": "note_a_mise_egale" if strates else "note",
                              "methodes": {}, "meilleure": None}
    for nom, r in resultats.items():
        if not r["rang"]:
            continue
        n = len(r["rang"])
        sortie["methodes"][nom] = {"rang_moyen": round(statistics.mean(r["rang"]), 4),
                                   "erreur_type": round(statistics.stdev(r["rang"]) / math.sqrt(n), 4) if n > 1 else None,
                                   "meilleur_quart_juste": round(statistics.mean(r["quart"]), 4), "par_bloc": [round(x, 3) for x in r["rang"]]}
    if sortie["methodes"]:
        sortie["meilleure"] = max(sortie["methodes"], key=lambda nom: sortie["methodes"][nom]["rang_moyen"])
    return sortie


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(description="Banc de prédiction du cerveau du labo (rejeu chronologique, lecture seule).")
    parseur.add_argument("espace", help="dossier d'un rejeu du labo (runtime\\labo_deux_phases_<date>)")
    parseur.add_argument("--bloc", type=int, default=64)
    args = parseur.parse_args(argv)
    import labo_cerveau as C

    domaines, _tirage = C.moteur_du_labo()
    campagne = C.juge.campagne_de(Path(args.espace).resolve(), RACINE)
    rapport = evaluer(C.lire_la_campagne(campagne / "TRIALS.jsonl"), C.domaines_utiles(domaines), strates=C.strates(domaines),
                      bloc=args.bloc)
    rapport["espace"] = str(args.espace)
    cible = RACINE / SORTIE
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_text(json.dumps(rapport, ensure_ascii=False, indent=2), encoding="utf-8")
    for nom, m in rapport["methodes"].items():
        print(f"{nom:10s} rang moyen {m['rang_moyen']:+.3f} ± {m['erreur_type'] or 0:.3f} ; meilleur quart juste {m['meilleur_quart_juste']:.0%}")
    print(f"Meilleure méthode : {rapport['meilleure']} ({rapport['blocs']} blocs, {rapport['essais']} essais, jugés sur "
          f"{rapport['cible']}). Rapport : {SORTIE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
