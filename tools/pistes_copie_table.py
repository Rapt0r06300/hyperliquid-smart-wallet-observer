r"""Sept pistes de copie testees sur la table de decisions du moteur (29/11/2026). PAPER, lecture seule ; CopyVault.

Lecture seule de la table en cache du moteur de copie (le moteur n'est pas modifie) et des bougies de 5 minutes.
Chaque piste est declaree au registre avant mesure ; l'unite statistique est le JOUR. Tout est EXPLORATOIRE : une
piste ne merite un suivi PAPER que si son net est positif avec |t| >= 3 (une vingtaine de comparaisons).

  3  entree des le premier fill du leader, au lieu d'attendre la cloture de l'agregat (6 minutes apres le dernier fill)
  5  taille inhabituelle pour CE leader (ecart a sa propre moyenne, connue avant la decision)
  6  decisions dont la position encaisse le funding
  8  tri par modele regularise, en marche avant (ne copier que le meilleur dixieme)
  9  accord du prix recent (les 5 minutes avant l'entree vont dans le sens du leader) -- approximation du carnet
  10 contrer les ouvertures, en entree passive (2,5 bps economises par cote, mesure du 29/11)
  11 contrer les perdants chroniques (note calculee sur les jours ANTERIEURS seulement)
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

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "copiabilite" / "PISTES_COPIE_TABLE.json"
ECONOMIE_PASSIVE_BPS = 5.0                     # 2,5 bps par cote, mesure EXECUTION_PASSIVE.json
HORIZONS_H = (4, 12, 24, 48)


def z_expansif(valeurs: np.ndarray, groupes: np.ndarray, ordre_temps: np.ndarray, minimum: int = 30) -> np.ndarray:
    """Ecart de chaque valeur a la moyenne des valeurs ANTERIEURES du meme groupe, en ecarts-types. NaN tant que le
    groupe n'a pas ``minimum`` valeurs passees. La valeur courante n'entre jamais dans sa propre reference."""
    z = np.full(valeurs.size, np.nan)
    ordre = np.lexsort((ordre_temps, groupes))
    g, v = groupes[ordre], valeurs[ordre]
    debut = 0
    for fin in range(1, g.size + 1):
        if fin == g.size or g[fin] != g[debut]:
            x = v[debut:fin]
            n = np.arange(x.size)
            s, s2 = np.concatenate([[0.0], np.cumsum(x)[:-1]]), np.concatenate([[0.0], np.cumsum(x * x)[:-1]])
            with np.errstate(invalid="ignore", divide="ignore"):
                m = s / n
                var = (s2 - n * m * m) / (n - 1)
                zz = (x - m) / np.sqrt(var)
            zz[(n < minimum) | ~np.isfinite(zz)] = np.nan
            z[ordre[debut:fin]] = zz
            debut = fin
    return z


def t_des_jours_passes(valeurs: np.ndarray, groupes: np.ndarray, jours: np.ndarray, minimum: int = 100) -> np.ndarray:
    """Pour chaque decision : t de Student de la moyenne des valeurs du meme groupe sur les jours STRICTEMENT anterieurs
    (NaN sous ``minimum`` decisions passees). Sert a noter un leader sans jamais lire le jour en cours."""
    t = np.full(valeurs.size, np.nan)
    ok = np.isfinite(valeurs)
    for g in np.unique(groupes):
        idx = np.flatnonzero((groupes == g) & ok)
        if idx.size < minimum:
            continue
        idx = idx[np.argsort(jours[idx], kind="stable")]
        j, x = jours[idx], valeurs[idx]
        s, s2 = np.cumsum(x), np.cumsum(x * x)
        avant = np.searchsorted(j, j, "left")                  # nombre de decisions des jours anterieurs
        n = avant.astype(float)
        with np.errstate(invalid="ignore", divide="ignore"):
            m = np.where(avant > 0, s[np.maximum(avant - 1, 0)] / n, np.nan)
            var = (np.where(avant > 0, s2[np.maximum(avant - 1, 0)], np.nan) - n * m * m) / (n - 1)
            tt = m / np.sqrt(var / n)
        tt[(avant < minimum) | ~np.isfinite(tt)] = np.nan
        t[idx] = tt
    return t


def ridge_marche_avant(x: np.ndarray, y: np.ndarray, jours: np.ndarray, *, penalite: float = 100.0, purge: int = 2,
                       depart: int = 20, pas: int = 7) -> np.ndarray:
    """Prevision de ``y`` par regression ridge, entrainee sur les jours <= j - purge et reestimee tous les ``pas`` jours.
    Les variables sont centrees-reduites sur l'echantillon d'entrainement seulement. NaN avant ``depart`` jours."""
    prevu = np.full(y.size, np.nan)
    u = np.unique(jours)
    poids, stats, dernier = None, None, None
    for k, j in enumerate(u):
        if k < depart:
            continue
        if poids is None or k - dernier >= pas:
            tr = (jours <= j - purge) & np.isfinite(y)
            if tr.sum() < 1000:
                continue
            mu, sd = x[tr].mean(axis=0), x[tr].std(axis=0)
            sd[sd == 0] = 1.0
            a = (x[tr] - mu) / sd
            poids = np.linalg.solve(a.T @ a + penalite * np.eye(a.shape[1]), a.T @ (y[tr] - y[tr].mean()))
            stats, dernier = (mu, sd, float(y[tr].mean())), k
        m = jours == j
        prevu[m] = ((x[m] - stats[0]) / stats[1]) @ poids + stats[2]
    return prevu


def _variables(t) -> np.ndarray:
    import pandas as pd

    cat = pd.get_dummies(t[["action", "agressif", "tendance", "session", "taille", "consensus", "opposition", "funding"]].astype(str),
                         dtype=float)
    num = np.column_stack([np.log(np.maximum(t["notional"].to_numpy(float), 1.0)), np.log1p(t["n_fills"].to_numpy(float)),
                           np.clip(np.nan_to_num(t["mouvement_24h_bps"].to_numpy(float)), -3000, 3000),
                           np.nan_to_num(t["cout_bps"].to_numpy(float))])
    return np.column_stack([cat.to_numpy(float), num])


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    if not tables:
        raise SystemExit("aucune table de decisions en cache : rien n'est mesure")
    t = pd.read_parquet(tables[-1])
    jours = t["jour"].to_numpy(np.int64)
    S = lambda v, m=None: D.par_jour(np.where(m, v, np.nan) if m is not None else v, jours)          # noqa: E731
    net = {h: (t[f"net_suivre_{h}h"].to_numpy(float), t[f"net_contrer_{h}h"].to_numpy(float), t[f"brut_{h}h"].to_numpy(float))
           for h in HORIZONS_H}
    action, agressif = t["action"].to_numpy(str), t["agressif"].to_numpy(str)
    ouverture = action == "OPEN"
    entree_ou_renfort = np.isin(action, ["OPEN", "ADD"])
    sortie: dict = {"table": tables[-1].name, "decisions": int(len(t)), "jours": int(np.unique(jours).size), "pistes": {},
                    "seuil": "net positif ET |t| >= 3 pour meriter un suivi PAPER", "paper_read_only": True,
                    "real_execution": False, "calcule_a": time.time()}
    # --- 3 : entree au premier fill contre entree a la cloture de l'agregat (bougies 5 min, mouvements BRUTS)
    bougies = D.bougies_5m(root)
    m0 = {k: np.full(len(t), np.nan) for k in ("apres_5", "apres_15", "apres_60", "apres_240")}
    m1 = {k: np.full(len(t), np.nan) for k in m0}
    accord = np.full(len(t), np.nan)
    for coin, idx in t.groupby("coin").indices.items():
        if coin not in bougies:
            continue
        clot, prix = bougies[coin]
        g = t.iloc[idx]
        sg, en = g["signe"].to_numpy(float), g["entree"].to_numpy(float)
        a = D.marquer(clot, prix, g["t0"].to_numpy(np.int64), sg, en)
        b = D.marquer(clot, prix, g["t_available"].to_numpy(np.int64), sg, en)
        for k in m0:
            m0[k][idx], m1[k][idx] = a[k], b[k]
        i = np.searchsorted(clot, g["t_available"].to_numpy(np.int64), "left")
        bon = (i > 0) & (i < clot.size)
        i = np.clip(i, 1, clot.size - 1)
        bon &= (clot[i] - clot[i - 1]) == D.PAS_MS
        accord[idx] = np.where(bon, sg * (prix[i] / prix[i - 1] - 1.0) * 1e4, np.nan)
    sortie["pistes"]["3_entree_au_premier_fill"] = {
        "attente_mediane_s": float(np.median((t["t_available"] - t["t0"]).to_numpy(float)) / 1000.0),
        "entrees_et_renforts": {k: {"premier_fill": S(m0[k], entree_ou_renfort), "cloture_agregat": S(m1[k], entree_ou_renfort)} for k in m0},
        "ouvertures": {k: {"premier_fill": S(m0[k], ouverture), "cloture_agregat": S(m1[k], ouverture)} for k in m0},
        "note": "mouvements bruts dans le sens du leader ; cout aller-retour median a retirer : %.1f bps" % float(t["cout_bps"].median())}
    # --- 5 : taille inhabituelle pour ce leader
    z = z_expansif(np.log(np.maximum(t["notional"].to_numpy(float), 1.0)), t["unit"].to_numpy(str), t["t0"].to_numpy(np.int64))
    sortie["pistes"]["5_taille_inhabituelle"] = {
        f"{h}h": {"z>=2": S(net[h][0], z >= 2), "z entre -1 et 1": S(net[h][0], np.abs(z) <= 1), "z<=-2": S(net[h][0], z <= -2)}
        for h in (4, 24)}
    # --- 6 : la position encaisse le funding
    fund = t["funding"].to_numpy(str)
    sortie["pistes"]["6_encaisse_le_funding"] = {f"{h}h": {"recoit": S(net[h][0], fund == "recoit"), "paie": S(net[h][0], fund == "paie")}
                                                 for h in (24, 48)}
    # --- 8 : tri par modele, marche avant
    x = _variables(t)
    bloc8 = {}
    for h in (4, 24):
        y = np.clip(net[h][0], -500, 500)
        prevu = ridge_marche_avant(x, y, jours)
        haut, bas = np.zeros(len(t), dtype=bool), np.zeros(len(t), dtype=bool)
        for j in np.unique(jours[np.isfinite(prevu)]):
            m = (jours == j) & np.isfinite(prevu)
            if m.sum() >= 50:
                q9, q1 = np.quantile(prevu[m], [0.9, 0.1])
                haut |= m & (prevu >= q9)
                bas |= m & (prevu <= q1)
        bloc8[f"{h}h"] = {"suivre_le_meilleur_dixieme": S(net[h][0], haut), "contrer_le_pire_dixieme": S(net[h][1], bas),
                          "tout_suivre_meme_periode": S(net[h][0], np.isfinite(prevu))}
    sortie["pistes"]["8_tri_par_modele"] = bloc8
    # --- 9 : accord du prix recent (5 minutes avant l'entree)
    sortie["pistes"]["9_accord_du_prix_recent"] = {
        k: {"accord": S(m1[k], entree_ou_renfort & (accord > 0)), "desaccord": S(m1[k], entree_ou_renfort & (accord < 0))}
        for k in ("apres_15", "apres_60", "apres_240")}
    # --- 10 : contrer les ouvertures en entree passive
    sortie["pistes"]["10_contrer_les_ouvertures_en_passif"] = {
        f"{h}h": {"toutes": S(net[h][1] + ECONOMIE_PASSIVE_BPS, ouverture),
                  "agressives": S(net[h][1] + ECONOMIE_PASSIVE_BPS, ouverture & (agressif == "oui")),
                  "passives": S(net[h][1] + ECONOMIE_PASSIVE_BPS, ouverture & (agressif == "non"))} for h in HORIZONS_H}
    # --- 11 : contrer les perdants chroniques, suivre les gagnants chroniques (note sur les jours anterieurs)
    note = t_des_jours_passes(net[4][2], t["unit"].to_numpy(str), jours)
    sortie["pistes"]["11_perdants_et_gagnants_chroniques"] = {
        "leaders_notes": int(np.unique(t["unit"].to_numpy(str)[np.isfinite(note)]).size),
        **{f"{h}h": {"contrer_les_perdants (t<=-2)": S(net[h][1], note <= -2), "suivre_les_gagnants (t>=2)": S(net[h][0], note >= 2),
                     "suivre_les_autres": S(net[h][0], np.abs(note) < 2)} for h in (4, 24)}}
    if ecrire:
        cible = root / SORTIE
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def _aplatir(prefixe: str, noeud, lignes: list) -> None:
    if isinstance(noeud, dict) and "moyenne_bps" in noeud:
        lignes.append((prefixe, noeud))
    elif isinstance(noeud, dict):
        for k, v in noeud.items():
            _aplatir(f"{prefixe} | {k}" if prefixe else str(k), v, lignes)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "pistes"}, ensure_ascii=False))
    lignes: list = []
    _aplatir("", s["pistes"], lignes)
    for nom, x in lignes:
        print(f"  {nom[:92]:92s} {x['moyenne_bps']:+8.1f} bps  t {str(x.get('t_par_jour')):>6s}  n {x['decisions']:>7d}  j {x['jours']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
