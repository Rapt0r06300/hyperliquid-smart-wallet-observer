r"""Indicateur de stress calcule sur nos carnets (idee 77, 30/11/2026). PAPER, lecture seule.

Stress d'une heure = mediane, sur les coins d'Hyperliquid cotes cette heure-la, de leur ecart achat-vente moyen divise
par l'ecart HABITUEL du coin (sa mediane sur toute la periode). 1 = normal ; 2 = les ecarts ont double partout.

Question declaree : les heures de fort stress (dixieme le plus haut) annoncent-elles une heure SUIVANTE plus agitee
(mouvement absolu moyen des coins, en bps) ? Temoin : le simple bruit de l'heure en cours, qui annonce deja la suite
(le calme et l'agitation durent). L'indicateur n'est utile, comme alerte de risque, que s'il ajoute quelque chose.
Unite statistique : le jour.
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

import magasin_barres as M  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "INDICATEUR_DE_STRESS.json"


def stress_et_agitation(c) -> "tuple":
    """``c`` : barres du carnet (place, coin, minute, bid_fin, ask_fin, ecart_bps). Renvoie, par heure : stress, et
    agitation = moyenne sur les coins du mouvement absolu du milieu de fourchette sur l'heure (bps)."""
    import pandas as pd

    c = c[np.isfinite(c["ecart_bps"]) & (c["bid_fin"] > 0) & (c["ask_fin"] >= c["bid_fin"])].copy()
    c["heure"] = c["minute"] // 60
    c["milieu"] = (c["bid_fin"] + c["ask_fin"]) / 2
    habituel = c.groupby("coin")["ecart_bps"].median()
    c["relatif"] = c["ecart_bps"] / c["coin"].map(habituel)
    par_coin = c.sort_values("minute").groupby(["heure", "coin"]).agg(relatif=("relatif", "mean"), debut=("milieu", "first"),
                                                                       fin=("milieu", "last"), n=("milieu", "size"))
    par_coin = par_coin[par_coin["n"] >= 30]
    par_coin["mouvement_bps"] = (np.log(par_coin["fin"] / par_coin["debut"])).abs() * 1e4
    h = par_coin.groupby(level="heure").agg(stress=("relatif", "median"), agitation=("mouvement_bps", "mean"), coins=("n", "size"))
    h = h[h["coins"] >= 20]
    return pd.DataFrame(h).reset_index()


def comparer(h, quantile: float = 0.9) -> dict:
    """Agitation de l'heure SUIVANTE quand le stress (ou, en temoin, l'agitation de l'heure) est dans le dixieme haut,
    contre les autres heures ; difference moyenne par jour et son t."""
    h = h.sort_values("heure").reset_index(drop=True)
    suivante = h["agitation"].shift(-1).where(h["heure"].shift(-1) == h["heure"] + 1)
    jour = h["heure"] // 24

    def un(signal):
        haut = signal >= np.nanquantile(signal, quantile)
        d = {}
        for j in np.unique(jour):
            m = (jour == j) & np.isfinite(suivante)
            a, b = suivante[m & haut], suivante[m & ~haut]
            if len(a) and len(b):
                d[int(j)] = float(a.mean() - b.mean())
        x = np.array(list(d.values()))
        if x.size < 5:
            return {"jours": int(x.size)}
        return {"jours": int(x.size), "ecart_moyen_bps": round(float(x.mean()), 2),
                "t": round(float(x.mean() / (x.std(ddof=1) / np.sqrt(x.size))), 2) if x.std(ddof=1) > 0 else None,
                "agitation_suivante_si_haut_bps": round(float(suivante[haut].mean()), 2),
                "agitation_suivante_sinon_bps": round(float(suivante[~haut].mean()), 2)}

    stress_seul = un(h["stress"].to_numpy(float))
    temoin = un(h["agitation"].to_numpy(float))
    # le stress ajoute-t-il quelque chose AU-DELA du bruit de l'heure ? stress haut parmi les heures d'agitation ordinaire
    ordinaire = h["agitation"] < np.nanquantile(h["agitation"], quantile)
    s = h["stress"].where(ordinaire)
    au_dela = un(s.to_numpy(float))
    return {"stress": stress_seul, "temoin_bruit_de_l_heure": temoin, "stress_quand_l_heure_est_calme": au_dela,
            "heures": int(len(h))}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import budget_memoire as BM

    with BM.budget(3.0) as surveillance:                      # « Labo » 33 : budget declare
        sortie = _mesurer(root, surveillance)
    sortie["memoire"] = surveillance.bilan()
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def heures_d_un_fichier(f) -> "object":
    """Un fichier du magasin ``carnet_bbo`` -> agregats par (coin, heure) pour Hyperliquid seulement : ecart moyen,
    premier et dernier milieu de fourchette, nombre de minutes. Petit : quelques milliers de lignes par fichier."""
    import pandas as pd

    z = np.load(f, allow_pickle=False)
    if "q_minute" not in z.files or not z["q_minute"].size:
        return None
    places = np.char.lower(z["q_places"].astype(str))
    hl = np.flatnonzero(np.char.startswith(places, "h"))
    m = np.isin(z["q_place"], hl)
    if not m.any():
        return None
    d = pd.DataFrame({"coin": z["q_coins"][z["q_coin"][m]], "minute": z["q_minute"][m], "bid": z["q_bid_fin"][m], "ask": z["q_ask_fin"][m],
                      "ecart": z["q_ecart_bps"][m]})
    d = d[np.isfinite(d["ecart"]) & (d["bid"] > 0) & (d["ask"] >= d["bid"])].sort_values("minute")
    d["heure"], d["milieu"] = d["minute"] // 60, (d["bid"] + d["ask"]) / 2
    return d.groupby(["coin", "heure"]).agg(ecart=("ecart", "mean"), debut=("milieu", "first"), fin=("milieu", "last"),
                                            debut_min=("minute", "min"), fin_min=("minute", "max"), n=("milieu", "size")).reset_index()


def stress_depuis_les_heures(a) -> "object":
    """Agregats (coin, heure) de tous les fichiers -> stress et agitation par heure (meme definition que
    ``stress_et_agitation`` ; l'ecart habituel d'un coin est la mediane de ses ecarts horaires)."""
    import pandas as pd

    a = a.sort_values("debut_min").groupby(["coin", "heure"]).agg(ecart=("ecart", "mean"), debut=("debut", "first"), fin=("fin", "last"),
                                                                    n=("n", "sum")).reset_index()
    a = a[a["n"] >= 30]
    a["relatif"] = a["ecart"] / a["coin"].map(a.groupby("coin")["ecart"].median())
    a["mouvement_bps"] = np.log(a["fin"] / a["debut"]).abs() * 1e4
    h = a.groupby("heure").agg(stress=("relatif", "median"), agitation=("mouvement_bps", "mean"), coins=("n", "size"))
    return pd.DataFrame(h[h["coins"] >= 20]).reset_index()


def _mesurer(root: Path, surveillance) -> dict:
    import pandas as pd

    blocs = []
    for f in sorted((root / M.MAGASIN / "carnet_bbo").glob("*.npz")):
        if f.name.endswith(".tmp.npz"):
            continue
        b = heures_d_un_fichier(f)
        if b is not None:
            blocs.append(b)
        surveillance.controle()                                           # a chaque fichier : jamais 8 Go d'un coup
    h = stress_depuis_les_heures(pd.concat(blocs, ignore_index=True)) if blocs else pd.DataFrame(columns=["heure", "stress", "agitation"])
    r = comparer(h)
    sortie = {**r, "du": int(h["heure"].min() // 24) if len(h) else None, "au": int(h["heure"].max() // 24) if len(h) else None,
              "stress_median": round(float(h["stress"].median()), 3) if len(h) else None,
              "stress_dixieme_haut": round(float(h["stress"].quantile(0.9)), 3) if len(h) else None,
              "critere_declare": "alerte de risque utile seulement si 'stress_quand_l_heure_est_calme' a un ecart > 0 avec t >= 3",
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    surveillance.controle()
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(mesurer(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
