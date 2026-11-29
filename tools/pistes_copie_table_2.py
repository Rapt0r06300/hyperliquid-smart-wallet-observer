r"""Second lot de pistes de copie sur la table du moteur (29/11/2026). PAPER, lecture seule ; CopyVault.

Meme methode que le premier lot : table en cache (moteur non modifie), unite statistique = le jour, EXPLORATOIRE,
suivi PAPER seulement si net positif et |t| >= 3. Pistes declarees au registre avant mesure :
  102 combien de leaders ont un vrai avantage ? (t par leader sur ses moyennes journalieres, compare au hasard)
  19  largeur du consensus : nombre de leaders distincts qui entrent le meme jour, meme coin, meme sens
  23  premiere entree d'un leader sur un coin qu'il n'a jamais traite
  26  specialistes : paire leader-coin au passe gagnant (jours anterieurs seulement)
  27  session (Asie, Europe, Etats-Unis)
  40  apres un mouvement violent du coin sur 24 h
  41  ecart achat-vente bas (sous la mediane du coin)
  98  double fenetre : leader gagnant sur deux fenetres disjointes de 30 jours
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

SORTIE = P1.SORTIE.with_name("PISTES_COPIE_TABLE_2.json")


def avantage_par_leader(valeurs: np.ndarray, leaders: np.ndarray, jours: np.ndarray, jours_min: int = 20) -> dict:
    """t de Student de chaque leader sur ses MOYENNES JOURNALIERES (au moins ``jours_min`` jours). Sous le hasard pur,
    2,3 % des leaders depassent t = 2 ; on compare."""
    import pandas as pd

    ok = np.isfinite(valeurs)
    d = pd.DataFrame({"v": valeurs[ok], "l": leaders[ok], "j": jours[ok]}).groupby(["l", "j"])["v"].mean().reset_index()
    g = d.groupby("l")["v"].agg(["mean", "std", "count"])
    g = g[(g["count"] >= jours_min) & (g["std"] > 0)]
    if g.empty:
        return {"leaders_notes": 0}
    t = (g["mean"] / (g["std"] / np.sqrt(g["count"]))).to_numpy()
    n = int(t.size)
    return {"leaders_notes": n, "gagnants_t>=2": int((t >= 2).sum()), "attendus_par_hasard": round(0.0228 * n, 1),
            "perdants_t<=-2": int((t <= -2).sum()), "moyenne_des_t": round(float(t.mean()), 2),
            "meilleur_t": round(float(t.max()), 2), "pire_t": round(float(t.min()), 2),
            "leaders_a_moyenne_positive": int((g["mean"] > 0).sum())}


def double_fenetre(valeurs: np.ndarray, leaders: np.ndarray, jours: np.ndarray, minimum: int = 50) -> np.ndarray:
    """Vrai pour une decision si son leader avait une moyenne POSITIVE sur les jours [j-60, j-31] ET sur [j-30, j-1],
    avec au moins ``minimum`` decisions dans chacune. Ne lit que des jours anterieurs."""
    bon = np.zeros(valeurs.size, dtype=bool)
    ok = np.isfinite(valeurs)
    for l in np.unique(leaders):
        idx = np.flatnonzero((leaders == l) & ok)
        if idx.size < 2 * minimum:
            continue
        j, v = jours[idx], valeurs[idx]
        for jour in np.unique(jours[leaders == l]):
            a, b = (j >= jour - 60) & (j <= jour - 31), (j >= jour - 30) & (j <= jour - 1)
            if a.sum() >= minimum and b.sum() >= minimum and v[a].mean() > 0 and v[b].mean() > 0:
                bon[(leaders == l) & (jours == jour)] = True
    return bon


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1])
    jours, unite, coin = t["jour"].to_numpy(np.int64), t["unit"].to_numpy(str), t["coin"].to_numpy(str)
    S = lambda v, m: D.par_jour(np.where(m, v, np.nan), jours)                                      # noqa: E731
    n4, n24 = t["net_suivre_4h"].to_numpy(float), t["net_suivre_24h"].to_numpy(float)
    c4, c24 = t["net_contrer_4h"].to_numpy(float), t["net_contrer_24h"].to_numpy(float)
    b4 = t["brut_4h"].to_numpy(float)
    entree = t["action"].isin(["OPEN", "ADD"]).to_numpy()
    pistes: dict = {}
    # --- 102 : combien de leaders ont un vrai avantage ?
    pistes["102_vrai_avantage_par_leader"] = {"net_suivre_4h": avantage_par_leader(n4, unite, jours),
                                              "brut_4h (avant couts)": avantage_par_leader(b4, unite, jours),
                                              "net_contrer_4h": avantage_par_leader(c4, unite, jours)}
    # --- 19 : largeur du consensus
    cle = pd.Series(list(zip(jours[entree], coin[entree], t["signe"].to_numpy()[entree])))
    largeur_par_cle = pd.Series(unite[entree]).groupby(cle.values).nunique()
    largeur = np.zeros(len(t))
    largeur[entree] = cle.map(largeur_par_cle).to_numpy(float)
    pistes["19_largeur_du_consensus"] = {h: {"1 leader": S(v, entree & (largeur == 1)), "2 ou 3": S(v, entree & (largeur >= 2) & (largeur <= 3)),
                                             "4 ou plus": S(v, entree & (largeur >= 4))} for h, v in (("4h", n4), ("24h", n24))}
    # --- 23 : premiere entree d'un leader sur un coin (leader connu depuis au moins 14 jours)
    ordre = np.argsort(t["t0"].to_numpy(np.int64), kind="stable")
    premier_jour_unite = pd.Series(jours).groupby(unite).transform("min").to_numpy()
    rang_paire = np.zeros(len(t), dtype=np.int64)
    rang_paire[ordre] = pd.Series(np.char.add(np.char.add(unite[ordre], "|"), coin[ordre])).groupby(lambda i: 0).cumcount().to_numpy() * 0
    vu: set = set()
    nouveau = np.zeros(len(t), dtype=bool)
    for i in ordre:
        k = (unite[i], coin[i])
        if k not in vu:
            vu.add(k)
            nouveau[i] = True
    ancien = jours - premier_jour_unite >= 14
    pistes["23_premiere_entree_sur_un_coin"] = {h: {"coin nouveau pour le leader": S(v, entree & nouveau & ancien),
                                                    "coin deja traite": S(v, entree & ~nouveau & ancien)} for h, v in (("4h", n4), ("24h", n24))}
    # --- 26 : specialistes par paire leader-coin
    paire = np.char.add(np.char.add(unite, "|"), coin)
    note = P1.t_des_jours_passes(b4, paire, jours, minimum=30)
    pistes["26_specialistes_leader_coin"] = {"paires_notees": int(np.unique(paire[np.isfinite(note)]).size),
                                             "4h": {"suivre les paires gagnantes (t>=2)": S(n4, note >= 2), "contrer les paires perdantes (t<=-2)": S(c4, note <= -2)},
                                             "24h": {"suivre les paires gagnantes (t>=2)": S(n24, note >= 2), "contrer les paires perdantes (t<=-2)": S(c24, note <= -2)}}
    # --- 27 : session
    session = t["session"].to_numpy(str)
    pistes["27_session"] = {h: {s: S(v, session == s) for s in ("asie", "europe", "us")} for h, v in (("4h", n4), ("24h", n24))}
    # --- 40 : apres un mouvement violent
    mv = np.abs(t["mouvement_24h_bps"].to_numpy(float))
    pistes["40_apres_un_mouvement_violent"] = {h: {"mouvement 24 h >= 10 %": S(v, mv >= 1000), "mouvement 24 h < 3 %": S(v, mv < 300)}
                                               for h, v in (("4h", n4), ("24h", n24))}
    # --- 41 : ecart bas
    ecart = t["ecart_mesure"]
    if ecart.dtype == object:
        pistes["41_ecart_bas"] = {"note": "la colonne ecart_mesure est une etiquette (%s) : pas d'ecart a l'instant de la decision dans la table" % sorted(ecart.astype(str).unique())[:4]}
    else:
        med = ecart.groupby(coin).transform("median").to_numpy(float)
        e = ecart.to_numpy(float)
        pistes["41_ecart_bas"] = {h: {"sous la mediane du coin": S(v, e < med), "au-dessus": S(v, e >= med)} for h, v in (("4h", n4), ("24h", n24))}
    # --- 98 : double fenetre
    df = double_fenetre(b4, unite, jours)
    pistes["98_double_fenetre"] = {"decisions_concernees": int(df.sum()), "4h": {"suivre": S(n4, df)}, "24h": {"suivre": S(n24, df)}}
    sortie = {"table": tables[-1].name, "decisions": int(len(t)), "pistes": pistes, "paper_read_only": True, "real_execution": False,
              "calcule_a": time.time()}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    for k, v in s["pistes"]["102_vrai_avantage_par_leader"].items():
        print("  102", k, ":", v)
    lignes: list = []
    P1._aplatir("", {k: v for k, v in s["pistes"].items() if not k.startswith("102")}, lignes)
    for nom, x in lignes:
        print(f"  {nom[:88]:88s} {x['moyenne_bps']:+8.1f} bps  t {str(x.get('t_par_jour')):>6s}  n {x['decisions']:>7d}  j {x['jours']}")
    for k in ("41_ecart_bas", "98_double_fenetre", "26_specialistes_leader_coin"):
        extra = {a: b for a, b in s["pistes"][k].items() if not isinstance(b, dict)}
        if extra:
            print("  ", k, extra)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
