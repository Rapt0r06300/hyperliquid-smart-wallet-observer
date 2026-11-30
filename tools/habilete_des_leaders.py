r"""Y a-t-il une vraie dispersion d'habilete entre leaders ? (29/11/2026). PAPER, lecture seule ; CopyVault.

Toutes les idees « choisir les bons leaders » (modele hierarchique 99, habilete qui derive 100, repartition apprise
101, taille du compte 103, discipline 104, risque pris 30, petits trades 31, changement de style 33, groupes 34)
supposent que certains leaders sont vraiment meilleurs que d'autres. On le mesure directement, avant de les construire.

Pour chaque leader : moyenne de ses jours (rendement brut a 4 h d'une copie, AVANT couts, moins la moyenne de tous les
leaders ce jour-la pour retirer l'effet du marche) et erreur de cette moyenne. Modele a effets aleatoires
(DerSimonian-Laird) : la dispersion observee entre leaders = bruit de mesure + vraie dispersion ``tau``.
  tau = 0            -> les leaders ne se distinguent pas : tout classement trie du bruit ;
  tau > 0            -> on en deduit l'habilete « retrecie » de chacun (la meilleure estimation honnete) et on regarde
                        si le meilleur depasse le cout d'une copie.
Declare au registre avant mesure. EXPLORATOIRE.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import decroissance_avantage_leader as D  # noqa: E402
import pistes_copie_table as P1  # noqa: E402

SORTIE = P1.SORTIE.with_name("HABILETE_DES_LEADERS.json")


def effets_aleatoires(moyennes: np.ndarray, erreurs: np.ndarray) -> dict:
    """DerSimonian-Laird. Renvoie la moyenne commune, ``tau`` (ecart-type de la VRAIE habilete entre unites), Q, ses
    degres de liberte, la part de dispersion non due au bruit (I2) et les moyennes retrecies de chaque unite."""
    w = 1.0 / erreurs ** 2
    commune = float((w * moyennes).sum() / w.sum())
    q = float((w * (moyennes - commune) ** 2).sum())
    ddl = moyennes.size - 1
    c = float(w.sum() - (w ** 2).sum() / w.sum())
    tau2 = max(0.0, (q - ddl) / c) if c > 0 else 0.0
    w2 = 1.0 / (erreurs ** 2 + tau2)
    commune2 = float((w2 * moyennes).sum() / w2.sum())
    retrecies = commune2 + tau2 / (tau2 + erreurs ** 2) * (moyennes - commune2)
    return {"commune": commune2, "tau": tau2 ** 0.5, "q": q, "ddl": ddl, "i2": max(0.0, (q - ddl) / q) if q > 0 else 0.0,
            "retrecies": retrecies}


def par_leader(valeurs: np.ndarray, leaders: np.ndarray, jours: np.ndarray, jours_min: int = 10, sens: np.ndarray | None = None):
    """Moyenne et erreur de chaque leader sur ses moyennes journalieres, marche du jour retire. Au moins ``jours_min`` jours.
    Avec ``sens`` : chaque decision est d'abord comparee a la moyenne du jour des decisions de MEME sens (un vendeur
    pendant une baisse n'est pas habile pour autant)."""
    import pandas as pd

    d = pd.DataFrame({"u": leaders, "j": jours, "v": valeurs}).dropna()
    if sens is not None:
        d["s"] = np.asarray(sens)[d.index.to_numpy()]
        d["v"] = d["v"] - d.groupby(["j", "s"])["v"].transform("mean")
    m = d.groupby(["u", "j"], sort=False)["v"].mean().reset_index()
    m["v"] = m["v"] - m.groupby("j")["v"].transform("mean")                 # exces sur la moyenne des leaders du jour
    g = m.groupby("u")["v"].agg(["mean", "std", "size"])
    g = g[(g["size"] >= jours_min) & (g["std"] > 0)]
    return g.index.to_numpy(str), g["mean"].to_numpy(float), (g["std"] / g["size"] ** 0.5).to_numpy(float), g["size"].to_numpy(int)


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd
    from scipy import stats

    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["unit", "jour", "action", "signe", "brut_4h", "brut_24h", "cout_bps"])
    entree = t["action"].isin(["OPEN", "ADD"]).to_numpy()
    cout = float(np.nanmedian(t["cout_bps"].to_numpy(float)))
    sortie: dict = {"table": tables[-1].name, "cout_median_d_une_copie_bps": round(cout, 1), "horizons": {},
                    "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for h in ("brut_4h", "brut_24h"):
        noms, m, e, n = par_leader(np.where(entree, t[h].to_numpy(float), np.nan), t["unit"].to_numpy(str), t["jour"].to_numpy(np.int64))
        r = effets_aleatoires(m, e)
        p = float(stats.chi2.sf(r["q"], r["ddl"]))
        meilleur = int(np.argmax(r["retrecies"]))
        sortie["horizons"][h] = {
            "leaders": int(m.size), "jours_medians_par_leader": int(np.median(n)),
            "dispersion_observee_bps": round(float(m.std(ddof=1)), 1), "erreur_de_mesure_typique_bps": round(float(np.median(e)), 1),
            "tau_vraie_dispersion_bps": round(r["tau"], 2), "q": round(r["q"], 1), "ddl": r["ddl"], "p_de_q": round(p, 4),
            "part_de_la_dispersion_non_due_au_bruit": round(r["i2"], 3),
            "meilleur_leader_observe_bps": round(float(m.max()), 1), "meilleur_leader_retreci_bps": round(float(r["retrecies"][meilleur]), 1),
            "leaders_dont_l_habilete_retrecie_depasse_le_cout": int((r["retrecies"] > cout).sum()),
            "lecture": "habilete en EXCES sur la moyenne des leaders du jour, avant couts ; pour gagner, il faudrait depasser le cout"}
    # --- controles declares apres la premiere lecture : sens du marche, puis tenue d'une moitie a l'autre
    signe, jours, unite = t["signe"].to_numpy(float), t["jour"].to_numpy(np.int64), t["unit"].to_numpy(str)
    sortie["controle"] = {}
    for h in ("brut_4h", "brut_24h"):
        v = np.where(entree, t[h].to_numpy(float), np.nan)
        noms, m, e, n = par_leader(v, unite, jours, sens=signe)
        r = effets_aleatoires(m, e)
        bloc = {"1_reference_de_meme_sens": {"leaders": int(m.size), "tau_vraie_dispersion_bps": round(r["tau"], 2),
                                              "p_de_q": round(float(stats.chi2.sf(r["q"], r["ddl"])), 4),
                                              "meilleur_leader_retreci_bps": round(float(r["retrecies"].max()), 1),
                                              "leaders_au_dessus_du_cout": int((r["retrecies"] > cout).sum())}}
        dense = np.unique(jours[entree & np.isfinite(v)])
        coupe = dense[int(dense.size * 0.5)]
        a1 = par_leader(np.where(jours < coupe, v, np.nan), unite, jours, jours_min=5, sens=signe)
        a2 = par_leader(np.where(jours >= coupe, v, np.nan), unite, jours, jours_min=5, sens=signe)
        communs = np.intersect1d(a1[0], a2[0])
        if communs.size >= 20:
            i1, i2 = np.searchsorted(a1[0], communs), np.searchsorted(a2[0], communs)
            note = effets_aleatoires(a1[1][i1], a1[2][i1])["retrecies"]
            suite, quart = a2[1][i2], max(1, communs.size // 4)
            ordre = np.argsort(note)
            haut, bas = suite[ordre[-quart:]], suite[ordre[:quart]]
            ecart = float(haut.mean() - bas.mean())
            se = float((haut.var(ddof=1) / haut.size + bas.var(ddof=1) / bas.size) ** 0.5)
            bloc["2_deux_moities"] = {"leaders_presents_dans_les_deux": int(communs.size), "jour_de_coupe": int(coupe),
                                      "correlation_de_rang": round(float(stats.spearmanr(note, suite)[0]), 3),
                                      "seconde_moitie_meilleur_quart_bps": round(float(haut.mean()), 1),
                                      "seconde_moitie_pire_quart_bps": round(float(bas.mean()), 1),
                                      "ecart_bps": round(ecart, 1), "t_de_l_ecart": round(ecart / se, 2) if se > 0 else None}
        sortie["controle"][h] = bloc
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


# --------------------------------------------------------------------------- test EN AVANT : gel, puis suivi
#
# Le controle du 29/11 laisse la question ouverte : dispersion reelle a 24 h (tau = 18 bps, sens du marche retire), mais
# 27 leaders seulement pour verifier qu'elle TIENT dans le temps (t 1,1). Plutot que de fouiller le passe, on ecrit
# aujourd'hui la liste des leaders les mieux et les moins bien notes, une seule fois, et on regarde ensuite.

GEL = P1.SORTIE.with_name("HABILETE_GEL.json")
SUIVI = P1.SORTIE.with_name("SUIVI_HABILETE.json")
CRITERE = ("apres au moins 30 jours de suivi : piste candidate seulement si copier les MEILLEURS rend un net positif "
           "(apres couts) avec t >= 3 sur les jours, et plus que copier les PIRES ; sinon close")


def classer(table) -> dict:
    """Habilete retrecie a 24 h de chaque leader (reference de meme sens, au moins 10 jours) ; meilleur et pire quart."""
    entree = table["action"].isin(["OPEN", "ADD"]).to_numpy()
    v = np.where(entree, table["brut_24h"].to_numpy(float), np.nan)
    noms, m, e, n = par_leader(v, table["unit"].to_numpy(str), table["jour"].to_numpy(np.int64), sens=table["signe"].to_numpy(float))
    r = effets_aleatoires(m, e)
    ordre = np.lexsort((m, r["retrecies"]))                     # 30/11 : a note egale (tau = 0), la moyenne brute departage
    quart = max(1, noms.size // 4)
    return {"leaders_notes": int(noms.size), "tau_bps": round(r["tau"], 2),
            "meilleurs": [str(x) for x in noms[ordre[-quart:]][::-1]], "pires": [str(x) for x in noms[ordre[:quart]]],
            "habilete_retrecie_bps": {str(noms[i]): round(float(r["retrecies"][i]), 2) for i in ordre[::-1]}}


def geler(root: Path, *, now: float | None = None) -> dict:
    """Ecrit la liste UNE SEULE FOIS. Un gel existant n'est jamais reecrit."""
    import pandas as pd

    chemin = root / GEL
    if chemin.is_file():
        return json.loads(chemin.read_text(encoding="utf-8"))
    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["unit", "jour", "action", "signe", "brut_24h"])
    gel = {"gele_a": time.time() if now is None else now, "table": tables[-1].name, "dernier_jour_utilise": int(t["jour"].max()),
           "regle": "habilete retrecie a 24 h (effets aleatoires, reference de meme sens, au moins 10 jours) ; meilleur et pire quart",
           "critere": CRITERE, **classer(t), "note": "ecrit une seule fois ; jamais modifie", "paper_read_only": True,
           "real_execution": False}
    chemin.write_text(json.dumps(gel, ensure_ascii=False, indent=1), encoding="utf-8")
    return gel


def suivre(root: Path, *, ecrire: bool = True) -> dict:
    """Net d'une copie a 24 h (apres couts) des leaders geles, sur les seuls jours POSTERIEURS au gel."""
    import pandas as pd

    gel = json.loads((root / GEL).read_text(encoding="utf-8"))
    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["unit", "jour", "action", "net_suivre_24h"])
    t = t[(t["jour"] > int(gel["dernier_jour_utilise"]) + 1) & t["action"].isin(["OPEN", "ADD"])]      # +1 : le resultat a 24 h du dernier jour deborde
    jours, unite, net = t["jour"].to_numpy(np.int64), t["unit"].to_numpy(str), t["net_suivre_24h"].to_numpy(float)
    etat = {"table": tables[-1].name, "jours_depuis_le_gel": int(np.unique(jours[np.isfinite(net)]).size), "critere": gel["critere"],
            "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for nom in ("meilleurs", "pires"):
        etat[nom] = D.par_jour(np.where(np.isin(unite, gel[nom]), net, np.nan), jours)
    etat["etat"] = "EN ATTENTE DE DONNEES" if etat["jours_depuis_le_gel"] < 30 else "A JUGER"
    if ecrire:
        (root / SUIVI).write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    return etat


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--geler", action="store_true", help="ecrit une fois la liste des leaders les mieux et les moins bien notes")
    ap.add_argument("--suivre", action="store_true", help="mesure ces leaders sur les jours posterieurs au gel")
    a = ap.parse_args(argv)
    if a.geler:
        g = geler(Path(a.root))
        print(json.dumps({k: v for k, v in g.items() if k != "habilete_retrecie_bps"}, ensure_ascii=False)[:900])
        return 0
    if a.suivre:
        print(json.dumps(suivre(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False))
        return 0
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print("cout median d'une copie :", s["cout_median_d_une_copie_bps"], "bps")
    for h, x in s["horizons"].items():
        print(f"  {h} : {x}")
    for h, x in s.get("controle", {}).items():
        for k, v in x.items():
            print(f"  CONTROLE {h} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
