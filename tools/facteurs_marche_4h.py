r"""Facteurs de marche -- echelle 4 HEURES (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Les signaux journaliers n'ont qu'une decision par jour. Ici, les memes idees sont rejouees sur les bougies de 4 heures
du coffre (du 04/08/2024 au verrou du 25/02/2026) : 6 signaux x 2 sens x 2 rythmes (chaque barre, chaque jour), en
portefeuille large, couts mesures, execution a la cloture de la barre SUIVANTE. Le funding d'une barre vaut le sixieme
de celui du jour. Le panel est coupe a la date du verrou : le hors-echantillon commun n'est jamais lu.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402

PAS_MS = 4 * 3_600_000
PAR_JOUR = 6
SIGNAUX = ("ret_1", "ret_6", "ret_42", "vol_180", "max_180", "volume_surprise")
CELLULES = [{"id": f"{s}|{'haut' if sens > 0 else 'bas'}|{reb}", "signal": s, "sens": sens, "rebalancement": reb, "large": True}
            for s in SIGNAUX for sens in (1, -1) for reb in (1, PAR_JOUR)]
#: memes regles que le protocole journalier, exprimees en barres de 4 h
PROTOCOLE = dataclasses.replace(F.Protocole(), min_jours_historique=90 * PAR_JOUR, fenetre_volume=30 * PAR_JOUR,
                                volume_min_usd=1e6 / PAR_JOUR, part_train=0.6, part_valid=0.4)


def bougies_4h(root: Path):
    for r in T._lignes(root, T._shards(root, "candle", "candles_4h")):
        if r.get("interval") == "4h" and "IRONFLOW" not in str(r.get("source") or "").upper():
            yield r


def signaux_4h(panel: F.Panel) -> dict[str, np.ndarray]:
    """Scores connus a la cloture de la barre t (fenetres finissant en t)."""
    close, vol = pd.DataFrame(panel.close), pd.DataFrame(panel.volume_usd)
    r = pd.DataFrame(F.rendements(panel))
    out = {f"ret_{k}": (close / close.shift(k) - 1.0).to_numpy() for k in (1, 6, 42)}
    out["vol_180"] = r.rolling(180, min_periods=144).std().to_numpy()
    out["max_180"] = r.rolling(180, min_periods=144).max().to_numpy()
    # un JOUR entier de volume (6 barres) contre la moyenne des 30 jours precedents : pas d'effet d'heure de la journee
    out["volume_surprise"] = (vol.rolling(6, min_periods=6).mean() / vol.shift(6).rolling(180, min_periods=144).mean()).to_numpy()
    return out


def _resume(net: np.ndarray, barres: np.ndarray, coupes: dict) -> dict:
    sel = (barres >= coupes["debut"]) & (barres <= coupes["fin_valid"]) & np.isfinite(net)
    x = net[sel]
    if x.size < 30 or x.std(ddof=1) == 0:
        return {"barres": int(x.size)}
    tr, va = sel & (barres <= coupes["fin_train"]), sel & (barres > coupes["fin_train"])
    return {"barres": int(x.size), "net_bps_par_jour": round(float(x.mean() * 1e4 * PAR_JOUR), 2),
            "sharpe_barre": float(x.mean() / x.std(ddof=1)),
            "sharpe_annualise": round(float(x.mean() / x.std(ddof=1) * (365 * PAR_JOUR) ** 0.5), 2),
            "train_bps_par_jour": round(float(net[tr].mean() * 1e4 * PAR_JOUR), 2),
            "valid_bps_par_jour": round(float(net[va].mean() * 1e4 * PAR_JOUR), 2)}


def mesurer(root: Path, *, tirages: int, ecrire: bool) -> dict:
    gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    derniere_barre = (int(gel["coupes"]["fin_valid"]) + 1) * PAR_JOUR - 1          # LE VERROU, en barres
    panel = F.borner(F.construire_panel(bougies_4h(root), T.funding(root), protocole=PROTOCOLE, pas_ms=PAS_MS), derniere_barre)
    assert int(panel.jours.max()) <= derniere_barre
    eligible = F.univers(panel, PROTOCOLE)
    mesurables = panel.jours[eligible.sum(axis=1) >= 4 * PROTOCOLE.par_jambe]
    coupes = F.decouper(mesurables, PROTOCOLE)
    r = F.rendements(panel)
    scores = signaux_4h(panel)
    couts = T.cout_par_coin(gel, panel.coins, PROTOCOLE)
    jour = lambda b: T._jour(int(b) // PAR_JOUR)                                    # noqa: E731
    resultats = []
    for c in CELLULES:
        sim = F.simuler(panel, r, eligible, scores[c["signal"]], sens=c["sens"], rebalancement=c["rebalancement"],
                        protocole=PROTOCOLE, cout_par_coin=couts, large=True)
        s = _resume(sim["net"], panel.jours, coupes)
        sel = (panel.jours >= coupes["debut"]) & np.isfinite(sim["brut"])
        s["brut_bps_par_jour"] = round(float(sim["brut"][sel].mean() * 1e4 * PAR_JOUR), 2) if sel.any() else None
        resultats.append({**c, **s})
    sortie = {"cellules": resultats, "coins": len(panel.coins), "barres": int(panel.jours.size),
              "periodes": {"debut": jour(coupes["debut"]), "fin_train": jour(coupes["fin_train"]), "fin_valid": jour(coupes["fin_valid"])},
              "rejets": panel.rejets, "eligibles_par_barre": round(float(eligible.sum(axis=1)[eligible.any(axis=1)].mean()), 1),
              "paper_read_only": True, "real_execution": False}
    if tirages:
        t0 = time.time()
        maxima = F.placebo_max(panel, r, eligible, scores, CELLULES, coupes, PROTOCOLE, tirages=tirages, cout_par_coin=couts)
        for x in resultats:
            x["p_placebo"] = float((1 + int((maxima >= x.get("sharpe_barre", float("-inf"))).sum())) / (1 + maxima.size))
        sortie["placebo"] = {"tirages": int(maxima.size), "secondes": round(time.time() - t0),
                             "max_median_annualise": round(float(np.median(maxima) * (365 * PAR_JOUR) ** 0.5), 2),
                             "max_q95_annualise": round(float(np.quantile(maxima, 0.95) * (365 * PAR_JOUR) ** 0.5), 2)}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "ECHELLE_4H.json", sortie)
        with (root / T.RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "ECHELLE_4H", "ts": time.time(), "tirages": tirages,
                                "meilleur_sharpe_annualise": max(x.get("sharpe_annualise", -99.0) for x in resultats)}) + chr(10))
    return sortie


CANDIDATE = "volume_surprise|haut|6"


def suivre(root: Path, *, ecrire: bool) -> dict:
    """Suivi PAPER de la cellule candidate : seules les barres STRICTEMENT posterieures au gel sortent d'ici (ni la
    periode de selection, ni le hors-echantillon historique). Le gel s'ecrit une seule fois."""
    gel_path = root / T.RAPPORTS / "ECHELLE_4H_GEL.json"
    if not gel_path.is_file():
        if not ecrire:
            return {"gel": "ABSENT"}
        mesure = json.loads((root / T.RAPPORTS / "ECHELLE_4H.json").read_text(encoding="utf-8"))
        cellule = next(c for c in mesure["cellules"] if c["id"] == CANDIDATE)
        T._ecrire(gel_path, {"gele_a": time.time(), "barre_gel": int(time.time() * 1000 // PAS_MS), "cellule": cellule,
                             "placebo": mesure.get("placebo"), "periodes_de_selection": mesure["periodes"],
                             "regle": "long les coins au volume inhabituel (6 barres contre les 180 precedentes), court les "
                                      "autres, poids par rang, rotation une fois par jour, execution a la barre suivante",
                             "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True, "real_execution": False})
    gel = json.loads(gel_path.read_text(encoding="utf-8"))
    c = gel["cellule"]
    gel_v8 = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    panel = F.construire_panel(bougies_4h(root), T.funding(root), protocole=PROTOCOLE, pas_ms=PAS_MS)
    eligible = F.univers(panel, PROTOCOLE)
    net = F.simuler(panel, F.rendements(panel), eligible, signaux_4h(panel)[c["signal"]], sens=c["sens"],
                    rebalancement=c["rebalancement"], protocole=PROTOCOLE,
                    cout_par_coin=T.cout_par_coin(gel_v8, panel.coins, PROTOCOLE), large=True)["net"]
    apres = panel.jours > int(gel["barre_gel"])
    x = net[apres & np.isfinite(net)]
    sortie = {"gele_le": T._jour(int(gel["barre_gel"]) // PAR_JOUR), "derniere_barre": T._jour(int(panel.jours.max()) // PAR_JOUR),
              "barres_possibles": int(apres.sum()), "barres_mesurees": int(x.size),
              "jours_de_suivi": round(x.size / PAR_JOUR, 1),
              "net_bps_par_jour": round(float(x.mean() * 1e4 * PAR_JOUR), 2) if x.size else None,
              "cumul_pct": round(float(x.sum() * 100), 3) if x.size else None,
              "sharpe_annualise": round(float(x.mean() / x.std(ddof=1) * (365 * PAR_JOUR) ** 0.5), 2) if x.size >= 30 and x.std(ddof=1) > 0 else None,
              "attendu_bps_par_jour": c.get("net_bps_par_jour"), "calcule_a": time.time(),
              "paper_read_only": True, "real_execution": False}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "SUIVI_ECHELLE_4H.json", sortie)
    return sortie


#: Version EXECUTABLE a 100 USD, pre-enregistree le 10/12/2026 a 12:10 (docs/audit/AVANCEMENT_OBJECTIF.md) AVANT toute
#: mesure de cette version (jamais mesuree, ni sur l'historique ni apres le gel). Meme regle que la cellule gelee, mais
#: 5 longs + 5 courts de 10 USD a poids egaux au lieu du portefeuille d'inference a ~48 lignes, dont aucune n'atteint
#: l'ordre minimal de 10 USD a 100 USD. Fenetre principale : barres STRICTEMENT posterieures a la derniere barre au
#: coffre a l'instant de l'enregistrement (124773 = 8/12/2026 12:00 UTC), que personne n'a vues.
GEL_100 = "ECHELLE_4H_100USD_GEL.json"
SUIVI_100 = "SUIVI_ECHELLE_4H_100USD.json"
BARRE_DEBUT_100 = 124_773
TIRAGES_100 = 10_000
JOURS_VERDICT_100, JOURS_REJET_MOYENNE_100 = 30, 90


def geler_100(root: Path, *, barre_debut: int = BARRE_DEBUT_100) -> dict:
    """Ecrit UNE fois la regle de la version a 100 USD, recopiee de la cellule gelee ; un second gel est refuse."""
    chemin = root / T.RAPPORTS / GEL_100
    if chemin.exists():
        raise SystemExit("la version 100 USD est deja gelee : son gel ne se reecrit jamais")
    parent_path = root / T.RAPPORTS / "ECHELLE_4H_GEL.json"
    if not parent_path.is_file():
        raise SystemExit("aucune cellule candidate gelee : pas de version 100 USD sans elle")
    parent = json.loads(parent_path.read_text(encoding="utf-8"))
    c = parent["cellule"]
    gel = {"gele_a": time.time(), "barre_debut": int(barre_debut), "barre_gel_parent": int(parent["barre_gel"]),
           "regle": {"nom": "volume_surprise_4h_100usd", "signal": c["signal"], "sens": int(c["sens"]),
                     "rebalancement": int(c["rebalancement"]), "large": False, "par_jambe": PROTOCOLE.par_jambe,
                     "poids_par_ligne": 0.5 / PROTOCOLE.par_jambe, "capital_usd": 100.0},
           "verdict": (f"IC 95 % bootstrap par blocs d'un jour ({TIRAGES_100} tirages) sur la fenetre neuve : PROMISING si "
                       f">= {JOURS_VERDICT_100} jours et borne basse > 0 ; REJECTED si >= {JOURS_VERDICT_100} jours et "
                       f"borne haute < 0, ou si >= {JOURS_REJET_MOYENNE_100} jours et moyenne <= 0 ; sinon MORE_DATA"),
           "pre_enregistrement": "docs/audit/AVANCEMENT_OBJECTIF.md, 10/12/2026 12:10",
           "limites": "arrondi des tailles non modelise (szDecimals absents) ; poids constants entre deux rotations",
           "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True, "real_execution": False}
    T._ecrire(chemin, gel)
    return gel


def verdict_100(resume: dict) -> str:
    """La regle ecrite d'avance. ``resume`` = sortie de ``F.resumer`` sur des barres (``n_jours`` y compte des barres)."""
    jours = int(resume.get("n_jours", 0)) / PAR_JOUR
    ic, moyenne = resume.get("ic95"), resume.get("moyenne_bps")
    if jours >= JOURS_VERDICT_100 and ic is not None:
        if ic[0] > 0:
            return "PROMISING"
        if ic[1] < 0:
            return "REJECTED"
    if jours >= JOURS_REJET_MOYENNE_100 and moyenne is not None and moyenne <= 0:
        return "REJECTED"
    return "MORE_DATA"


def suivre_100(root: Path, *, ecrire: bool) -> dict:
    """Suivi PAPER de la version a 100 USD. La fenetre neuve (apres ``barre_debut``) porte seule le verdict ; la fenetre
    entre le gel de la cellule et ``barre_debut`` est donnee a part : elle a deja ete vue a travers la version large."""
    if not (root / T.RAPPORTS / "ECHELLE_4H_GEL.json").is_file():
        raise SystemExit("aucune cellule candidate gelee : pas de version 100 USD sans elle")
    chemin = root / T.RAPPORTS / GEL_100
    if not chemin.is_file():
        if not ecrire:
            return {"gel": "ABSENT"}
        geler_100(root)
    gel = json.loads(chemin.read_text(encoding="utf-8"))
    r = gel["regle"]
    gel_v8 = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    panel = F.construire_panel(bougies_4h(root), T.funding(root), protocole=PROTOCOLE, pas_ms=PAS_MS)
    eligible, rendements = F.univers(panel, PROTOCOLE), F.rendements(panel)
    score, couts = signaux_4h(panel)[r["signal"]], T.cout_par_coin(gel_v8, panel.coins, PROTOCOLE)
    net = F.simuler(panel, rendements, eligible, score, sens=r["sens"], rebalancement=r["rebalancement"],
                    protocole=dataclasses.replace(PROTOCOLE, par_jambe=int(r["par_jambe"])), cout_par_coin=couts,
                    large=False)["net"]
    net_large = F.simuler(panel, rendements, eligible, score, sens=r["sens"], rebalancement=r["rebalancement"],
                          protocole=PROTOCOLE, cout_par_coin=couts, large=True)["net"]
    config = dataclasses.replace(PROTOCOLE, bloc_bootstrap_jours=PAR_JOUR, tirages=TIRAGES_100)   # blocs d'un jour

    def lire(serie: np.ndarray, debut: int, fin: int) -> dict:
        dedans = (panel.jours > debut) & (panel.jours <= fin)
        x = serie[dedans & np.isfinite(serie)] * 1e4                       # pb par barre
        e = F.resumer(x, config)
        e.update({"barres_possibles": int(dedans.sum()), "barres_mesurees": int(x.size), "jours": round(x.size / PAR_JOUR, 1),
                  "bloc_barres": PAR_JOUR, "tirages": TIRAGES_100})
        if x.size:
            e.update({"net_bps_par_jour": round(float(x.mean() * PAR_JOUR), 2), "cumul_pct": round(float(x.sum() / 100), 3)})
        if "ic95" in e:
            e["ic95_bps_par_jour"] = [round(float(b * PAR_JOUR), 2) for b in e["ic95"]]
        return e

    fin = int(panel.jours.max())
    neuve = lire(net, int(gel["barre_debut"]), fin)
    vue = {**lire(net, int(gel["barre_gel_parent"]), int(gel["barre_debut"])), "non_independante": True,
           "pourquoi": "fenetre deja vue a travers la version large avant l'enregistrement de cette version"}
    sortie = {"regle": r, "fenetre_neuve": neuve, "fenetre_deja_vue": vue,
              "large_meme_fenetre_neuve": lire(net_large, int(gel["barre_debut"]), fin),
              "verdict": verdict_100(neuve), "regle_du_verdict": gel["verdict"],
              "debut_fenetre_neuve": T._jour(int(gel["barre_debut"]) // PAR_JOUR), "derniere_barre": T._jour(fin // PAR_JOUR),
              "calcule_a": time.time(), "paper_read_only": True, "real_execution": False}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / SUIVI_100, sortie)
    return sortie


def oos(root: Path) -> dict:
    """Le regard UNIQUE sur les donnees jamais lues, pour la seule cellule candidate gelee. Irreversible : il est
    journalise AVANT la lecture et un second regard est refuse. Fenetre : toutes les barres posterieures au verrou
    (25/02/2026) et anterieures au gel de la candidate ; les deux moities sont donnees a part (exploration jusqu'au
    27/08/2026, puis les trois derniers mois, seuls promis au depart). Preuve si moyenne > 0 et p unilateral <= 5 %."""
    gel_path, regards = root / T.RAPPORTS / "ECHELLE_4H_GEL.json", root / T.RAPPORTS / "REGARDS_OOS.ndjson"
    if not gel_path.is_file():
        raise SystemExit("aucune cellule candidate gelee : l'OOS reste ferme")
    if regards.is_file() and regards.read_text(encoding="utf-8").strip():
        raise SystemExit("l'OOS a deja ete regarde une fois : il ne se rouvre pas")
    gel = json.loads(gel_path.read_text(encoding="utf-8"))
    c = gel["cellule"]
    gel_v8 = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    verrou = (int(gel_v8["coupes"]["fin_valid"]) + 1) * PAR_JOUR - 1
    with regards.open("a", encoding="utf-8") as h:                                # journalise AVANT de regarder
        h.write(json.dumps({"ts": time.time(), "elu": c["id"], "echelle": "4h", "gel": gel["gele_a"]}) + chr(10))
    panel = F.construire_panel(bougies_4h(root), T.funding(root), protocole=PROTOCOLE, pas_ms=PAS_MS)
    eligible = F.univers(panel, PROTOCOLE)
    net = F.simuler(panel, F.rendements(panel), eligible, signaux_4h(panel)[c["signal"]], sens=c["sens"],
                    rebalancement=c["rebalancement"], protocole=PROTOCOLE,
                    cout_par_coin=T.cout_par_coin(gel_v8, panel.coins, PROTOCOLE), large=True)["net"]
    config = dataclasses.replace(PROTOCOLE, bloc_bootstrap_jours=5 * PAR_JOUR)       # blocs de 5 jours
    charniere = (dt.date(2026, 8, 28) - dt.date(1970, 1, 1)).days * PAR_JOUR      # premiere barre des trois derniers mois

    def lire(debut: int, fin: int) -> dict:
        x = net[(panel.jours > debut) & (panel.jours <= fin) & np.isfinite(net)] * 1e4
        e = F.resumer(x, config)
        if x.size:
            e.update({"net_bps_par_jour": round(float(x.mean() * PAR_JOUR), 2), "cumul_pct": round(float(x.sum() / 100), 2),
                      "jours": round(x.size / PAR_JOUR, 1),
                      "sharpe_annualise": round(float(x.mean() / x.std(ddof=1) * (365 * PAR_JOUR) ** 0.5), 2) if x.size > 2 and x.std(ddof=1) > 0 else None})
        return e

    fin = int(gel["barre_gel"])
    tout = lire(verrou, fin)
    tout["prouve"] = bool(tout.get("n_jours", 0) >= 30 * PAR_JOUR and tout.get("moyenne_bps", -1.0) > 0
                          and tout.get("p_un_cote", 1.0) <= F.GARDE_FOUS["p_oos_max"])
    resultat = {"cellule": c, "attendu_bps_par_jour": c.get("net_bps_par_jour"), "oos": tout,
                "exploration_jusqu_au_27_08": lire(verrou, charniere - 1), "trois_derniers_mois": lire(charniere - 1, fin),
                "periode": [T._jour(verrou // PAR_JOUR + 1), T._jour(fin // PAR_JOUR)],
                "paper_read_only": True, "real_execution": False}
    T._ecrire(root / T.RAPPORTS / "OOS_4H.json", resultat)
    with (root / T.RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
        h.write(json.dumps({"evenement": "OOS_4H", "ts": time.time(), "prouve": tout["prouve"]}) + chr(10))
    return resultat


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--tirages", type=int, default=0, help="tirages du placebo (0 = mesure seule)")
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--suivi", action="store_true", help="suivi PAPER de la cellule candidate apres son gel")
    ap.add_argument("--oos", action="store_true", help="le regard UNIQUE et irreversible sur les donnees jamais lues")
    ap.add_argument("--suivi-100", action="store_true",
                    help="suivi PAPER de la version executable a 100 USD (5 + 5 lignes de 10 USD), geler une fois")
    a = ap.parse_args(argv)
    if a.suivi_100:
        print(json.dumps(suivre_100(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False))
        return 0
    if a.oos:
        print(json.dumps(oos(Path(a.root)), ensure_ascii=False, indent=1))
        return 0
    if a.suivi:
        print(json.dumps(suivre(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False))
        return 0
    s = mesurer(Path(a.root), tirages=a.tirages, ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "cellules"}, ensure_ascii=False))
    for x in sorted(s["cellules"], key=lambda x: -x.get("sharpe_barre", -9.0)):
        print(f"  {x['id']:26s} brut {x.get('brut_bps_par_jour')} net {x.get('net_bps_par_jour')} bps/j | Sharpe {x.get('sharpe_annualise')} | "
              f"TRAIN {x.get('train_bps_par_jour')} VALID {x.get('valid_bps_par_jour')} | p {x.get('p_placebo')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
