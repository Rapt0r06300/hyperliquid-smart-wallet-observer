r"""Courbe de decroissance de l'avantage du leader (29/11/2026). PAPER, lecture seule ; famille CopyVault.

Le moteur de copie juge a 4, 12, 24 et 48 heures. Question : que vaut une decision de leader 5, 15, 30, 60 minutes et
4 heures APRES l'instant ou un copieur peut vraiment entrer ? Et combien le prix a-t-il deja bouge avant ?

Lecture seule de la table de decisions deja calculee par le moteur (cache parquet : aucun recalcul, peu de memoire) et
des bougies de 5 minutes du coffre. Entree du copieur = cloture de la premiere bougie de 5 min qui se TERMINE apres
l'instant ou la decision est connue (jamais un prix anterieur). Rendements dans le sens du leader, en points de base.
Unite statistique = le JOUR (les decisions d'un meme jour sont liees) : moyenne des jours et t de Student sur les jours.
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

import facteurs_marche as T  # noqa: E402

CACHE = Path("runtime") / "research_lab" / "data" / "decouverte_cache"
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "copiabilite" / "DECROISSANCE_AVANTAGE_LEADER.json"
PAS_MS = 5 * 60_000
HORIZONS_MIN = (5, 15, 30, 60, 240)
HORIZONS_NETS_H = (4, 12, 24, 48)


def bougies_5m(root: Path) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Par coin : instants de CLOTURE (ms, tries, sans doublon) et prix de cloture des bougies de 5 min terminees."""
    brut: dict[str, dict[int, tuple[float, float]]] = {}
    for r in T._lignes(root, T._shards(root, "candle", "candles_5m")):
        coin, t, c, recv = r.get("coin"), r.get("t_ms"), r.get("c"), r.get("recv_ms")
        if r.get("interval") != "5m" or not isinstance(coin, str) or not isinstance(t, int) or t % PAS_MS:
            continue
        try:
            c = float(c)
        except (TypeError, ValueError):
            continue
        if not isinstance(recv, (int, float)) or recv < t + PAS_MS or not c > 0:
            continue                                            # bougie encore en cours a la reception : refusee
        d = brut.setdefault(coin, {})
        if t not in d or d[t][0] < recv:
            d[t] = (float(recv), c)
    return {coin: (np.array(sorted(d), dtype=np.int64) + PAS_MS, np.array([d[k][1] for k in sorted(d)]))
            for coin, d in brut.items() if len(d) >= 100}


def marquer(clotures: np.ndarray, prix: np.ndarray, t_connu: np.ndarray, signe: np.ndarray, t_leader: np.ndarray,
            horizons_min: tuple[int, ...] = HORIZONS_MIN) -> dict[str, np.ndarray]:
    """Pour chaque decision : rendement du copieur a chaque horizon et mouvement deja fait avant son entree (bps),
    mesure depuis le prix de marche a l'instant du DERNIER FILL du leader (``t_leader``, en ms).

    30/11/2026 : la version precedente recevait la colonne ``entree`` de la table -- un INSTANT en millisecondes, pas
    un prix -- et la divisait comme un prix : d'ou les « centaines de bps » absurdes notees le 29/11. La table du
    moteur n'a pas de colonne de prix du leader ; elle n'etait pas fausse."""
    i = np.searchsorted(clotures, t_connu, "left")                          # premiere cloture >= instant connu
    ok = (i < clotures.size)
    i = np.minimum(i, clotures.size - 1)
    ok &= clotures[i] - t_connu <= PAS_MS                                   # pas de trou : la bougie suivante existe
    p0 = prix[i]
    k = np.searchsorted(clotures, t_leader, "right") - 1                    # derniere cloture <= dernier fill du leader
    ok_l = (k >= 0)
    k = np.maximum(k, 0)
    ok_l &= t_leader - clotures[k] <= PAS_MS
    sortie = {"avant_entree": np.where(ok & ok_l, signe * (p0 / prix[k] - 1.0) * 1e4, np.nan)}
    for h in horizons_min:
        cible = clotures[i] + h * 60_000
        j = np.searchsorted(clotures, cible, "left")
        bon = ok & (j < clotures.size)
        j = np.minimum(j, clotures.size - 1)
        bon &= clotures[j] == cible                                         # la bougie exacte, sinon inconnu
        sortie[f"apres_{h}"] = np.where(bon, signe * (prix[j] / p0 - 1.0) * 1e4, np.nan)
    return sortie


def par_jour(valeurs: np.ndarray, jours: np.ndarray) -> dict:
    ok = np.isfinite(valeurs)
    if ok.sum() < 30:
        return {"decisions": int(ok.sum())}
    u = np.unique(jours[ok])
    m = np.array([valeurs[ok & (jours == d)].mean() for d in u])
    t = float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"decisions": int(ok.sum()), "jours": int(u.size), "moyenne_bps": round(float(m.mean()), 2),
            "mediane_des_decisions_bps": round(float(np.median(valeurs[ok])), 2), "t_par_jour": None if t is None else round(t, 2)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    if not tables:
        raise SystemExit("aucune table de decisions en cache : rien n'est mesure")
    table = pd.read_parquet(tables[-1], columns=["coin", "signe", "action", "t_available", "t_last", "entree", "jour",
                                                 "observe_en_direct", "agressif", "consensus", "cout_bps", "notional"]
                            + [f"net_suivre_{h}h" for h in HORIZONS_NETS_H])
    bougies = bougies_5m(root)
    marques = {k: np.full(len(table), np.nan) for k in ["avant_entree"] + [f"apres_{h}" for h in HORIZONS_MIN]}
    for coin, idx in table.groupby("coin").indices.items():
        if coin not in bougies:
            continue
        g = table.iloc[idx]
        m = marquer(*bougies[coin], g["t_available"].to_numpy(np.int64), g["signe"].to_numpy(float), g["t_last"].to_numpy(np.int64))
        for k, v in m.items():
            marques[k][idx] = v
    jours = table["jour"].to_numpy()
    couvert = np.isfinite(marques["apres_5"])
    groupes = {"toutes": np.ones(len(table), dtype=bool),
               "ouvertures_et_renforts": table["action"].isin(["OPEN", "ADD"]).to_numpy(),
               "ouvertures_seules": (table["action"] == "OPEN").to_numpy(),
               "ouvertures_agressives": ((table["action"] == "OPEN") & (table["agressif"] == "oui")).to_numpy(),
               "observees_en_direct": table["observe_en_direct"].to_numpy(bool),
               "leader_seul": (table["consensus"] == "seul").to_numpy(),
               "gros_ordres": (table["notional"] >= table["notional"][couvert].quantile(0.9)).to_numpy()}
    sortie = {"table": tables[-1].name, "decisions_dans_la_table": int(len(table)), "decisions_couvertes": int(couvert.sum()),
              "jours_couverts": int(np.unique(jours[couvert]).size), "coins_avec_bougies": len(bougies),
              "cout_aller_retour_median_bps": round(float(table["cout_bps"][couvert].median()), 2),
              "groupes": {}, "paper_read_only": True, "real_execution": False, "calcule_a": time.time(),
              "limite": "bougies de 5 min : environ un mois ; entree a la cloture de la bougie suivante (0 a 5 min de retard)"}
    for nom, masque in groupes.items():
        sortie["groupes"][nom] = {k: par_jour(np.where(masque, v, np.nan), jours) for k, v in marques.items()}
    # LECTURE LEGERE de l'hypothese « ouvertures agressives observees en direct » (l'etude lourde charge tous les fills :
    # 44,6 M de lignes le 29/11, elle ne tient plus en memoire). Nets DEJA nets de couts, calcules par le moteur.
    cible_h = groupes["ouvertures_agressives"] & groupes["observees_en_direct"]
    sortie["ouvertures_agressives_en_direct"] = {
        "decisions": int(cible_h.sum()), "jours_observes": int(np.unique(jours[cible_h]).size),
        "nets_par_horizon": {f"{h}h": par_jour(np.where(cible_h, table[f"net_suivre_{h}h"].to_numpy(float), np.nan), jours)
                             for h in HORIZONS_NETS_H},
        "note": "meme question que l'etude lourde « ouvertures », lue sur la table du moteur ; ne remplace pas son registre"}
    if ecrire:
        cible = root / SORTIE
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k not in ("groupes", "ouvertures_agressives_en_direct")}, ensure_ascii=False))
    print("ouvertures agressives en direct :", json.dumps(s["ouvertures_agressives_en_direct"], ensure_ascii=False))
    for nom, g in s["groupes"].items():
        ligne = " | ".join(f"{k.replace('apres_', '+').replace('avant_entree', 'avant')} {v.get('moyenne_bps')} (t {v.get('t_par_jour')})" for k, v in g.items())
        print(f"  {nom:24s} n={g['apres_5'].get('decisions')} : {ligne}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
