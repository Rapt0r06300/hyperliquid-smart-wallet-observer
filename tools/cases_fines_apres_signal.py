"""Certains signaux Copy-Vault portent-ils ? Cases fines, une dimension a la fois (2/12/2026). PAPER, lecture seule.

POURQUOI. Deux mesures de la meme nuit ont ferme les portes larges : en moyenne le prix ne bouge pas apres l'entree
d'un suiveur (``derive_apres_signal`` : 0 case sur 104), et le talent d'un leader ne persiste pas
(``talent_des_leaders`` : 0 couple sur 14). Il reste l'idee qu'un signal vaut par ses CIRCONSTANCES. Cinq sont
regardees ici, chacune pour une raison economique dite avant la mesure :

  consensus  plusieurs leaders distincts qui achetent (ou vendent) le meme coin dans la meme minute : une information
             partagee vaut plus qu'un avis isole ;
  taille     un ordre de 10 000 USD engage son auteur plus qu'un ordre de 100 USD ;
  source     un signal recu en direct est plus frais qu'un signal rattrape ;
  liquidite  l'ecart acheteur-vendeur a l'entree est un cout direct : sur un marche serre, le meme mouvement rapporte ;
  elan       le prix est-il deja parti pendant le delai de copie ? S'il continue, on suit ; s'il revient, on inverse.

DISCIPLINE. Les seuils sont fixes avant de regarder, par des nombres ronds, pas par la distribution des donnees. Une
dimension a la fois : 14 classes x 4 durees x 2 sens = 112 tests, ce qui suffit deja a fabriquer un faux positif a
99 % ; d'ou la confirmation sur d'autres jours, puis un test en avant pour toute case retenue. Tout ce qui est lu
d'un signal est connu au moment d'entrer (instant du signal + delai de copie). Meme lecture en flux, memes regles de
carnets, memes couts, memes jours et meme regle de jugement que la mesure de fond.
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE / "tools", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import derive_apres_signal as base  # noqa: E402

SCHEMA = "hypersmart.cases_fines_apres_signal.v1"

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_cases_fines_apres_signal.py``.
PROTOCOLE: dict[str, Any] = {
    "mesure_de_base": base.PROTOCOLE,
    "fenetre_du_consensus_ms": 60_000,
    "seuils": {"taille_usd": [1_000.0, 10_000.0], "demi_ecart_pb": [1.0, 3.0], "elan_pb": 5.0, "consensus": [2, 3]},
    "dimensions": ["consensus", "taille", "source", "liquidite", "elan"],
    "lecture_de_la_regle": "Une dimension a la fois. Pour chaque classe, chaque duree et chaque sens : retenue si, sur "
                           "les jours de decouverte, elle compte au moins 100 grappes et que la borne basse a 99 % du "
                           "net moyen est positive, puis si le net moyen est positif sur les jours de confirmation. "
                           "112 tests : une case retenue reste une piste, a geler pour un test en avant.",
}


#: Deux mesures, deux pre-enregistrements. « durees_longues » a ete ajoutee apres avoir vu que le mouvement qui suit
#: un gros ordre grandit avec la duree : 2 et 4 heures, sur la taille et le consensus seulement (24 tests). Les
#: durees de la premiere mesure sont celles de la mesure de fond (5, 15, 30, 60 minutes).
PROTOCOLES: dict[str, dict[str, Any]] = {
    "fines": PROTOCOLE,
    "durees_longues": {**PROTOCOLE, "horizons_s": [7200, 14400], "dimensions": ["consensus", "taille"]},
}
_MILIEU = {"fines": "", "durees_longues": "_DUREES_LONGUES"}


def fichiers(variante: str) -> tuple[str, str]:
    """Pre-enregistrement et resultat de la variante."""
    milieu = _MILIEU[variante]
    return f"CASES_FINES{milieu}_PREENREGISTREMENT.json", f"CASES_FINES{milieu}_RESULTAT.json"


def consensus_des_signaux(signaux: Sequence[Sequence[Any]], *, fenetre_ms: int) -> list[int]:
    """Pour chaque signal, le nombre de leaders DISTINCTS ayant signale le meme coin dans le meme sens pendant les
    ``fenetre_ms`` qui precedent (lui compris). Un signal recu plus tard ne compte jamais : il n'existait pas encore."""
    par_cle: dict[tuple[str, int], tuple[list[int], list[str]]] = {}
    for coin, instant, sens, _taille, leader, *_reste in sorted(signaux, key=lambda s: s[1]):
        instants, leaders = par_cle.setdefault((coin, sens), ([], []))
        instants.append(instant)
        leaders.append(leader)
    comptes = []
    for coin, instant, sens, _taille, _leader, *_reste in signaux:
        instants, leaders = par_cle[(coin, sens)]
        debut = bisect.bisect_left(instants, instant - int(fenetre_ms))
        fin = bisect.bisect_right(instants, instant)
        comptes.append(len(set(leaders[debut:fin])))
    return comptes


def etiquettes(ligne: Mapping[str, Any]) -> dict[str, str]:
    """La classe de la ligne dans chacune des cinq dimensions, aux seuils du protocole."""
    seuils = PROTOCOLE["seuils"]
    deux, trois = seuils["consensus"]
    petit, gros = seuils["taille_usd"]
    serre, large = seuils["demi_ecart_pb"]
    taille = ligne.get("notionnel_usd")
    if not isinstance(taille, (int, float)) or isinstance(taille, bool) or math.isnan(taille):
        classe_taille = "TAILLE_INCONNUE"
    else:
        classe_taille = ("DE_10000_USD_OU_PLUS" if taille >= gros else "DE_1000_A_10000_USD" if taille >= petit
                         else "SOUS_1000_USD")
    ecart, elan, consensus = ligne["demi_ecart_entree_pb"], ligne["delai_pb"], ligne["consensus"]
    return {
        "consensus": "TROIS_LEADERS_OU_PLUS" if consensus >= trois else "DEUX_LEADERS" if consensus >= deux else "UN_LEADER",
        "taille": classe_taille,
        "source": "EN_DIRECT" if ligne.get("source") == "LIVE_WS" else "AUTRE",
        "liquidite": ("ECART_SOUS_1_PB" if ecart <= serre else "ECART_DE_1_A_3_PB" if ecart <= large
                      else "ECART_AU_DESSUS_DE_3_PB"),
        "elan": ("PRIX_PARTI_AVEC_LE_LEADER" if elan >= seuils["elan_pb"]
                 else "PRIX_PARTI_CONTRE_LE_LEADER" if elan <= -seuils["elan_pb"] else "PRIX_IMMOBILE"),
    }


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Cases fines apres un signal Copy-Vault. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--espace", type=Path, required=True)
    ap.add_argument("--corpus", type=Path, default=None)
    ap.add_argument("--variante", choices=sorted(PROTOCOLES), default="fines")
    a = ap.parse_args(argv)
    espace = a.espace.resolve()
    corpus = (a.corpus or espace / "phase1").resolve()
    protocole = PROTOCOLES[a.variante]
    nom_pre, nom_resultat = fichiers(a.variante)
    print("=== CASES FINES APRES UN SIGNAL - PAPER / LECTURE SEULE ===", flush=True)

    if a.pre_enregistrer:
        contenu = {"schema": SCHEMA, "ecrit_a": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "corpus": str(corpus),
                   "variante": a.variante, "protocole": protocole, "paper_read_only": True, "real_execution": False}
        contenu["empreinte_sha256"] = base._empreinte(contenu)
        with (espace / nom_pre).open("x", encoding="utf-8", newline="\n") as flux:
            flux.write(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(f"  pre-enregistrement ecrit a {contenu['ecrit_a']} : {espace / nom_pre}")
        return 0

    pre = json.loads((espace / nom_pre).read_text(encoding="utf-8"))
    if pre["protocole"] != protocole:
        print("[REFUS] le protocole du code n'est plus celui du pre-enregistrement.")
        return 2
    sortie = espace / nom_resultat
    if sortie.exists():
        print(f"[DEJA FAIT] {sortie.name} existe : la mesure ne se refait pas.")
        return 0
    debut = time.time()
    signaux, compacts = base._lire_le_corpus(corpus, lambda message: print(f"  {message}", flush=True))
    consensus = dict(zip(((s[0], s[1], s[2], s[4]) for s in signaux),
                         consensus_des_signaux(signaux, fenetre_ms=protocole["fenetre_du_consensus_ms"]), strict=True))
    lignes, comptes, _delais = base._mesurer_tout(signaux, compacts, horizons_s=protocole.get("horizons_s"))
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "variante": a.variante, "pre_enregistrement_sha256": pre["empreinte_sha256"],
        "signaux": len(signaux),
        "comptes": dict(comptes), "horizons": {}, "cases_retenues": [], "tests": 0,
        "paper_read_only": True, "real_execution": False,
    }
    for horizon_ms, du_horizon in lignes.items():
        par_classe: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for ligne in du_horizon:
            ligne["consensus"] = consensus[(ligne["coin"], ligne["signal_ms"], ligne["sens"], ligne["vault"])]
            for dimension, classe in etiquettes(ligne).items():
                if dimension in protocole["dimensions"]:
                    par_classe.setdefault((dimension, classe), []).append(ligne)
        bloc: dict[str, Any] = {}
        for (dimension, classe), choisies in sorted(par_classe.items()):
            resume = base._resumer(choisies, horizon_ms)
            bloc[f"{dimension}/{classe}"] = resume
            for sens in ("suivi", "inverse"):
                resultat["tests"] += 1
                if resume[f"verdict_{sens}"] == "A_TESTER_SUR_DES_JOURS_NEUFS":
                    resultat["cases_retenues"].append({"duree_s": horizon_ms // 1000, "case": f"{dimension}/{classe}", "sens": sens})
        resultat["horizons"][str(horizon_ms // 1000)] = bloc
    resultat["conclusion"] = "CASES_A_TESTER" if resultat["cases_retenues"] else "AUCUNE_CASE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(f"  {resultat['signaux']:,} signaux | {resultat['tests']} tests")
    for duree, bloc in resultat["horizons"].items():
        print(f"  --- {int(duree) // 60} min ---" if int(duree) < 7200 else f"  --- {int(duree) // 3600} h ---")
        for nom, r in bloc.items():
            d, k = r["decouverte"], r["confirmation"]
            if d["suivi"]["n"] < base.PROTOCOLE["regle"]["grappes_min_decouverte"]:
                print(f"    {nom:<42} {d['suivi']['n']:>5} grappes : trop peu")
                continue
            s, i = d["suivi"], d["inverse"]
            confirmation = "-" if k["suivi"]["moyenne"] is None else f"{k['suivi']['moyenne']:+.1f} / {k['inverse']['moyenne']:+.1f}"
            print(f"    {nom:<42} {s['n']:>5} grappes | mouvement {d['mouvement_moyen_pb']:+6.1f} pb, ecart {d['ecart_moyen_pb']:4.1f} | "
                  f"suivre {s['moyenne']:+6.1f} [{s['bas']:+.1f} ; {s['haut']:+.1f}] | inverser {i['moyenne']:+6.1f} [{i['bas']:+.1f} ; {i['haut']:+.1f}] | "
                  f"confirmation {confirmation}")
    print(f"  conclusion : {resultat['conclusion']} {resultat['cases_retenues'] or ''}")
    print(f"  ecrit : {sortie}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
