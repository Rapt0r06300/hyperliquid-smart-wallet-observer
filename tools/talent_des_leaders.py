"""Le talent d'un leader persiste-t-il ? Mesure pre-enregistree sur un corpus prepare (2/12/2026). PAPER, lecture seule.

POURQUOI. ``tools/derive_apres_signal.py`` a montre qu'EN MOYENNE, sur 92 317 signaux, le prix ne bouge pas apres
l'entree d'un suiveur (0 a 4 pb pour 12 a 14 pb de cout). Une moyenne nulle n'interdit pas que quelques leaders aient
des signaux qui portent pendant que d'autres coutent : c'est l'hypothese meme de la copie (« suivre les bons »). Elle
ne vaut que si le talent PERSISTE : choisi sur le passe, un leader doit rester bon ensuite.

DEUX MESURES, ecrites d'avance.
  1. Persistance : pour chaque leader vu assez souvent dans les deux periodes, son mouvement moyen apres l'entree sur
     les premiers jours predit-il celui des jours suivants ? Correlation de rang entre leaders, intervalle par
     reechantillonnage des leaders. Sans persistance, tout classement de leaders est du bruit de selection.
  2. Marche en avant : chaque jour de test, on ne garde que les leaders dont le net APRES COUTS etait positif sur tous
     les jours d'avant (au moins N grappes). On mesure le net de leurs signaux du jour, par grappe, et l'ecart avec
     les leaders qui avaient assez d'historique mais n'ont pas ete choisis. Fait pour suivre ET pour inverser.

DISCIPLINE. Meme lecture en flux et memes regles de carnets que la mesure de fond (aucune strategie rejouee, cout =
demi-ecarts + frais, borne haute de ce qu'un trade garderait). Le choix d'un leader ne lit jamais le jour qu'il sert
a juger. Une case retenue n'est qu'une piste a tester sur des jours neufs.
"""
from __future__ import annotations

import argparse
import json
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
import jours_avant_de_charger as avant  # noqa: E402

SCHEMA = "hypersmart.talent_des_leaders.v1"
_NET = {"suivi": "net_suivi_pb", "inverse": "net_inverse_pb"}

#: Tout ce qui pourrait se choisir apres coup. Verrouille par ``tests/test_talent_des_leaders.py``.
PROTOCOLE: dict[str, Any] = {
    "mesure_de_base": base.PROTOCOLE,
    "horizons_s": [300, 900, 1800, 3600],
    "grappes_min_par_leader": 20,
    "premiers_jours": ["2026-11-19", "2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24"],
    "seconds_jours": ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28"],
    "jours_de_test": ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28"],
    "regle": {"niveau": 0.99, "tirages": 2000, "graine": 20261202, "grappes_min": 100},
    "lecture_de_la_regle": "Persistance : la correlation de rang est dite positive si la borne basse de son intervalle "
                           "depasse 0. Marche en avant : un couple (duree, sens) est retenu si les leaders choisis "
                           "donnent au moins 100 grappes de test et que la borne basse du net moyen est positive. "
                           "8 couples sont regardes ; un couple retenu reste une piste a tester sur des jours neufs.",
}


#: Deux mesures, deux pre-enregistrements, deux resultats. La variante courte (1, 2, 3 minutes) a ete ajoutee apres
#: l'indice vu a 5 minutes : seules les durees changent, et la premiere mesure ne se reecrit pas.
PROTOCOLES: dict[str, dict[str, Any]] = {
    "longue": PROTOCOLE,
    "courte": {**PROTOCOLE, "horizons_s": [60, 120, 180]},
    # LE TEST EN AVANT, gele le 2/12/2026 : le seul couple au net non negatif (suivre, 5 minutes), sur des jours
    # absents du corpus regarde. Les leaders restent choisis chaque jour sur les jours d'avant (19/11 compris).
    "en_avant": {**PROTOCOLE, "horizons_s": [300], "sens": ["suivi"],
                 "jours_de_test": {"a_partir_du": "2026-11-29", "au_plus": 14}},
}
_MILIEU = {"longue": "", "courte": "_COURT", "en_avant": "_EN_AVANT"}
#: GARDE AJOUTEE APRES LE PRE-ENREGISTREMENT (2/12/2026). Le resultat ne s'ecrit qu'une fois : lancer le test en avant
#: sur trois jours neufs rendrait « trop peu de grappes » et le brulerait. On ne mesure donc pas avant ce nombre de
#: jours de test. La regle ecrite d'avance ne change pas ; seul un regard premature devient impossible.
JOURS_DE_TEST_MIN: dict[str, int] = {"en_avant": 10}


def fichiers(variante: str) -> tuple[str, str]:
    """Pre-enregistrement et resultat de la variante."""
    milieu = _MILIEU[variante]
    return f"TALENT_DES_LEADERS{milieu}_PREENREGISTREMENT.json", f"TALENT_DES_LEADERS{milieu}_RESULTAT.json"


def jours_de_test_de(protocole: Mapping[str, Any], lignes: Sequence[Mapping[str, Any]]) -> list[str]:
    """Les jours de test : la liste ecrite, ou les jours du corpus a partir de la date ecrite (au plus N)."""
    regle = protocole["jours_de_test"]
    if not isinstance(regle, Mapping):
        return list(regle)
    return sorted({ligne["jour"] for ligne in lignes if ligne["jour"] >= regle["a_partir_du"]})[:int(regle["au_plus"])]


#: Entree d'une ligne relativement a son signal : [delai ; delai + retard maximal de la cible] (``mesurer_un_signal``).
ENTREE_APRES_SIGNAL_MS = (base.PROTOCOLE["delai_de_copie_ms"],
                          base.PROTOCOLE["delai_de_copie_ms"] + base.PROTOCOLE["retard_max_cible_ms"])


def trop_tot(variante: str, protocole: Mapping[str, Any], lignes: Sequence[Mapping[str, Any]]) -> bool:
    """Vrai si le corpus ne porte pas encore assez de jours de test pour cette variante."""
    return len(jours_de_test_de(protocole, lignes)) < JOURS_DE_TEST_MIN.get(variante, 0)


def _grappes_par_leader(lignes: Sequence[Mapping[str, Any]], horizon_ms: int, cle: str) -> dict[str, list[float]]:
    """Par leader, une valeur par (coin, fenetre de la duree) : dix signaux serres ne font qu'une observation."""
    sommes: dict[str, dict[tuple[str, int], list[float]]] = {}
    for ligne in lignes:
        somme = sommes.setdefault(ligne["vault"], {}).setdefault(
            (ligne["coin"], ligne["entree_ms"] // int(horizon_ms)), [0.0, 0.0])
        somme[0] += ligne[cle]
        somme[1] += 1.0
    return {leader: [s[0] / s[1] for s in grappes.values()] for leader, grappes in sommes.items()}


def choisir_les_leaders(lignes: Sequence[Mapping[str, Any]], *, horizon_ms: int, sens: str,
                        grappes_min: int) -> set[str]:
    """Les leaders dont le net moyen (dans ``sens``) est positif sur au moins ``grappes_min`` grappes de ``lignes``."""
    return {leader for leader, valeurs in _grappes_par_leader(lignes, horizon_ms, _NET[sens]).items()
            if len(valeurs) >= int(grappes_min) and sum(valeurs) / len(valeurs) > 0.0}


def marche_en_avant(lignes: Sequence[Mapping[str, Any]], *, horizon_ms: int, sens: str, jours_de_test: Sequence[str],
                    grappes_min: int) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]], dict[str, dict[str, int]]]:
    """Pour chaque jour de test, les leaders sont choisis sur les jours STRICTEMENT anterieurs.

    Rend les lignes du jour des leaders choisis, celles des leaders qui avaient assez d'historique mais n'ont pas ete
    choisis (les temoins), et le journal du choix. Un leader sans historique suffisant n'est ni l'un ni l'autre.
    """
    suivis: list[Mapping[str, Any]] = []
    temoins: list[Mapping[str, Any]] = []
    journal: dict[str, dict[str, int]] = {}
    for jour in jours_de_test:
        passe = [ligne for ligne in lignes if ligne["jour"] < jour]
        connus = {leader for leader, valeurs in _grappes_par_leader(passe, horizon_ms, _NET[sens]).items()
                  if len(valeurs) >= int(grappes_min)}
        choisis = choisir_les_leaders(passe, horizon_ms=horizon_ms, sens=sens, grappes_min=grappes_min)
        journal[jour] = {"leaders_avec_historique": len(connus), "leaders_suivis": len(choisis)}
        for ligne in lignes:
            if ligne["jour"] == jour and ligne["vault"] in connus:
                (suivis if ligne["vault"] in choisis else temoins).append(ligne)
    return suivis, temoins, journal


def _rangs(valeurs: Sequence[float]) -> list[float]:
    ordre = sorted(range(len(valeurs)), key=valeurs.__getitem__)
    rangs = [0.0] * len(valeurs)
    i = 0
    while i < len(ordre):
        j = i
        while j + 1 < len(ordre) and valeurs[ordre[j + 1]] == valeurs[ordre[i]]:
            j += 1
        for k in range(i, j + 1):
            rangs[ordre[k]] = (i + j) / 2.0 + 1.0              # ex aequo : rang moyen
        i = j + 1
    return rangs


def correlation_de_rang(x: Sequence[float], y: Sequence[float]) -> float | None:
    """Spearman : la correlation des rangs. None sous trois points ou si l'une des series est constante."""
    n = len(x)
    if n < 3 or n != len(y):
        return None
    rx, ry = _rangs(x), _rangs(y)
    mx, my = sum(rx) / n, sum(ry) / n
    vx, vy = sum((a - mx) ** 2 for a in rx), sum((b - my) ** 2 for b in ry)
    if vx <= 0.0 or vy <= 0.0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True)) / (vx * vy) ** 0.5


def persistance(lignes: Sequence[Mapping[str, Any]], *, horizon_ms: int, premiers_jours: Sequence[str],
                seconds_jours: Sequence[str], grappes_min: int, niveau: float = PROTOCOLE["regle"]["niveau"],
                tirages: int = PROTOCOLE["regle"]["tirages"], graine: int = PROTOCOLE["regle"]["graine"]) -> dict[str, Any]:
    """Le mouvement moyen d'un leader (sens du leader) sur les premiers jours predit-il celui des jours suivants ?"""
    periodes = []
    for jours in (set(premiers_jours), set(seconds_jours)):
        valeurs = _grappes_par_leader([ligne for ligne in lignes if ligne["jour"] in jours], horizon_ms, "mouvement_pb")
        periodes.append({leader: sum(v) / len(v) for leader, v in valeurs.items() if len(v) >= int(grappes_min)})
    communs = sorted(set(periodes[0]) & set(periodes[1]))
    x, y = [periodes[0][c] for c in communs], [periodes[1][c] for c in communs]
    rho = correlation_de_rang(x, y)
    sortie: dict[str, Any] = {"leaders": len(communs), "correlation": rho, "bas": None, "haut": None}
    if rho is None:
        return sortie
    import numpy as np

    hasard = np.random.default_rng(int(graine))
    tires = []
    for _ in range(int(tirages)):
        choix = hasard.integers(0, len(communs), size=len(communs))
        valeur = correlation_de_rang([x[i] for i in choix], [y[i] for i in choix])
        if valeur is not None:
            tires.append(valeur)
    if tires:
        queue = (1.0 - float(niveau)) / 2.0 * 100.0
        sortie["bas"], sortie["haut"] = float(np.percentile(tires, queue)), float(np.percentile(tires, 100.0 - queue))
    return sortie


def difference(a: Sequence[float], b: Sequence[float], *, niveau: float = PROTOCOLE["regle"]["niveau"],
               tirages: int = PROTOCOLE["regle"]["tirages"], graine: int = PROTOCOLE["regle"]["graine"]) -> dict[str, Any]:
    """Moyenne de ``a`` moins moyenne de ``b``, intervalle par reechantillonnage independant des deux groupes."""
    if not a or not b:
        return {"n_a": len(a), "n_b": len(b), "difference": None, "bas": None, "haut": None}
    import numpy as np

    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    hasard = np.random.default_rng(int(graine))
    tires = np.empty(int(tirages))
    for i in range(int(tirages)):
        tires[i] = (va[hasard.integers(0, len(va), size=len(va))].mean()
                    - vb[hasard.integers(0, len(vb), size=len(vb))].mean())
    queue = (1.0 - float(niveau)) / 2.0 * 100.0
    return {"n_a": len(a), "n_b": len(b), "difference": float(va.mean() - vb.mean()),
            "bas": float(np.percentile(tires, queue)), "haut": float(np.percentile(tires, 100.0 - queue))}


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Persistance du talent des leaders Copy-Vault. PAPER, lecture seule.")
    geste = ap.add_mutually_exclusive_group(required=True)
    geste.add_argument("--pre-enregistrer", action="store_true")
    geste.add_argument("--mesurer", action="store_true")
    ap.add_argument("--espace", type=Path, required=True)
    ap.add_argument("--corpus", type=Path, default=None)
    ap.add_argument("--variante", choices=sorted(PROTOCOLES), default="longue")
    a = ap.parse_args(argv)
    espace = a.espace.resolve()
    corpus = (a.corpus or espace / "phase1").resolve()
    protocole = PROTOCOLES[a.variante]
    nom_pre, nom_resultat = fichiers(a.variante)
    print("=== PERSISTANCE DU TALENT DES LEADERS - PAPER / LECTURE SEULE ===", flush=True)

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
    regle = protocole.get("jours_de_test")
    if JOURS_DE_TEST_MIN.get(a.variante, 0) > 0 and isinstance(regle, Mapping):
        # 15/12/2026 (tache F) : TROP TOT certain d'apres les manifestes, sans charger signaux ni carnets.
        certain = avant.trop_tot_certain(
            corpus, minimum=JOURS_DE_TEST_MIN[a.variante], a_partir_du=regle["a_partir_du"], au_plus=regle["au_plus"],
            entree_apres_signal_ms=ENTREE_APRES_SIGNAL_MS, dire=lambda message: print(f"  {message}", flush=True))
        if certain is not None:
            print(f"[TROP TOT] au plus {certain['plafond']} jour(s) de test dans ce corpus "
                  f"({', '.join(certain['jours_possibles']) or 'aucun'}) pour {JOURS_DE_TEST_MIN[a.variante]} demandes "
                  "(plafond lu dans les manifestes, rien n'est charge) : rien n'est mesure, rien n'est ecrit.")
            return 3
    with avant.ligne_de_vie("lecture du corpus (signaux et carnets)"):
        signaux, compacts = base._lire_le_corpus(corpus, lambda message: print(f"  {message}", flush=True))
    with avant.ligne_de_vie("mesure des signaux", total=len(signaux)):
        lignes, comptes, _delais = base._mesurer_tout(signaux, compacts, horizons_s=protocole["horizons_s"])
    toutes = [ligne for du_horizon in lignes.values() for ligne in du_horizon]
    if trop_tot(a.variante, protocole, toutes):
        vus = jours_de_test_de(protocole, toutes)
        print(f"[TROP TOT] {len(vus)} jour(s) de test dans ce corpus ({', '.join(vus) or 'aucun'}) pour "
              f"{JOURS_DE_TEST_MIN[a.variante]} demandes : rien n'est mesure, rien n'est ecrit.")
        return 3
    regle = protocole["regle"]
    minimum = int(protocole["grappes_min_par_leader"])
    resultat: dict[str, Any] = {
        "schema": SCHEMA, "variante": a.variante, "pre_enregistrement_sha256": pre["empreinte_sha256"],
        "signaux": len(signaux),
        "leaders": len({s[4] for s in signaux}), "comptes": dict(comptes), "horizons": {}, "couples_retenus": [],
        "paper_read_only": True, "real_execution": False,
    }
    for horizon_ms, du_horizon in lignes.items():
        bloc: dict[str, Any] = {"persistance": persistance(
            du_horizon, horizon_ms=horizon_ms, premiers_jours=protocole["premiers_jours"],
            seconds_jours=protocole["seconds_jours"], grappes_min=minimum)}
        for sens in protocole.get("sens", ("suivi", "inverse")):
            suivis, temoins, journal = marche_en_avant(du_horizon, horizon_ms=horizon_ms, sens=sens,
                                                       jours_de_test=jours_de_test_de(protocole, du_horizon),
                                                       grappes_min=minimum)
            indice = 0 if sens == "suivi" else 1
            valeurs_suivis = base.grappes(suivis, horizon_ms=horizon_ms)[indice]
            valeurs_temoins = base.grappes(temoins, horizon_ms=horizon_ms)[indice]
            net = base.intervalle(valeurs_suivis)
            verdict = ("TROP_PEU_DE_GRAPPES" if net["n"] < regle["grappes_min"]
                       else "A_TESTER_SUR_DES_JOURS_NEUFS" if net["bas"] is not None and net["bas"] > 0.0 else "RIEN")
            bloc[sens] = {"journal": journal, "signaux_suivis": len(suivis), "signaux_temoins": len(temoins),
                          "net_des_leaders_choisis": net, "net_des_temoins": base.intervalle(valeurs_temoins),
                          "choisis_moins_temoins": difference(valeurs_suivis, valeurs_temoins), "verdict": verdict}
            if verdict == "A_TESTER_SUR_DES_JOURS_NEUFS":
                resultat["couples_retenus"].append({"duree_s": horizon_ms // 1000, "sens": sens})
        resultat["horizons"][str(horizon_ms // 1000)] = bloc
    resultat["conclusion"] = "COUPLES_A_TESTER" if resultat["couples_retenus"] else "AUCUN_COUPLE"
    resultat["ecrit_a"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    resultat["duree_s"] = round(time.time() - debut, 1)
    with sortie.open("x", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(resultat, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(f"  {resultat['signaux']:,} signaux, {resultat['leaders']} leaders")
    for duree, bloc in resultat["horizons"].items():
        p = bloc["persistance"]
        rho = "non mesurable" if p["correlation"] is None else f"{p['correlation']:+.2f} [{p['bas']:+.2f} ; {p['haut']:+.2f}]"
        print(f"  {int(duree) // 60:>3} min | persistance sur {p['leaders']} leaders : correlation de rang {rho}")
        for sens in protocole.get("sens", ("suivi", "inverse")):
            s = bloc[sens]
            n, t, d = s["net_des_leaders_choisis"], s["net_des_temoins"], s["choisis_moins_temoins"]
            if not n["n"]:
                print(f"          {sens:<7} : aucun leader choisi")
                continue
            ecart = "-" if d["difference"] is None else f"{d['difference']:+.1f} [{d['bas']:+.1f} ; {d['haut']:+.1f}]"
            temoin = "-" if t["moyenne"] is None else f"{t['moyenne']:+.1f}"
            print(f"          {sens:<7} : leaders choisis {n['n']:>5} grappes, net {n['moyenne']:+6.1f} "
                  f"[{n['bas']:+.1f} ; {n['haut']:+.1f}] pb | temoins {temoin} pb | choisis - temoins {ecart} pb | {s['verdict']}")
    print(f"  conclusion : {resultat['conclusion']} {resultat['couples_retenus'] or ''}")
    print(f"  ecrit : {sortie}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
