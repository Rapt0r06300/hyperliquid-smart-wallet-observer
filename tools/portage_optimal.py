r"""PORTAGE OPTIMAL — mieux prévoir le funding et n'entrer que quand il paie ses coûts (6/12/2026). PAPER, lecture seule.

DEMANDE DE FLORENT, le 6/12/2026 : « Trouve des stratégies mathématiques complexes et rentables dans notre labo et notre
IA », puis « Fais tout ». L'audit du 5/12 : la seule mesure positive du projet est le PORTAGE COUVERT (comptant acheté,
contrat vendu, funding encaissé) — confirmé sur 42 jours jamais regardés (+0,40 % du capital), mais fragile (+0,01 % à
coûts doublés). Les mathématiques peuvent l'améliorer là où le coût ne mange pas tout : MIEUX PRÉVOIR le funding et
N'ENTRER QUE si la prévision paie le passage.

L'ÉPREUVE, ÉCRITE AVANT DE LA FAIRE (``PROTOCOLE``, gelé par ``--preenregistrer``, empreinte vérifiée par ``--mesurer``) :
* mêmes données, mêmes paires, mêmes coûts MESURÉS et mêmes filtres de paire que ``etude_portage_elargi.simuler`` ;
* 3 prévisions × 2 règles d'entrée = 6 réglages, dont la RÉFÉRENCE (moyenne 14 j, seuil 12 %/an) qui redonne
  exactement la simulation existante (test) ;
* découverte : jours < ``bascule`` ; confirmation : jours ≥ ``bascule`` ; le réglage retenu est celui de meilleure
  borne basse en découverte ; il n'est RETENU que s'il bat la référence en confirmation (rendement annualisé) avec un t
  de Newey-West > 0. ⚠ La confirmation reprend des jours déjà lus par l'étude du 1/12 (règle gelée) : elle ne suffit pas
  à prouver ; un réglage retenu est GELÉ puis jugé en avant, sur des jours jamais vus.

Usage : ``portage_optimal.py --preenregistrer`` puis ``portage_optimal.py --mesurer --paires <PAIRES.json>``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import etude_portage_elargi as E  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "portage_optimal"
PROTOCOLE: dict[str, Any] = {
    "previsions": {"moyenne_14": {"jours": 14}, "ewma_7": {"jours": 14, "demi_vie": 7},
                   "retrecie_14": {"jours": 14, "poids_transversal": 14}},
    "entrees": {"seuil_12": {"seuil_pct_an": 12.0}, "couvre_ses_couts": {"horizon_jours": 14, "marge": 2.0}},
    "reference": ["moyenne_14", "seuil_12"],
    "places": 4,
    "bascule": "2026-10-20",
    "niveau": 0.95,
    "critere": "meilleure borne basse en découverte ; retenu seulement si, en confirmation, rendement annualisé > celui de "
               "la référence ET t de Newey-West > 0 ; puis gel et jugement en avant",
}


def prevoir(passe: Any, prevision: str, moyenne_transversale: float | None = None) -> float:
    """Funding PAR JOUR prévu à partir des seuls jours PRÉCÉDENTS (``passe``, du plus ancien au plus récent)."""
    p = PROTOCOLE["previsions"][prevision]
    f = [float(x) for x in passe["funding"].to_numpy()[-int(p["jours"]):]]
    if prevision == "moyenne_14":
        return sum(f) / len(f)
    if prevision == "ewma_7":
        alpha = 1 - 0.5 ** (1 / float(p["demi_vie"]))
        poids = [(1 - alpha) ** (len(f) - 1 - i) for i in range(len(f))]
        return sum(w * x for w, x in zip(poids, f, strict=True)) / sum(poids)
    if prevision == "retrecie_14":
        moyenne = sum(f) / len(f)
        if moyenne_transversale is None:
            return moyenne
        k = float(p["poids_transversal"])
        return (len(f) * moyenne + k * moyenne_transversale) / (len(f) + k)
    raise ValueError(f"prévision inconnue : {prevision}")


def simuler_optimal(journaux: dict, couts: dict, prevision: str, entree: str, *, places: int | None = None) -> Any:
    """Même boucle que ``etude_portage_elargi.simuler`` (décision à 00 h avec les jours précédents, mêmes filtres de
    paire, mêmes coûts) ; seules la prévision et la règle d'entrée changent."""
    import pandas as pd

    places = int(PROTOCOLE["places"] if places is None else places)
    jours = sorted(set().union(*[set(j.index) for j in journaux.values()])) if journaux else []
    regle = PROTOCOLE["entrees"][entree]
    longueur = int(PROTOCOLE["previsions"][prevision]["jours"])
    tenues: set[str] = set()
    lignes = []
    for jour in jours:
        passes = {}
        for nom, j in journaux.items():
            passe = j[(j.index >= jour - longueur) & (j.index < jour)]
            if len(passe) < longueur or (passe["heures"] < 20).any() or jour not in j.index:
                continue
            if not (passe["rapport_sd"].fillna(1.0) < 0.003).all() or abs(passe["rapport"].mean() - 1) > 0.03:
                continue
            passes[nom] = passe
        transversale = (sum(float(p["funding"].mean()) for p in passes.values()) / len(passes)) if passes else None
        signaux = {n: prevoir(p, prevision, transversale) for n, p in passes.items()}
        if entree == "seuil_12":
            seuil = float(regle["seuil_pct_an"]) / 100 / 365
            garder = {n: seuil / 2 for n in signaux}
            entrer = {n: seuil for n in signaux}
        else:                                                   # le funding prévu sur l'horizon paie « marge » fois le passage
            h, marge = float(regle["horizon_jours"]), float(regle["marge"])
            entrer = {n: marge * 2 * couts[n] / h for n in signaux}
            garder = {n: couts[n] / h for n in signaux}
        cible = {n for n in tenues if signaux.get(n, -1.0) > garder.get(n, math.inf)}
        for n in sorted(signaux, key=signaux.get, reverse=True):
            if len(cible) >= places:
                break
            if n not in cible and signaux[n] > entrer[n]:
                cible.add(n)
        resultat = 0.0
        for n in cible | tenues:
            c = couts[n]
            if n in cible:
                r = journaux[n].loc[jour]
                resultat += float(r["funding"] + r["couverture"])
                if n not in tenues:
                    resultat -= c
            else:
                resultat -= c
        tenues = cible
        lignes.append({"jour": jour, "rendement": resultat / (places * 2), "tenues": len(tenues),
                       "paires": "+".join(sorted(tenues))})
    return pd.DataFrame(lignes).set_index("jour") if lignes else pd.DataFrame(columns=["rendement", "tenues", "paires"])


def borne_basse(r: Any, niveau: float) -> float | None:
    """Borne basse du rendement annualisé (écart-type de Newey-West, 5 retards)."""
    import statistics

    x = r.dropna()
    if len(x) < 10:
        return None
    t = E.t_newey_west(x)
    moyenne = float(x.mean())
    if not t or t != t or moyenne == 0:
        return None
    erreur = abs(moyenne / t)
    z = statistics.NormalDist().inv_cdf(niveau)
    return round(100 * 365 * (moyenne - z * erreur), 2)


def mesurer(journaux: dict, couts: dict) -> dict[str, Any]:
    bascule = E.jour_utc(PROTOCOLE["bascule"])
    tableau: dict[str, Any] = {}
    for prevision in PROTOCOLE["previsions"]:
        for entree in PROTOCOLE["entrees"]:
            s = simuler_optimal(journaux, couts, prevision, entree)
            dec, conf = s[s.index < bascule], s[s.index >= bascule]
            tableau[f"{prevision}|{entree}"] = {
                "decouverte": {**E.resumer(dec), "borne_basse_pct_an": borne_basse(dec["rendement"], PROTOCOLE["niveau"])},
                "confirmation": E.resumer(conf)}
    ref = "|".join(PROTOCOLE["reference"])
    candidats = {k: v for k, v in tableau.items() if k != ref and v["decouverte"].get("borne_basse_pct_an") is not None}
    choisi = max(candidats, key=lambda k: candidats[k]["decouverte"]["borne_basse_pct_an"]) if candidats else None
    retenu = False
    if choisi is not None:
        c, rc = tableau[choisi]["confirmation"], tableau[ref]["confirmation"]
        retenu = bool(c.get("annualise_pct", -1e9) > rc.get("annualise_pct", 1e9) and (c.get("t_newey_west") or 0) > 0)
    return {"tableau": tableau, "reference": ref, "choisi": choisi, "retenu": retenu}


def _empreinte(objet: Any) -> str:
    return hashlib.sha256(json.dumps(objet, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Portage optimal : prévision du funding et entrée qui paie ses coûts (PAPER).")
    groupe = ap.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--preenregistrer", action="store_true")
    groupe.add_argument("--mesurer", action="store_true")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--paires", default="", help="JSON : liste de {comptant, contrat} (même recensement que l'étude du 1/12)")
    a = ap.parse_args(argv)
    root = Path(a.root)
    dossier = root / SORTIE
    dossier.mkdir(parents=True, exist_ok=True)
    pre, res = dossier / "PORTAGE_OPTIMAL_PREENREGISTREMENT.json", dossier / "PORTAGE_OPTIMAL_RESULTAT.json"
    if a.preenregistrer:
        if pre.exists():
            print(f"[REFUS] déjà pré-enregistré : {pre}")
            return 2
        pre.write_text(json.dumps({"protocole": PROTOCOLE, "empreinte": _empreinte(PROTOCOLE),
                                   "ecrit_le": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "paper_read_only": True},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"pré-enregistré : {pre}")
        return 0
    if res.exists():
        print(f"[REFUS] déjà mesuré une fois : {res}")
        return 2
    gele = json.loads(pre.read_text(encoding="utf-8")) if pre.exists() else {}
    if gele.get("empreinte") != _empreinte(PROTOCOLE):
        print("[REFUS] pas de pré-enregistrement, ou protocole modifié : rien n'est mesuré.")
        return 2
    if not a.paires:
        print("[REFUS] --paires manquant (le recensement des paires de l'étude du 1/12).")
        return 2
    E._memoire_ok(4.0)
    paires = json.loads(Path(a.paires).read_text(encoding="utf-8"))
    pc, pp, fp = E.panneaux(root, paires, cache_seulement=True)
    ecarts = json.loads((root / E.ECARTS).read_text(encoding="utf-8")) if (root / E.ECARTS).is_file() else {}
    journaux, couts, negociable = E.journaux_canoniques(pc, pp, fp, paires, ecarts)
    journaux = {n: j for n, j in journaux.items() if negociable.get(n, False)}
    resultat = mesurer(journaux, couts)
    for k, v in resultat["tableau"].items():
        d, c = v["decouverte"], v["confirmation"]
        print(f"{k:<28} découverte {d.get('annualise_pct')} %/an (borne {d.get('borne_basse_pct_an')}) | confirmation "
              f"{c.get('annualise_pct')} %/an (t {c.get('t_newey_west')})", flush=True)
    print(f"choisi : {resultat['choisi']} -> {'RETENU (à geler puis juger en avant)' if resultat['retenu'] else 'non retenu'}")
    res.write_text(json.dumps({"empreinte": gele["empreinte"], **resultat, "paires": len(journaux),
                               "mesure_le": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
