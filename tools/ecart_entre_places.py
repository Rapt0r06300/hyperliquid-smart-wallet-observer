r"""Quand Hyperliquid s'ecarte de Binance, le prix revient-il ? (29/11/2026). PAPER, lecture seule.

Donnee : barres « carnet » du magasin (famille ``bbo`` : meilleurs prix d'Hyperliquid ET de Binance pour une
quarantaine de coins, que le labo ignorait avant l'audit du 29/11). Usage vise : un FILTRE et un minutage d'execution
pour CopyVault (acheter sur Hyperliquid quand il est en retard sur Binance), pas une strategie entre places -- cette
famille reste desactivee par le contrat du projet.

A la fin de chaque minute, pour chaque coin cote sur les deux places avec une cotation fraiche (moins de 20 secondes) :
  ecart          = prix milieu Hyperliquid / prix milieu Binance - 1, en points de base ;
  ecart anormal  = ecart moins sa mediane des 60 minutes precedentes (la prime habituelle du contrat est retiree) ;
  suite          = mouvement du prix milieu d'Hyperliquid sur 1, 5 et 15 minutes, compte dans le sens qui REFERME l'ecart.
Unite statistique = le jour. EXPLORATOIRE.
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
import magasin_barres as M  # noqa: E402

SORTIE = T.RAPPORTS / "ECART_ENTRE_PLACES.json"
FRAICHEUR_MS, FENETRE_MEDIANE, HORIZONS = 20_000, 60, (1, 5, 15)
SEUILS_BPS = (3.0, 5.0, 10.0)


def ecart_et_suite(minutes: np.ndarray, hl: np.ndarray, binance: np.ndarray) -> dict[str, np.ndarray]:
    """Series alignees sur une grille de minutes contigue (NaN = pas de cotation fraiche).
    Renvoie l'ecart anormal (bps) et, pour chaque horizon, le mouvement d'Hyperliquid qui suit, en bps, compte
    positivement quand il REFERME l'ecart (Hyperliquid trop bas qui monte, ou trop haut qui baisse)."""
    import pandas as pd

    ecart = (hl / binance - 1.0) * 1e4
    mediane = pd.Series(ecart).shift(1).rolling(FENETRE_MEDIANE, min_periods=30).median().to_numpy()
    anormal = ecart - mediane
    sortie = {"ecart_anormal": anormal}
    for h in HORIZONS:
        futur = np.full(hl.size, np.nan)
        futur[:-h] = (hl[h:] / hl[:-h] - 1.0) * 1e4
        contigu = np.zeros(hl.size, dtype=bool)
        contigu[:-h] = (minutes[h:] - minutes[:-h]) == h
        sortie[f"suite_{h}"] = np.where(contigu, -np.sign(anormal) * futur, np.nan)
    return sortie


def _par_jour(valeurs: np.ndarray, jours: np.ndarray) -> dict:
    ok = np.isfinite(valeurs)
    if ok.sum() < 100:
        return {"minutes": int(ok.sum())}
    u = np.unique(jours[ok])
    m = np.array([valeurs[ok & (jours == j)].mean() for j in u])
    t = float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"minutes": int(ok.sum()), "jours": int(u.size), "moyenne_bps": round(float(m.mean()), 2), "t_par_jour": None if t is None else round(t, 2)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    d = M.charger_carnet(root, places=("HL", "BIN"))
    if d.empty:
        raise SystemExit("magasin de carnets vide : lancer tools/magasin_barres.py --carnet bbo d'abord")
    d["milieu"] = 0.5 * (d["bid_fin"] + d["ask_fin"])
    d = d[(d["minute"] + 1) * M.MINUTE_MS - d["ts_fin"] <= FRAICHEUR_MS]                     # cotation de la fin de minute
    hl, bi = d[d["place"] == "HL"], d[d["place"] == "BIN"]
    communs = sorted(set(hl["coin"]) & set(bi["coin"]))
    blocs = {k: [] for k in ("anormal", "jour", "ecart_hl", *[f"suite_{h}" for h in HORIZONS])}
    for coin in communs:
        a = hl[hl["coin"] == coin].set_index("minute")
        b = bi[bi["coin"] == coin].set_index("minute")
        m = np.intersect1d(a.index.to_numpy(), b.index.to_numpy())
        if m.size < 500:
            continue
        r = ecart_et_suite(m, a.loc[m, "milieu"].to_numpy(float), b.loc[m, "milieu"].to_numpy(float))
        blocs["anormal"].append(r["ecart_anormal"]); blocs["jour"].append(m // 1440); blocs["ecart_hl"].append(a.loc[m, "ecart_bps"].to_numpy(float))
        for h in HORIZONS:
            blocs[f"suite_{h}"].append(r[f"suite_{h}"])
    if not blocs["anormal"]:
        raise SystemExit("pas assez de minutes communes aux deux places")
    x = {k: np.concatenate(v) for k, v in blocs.items()}
    absolu = np.abs(x["anormal"])
    sortie = {"coins_communs": len(communs), "minutes": int(np.isfinite(x["anormal"]).sum()),
              "jours": int(np.unique(x["jour"]).size), "ecart_achat_vente_hl_median_bps": round(float(np.nanmedian(x["ecart_hl"])), 2),
              "ecart_anormal_absolu_median_bps": round(float(np.nanmedian(absolu)), 2), "seuils": {},
              "frais_a_battre_bps": "aller-retour agressif : 9 bps de frais plus l'ecart achat-vente ; passif : 3 bps",
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for s in SEUILS_BPS:
        m = absolu >= s
        sortie["seuils"][f">= {s:g} bps"] = {"part_des_minutes": round(float(np.nanmean(m[np.isfinite(absolu)])), 4),
                                             **{f"{h} min": _par_jour(np.where(m, x[f"suite_{h}"], np.nan), x["jour"]) for h in HORIZONS}}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "seuils"}, ensure_ascii=False))
    for seuil, x in s["seuils"].items():
        print(f"  ecart anormal {seuil} ({x['part_des_minutes'] * 100:.2f} % des minutes) : " +
              " | ".join(f"{h} : {x[h].get('moyenne_bps')} bps (t {x[h].get('t_par_jour')}, {x[h].get('minutes')} min)" for h in ("1 min", "5 min", "15 min")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
