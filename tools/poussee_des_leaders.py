r"""Quand un leader pousse le prix, le prix revient-il -- aux VRAIS prix ? (29/11/2026). PAPER, lecture seule ; CopyVault.

Le premier lot (bougies 5 min, prix de cloture) avait vu la seule regularite cote copie : le prix reperd environ 15 bps
dans l'heure qui suit une decision ou le leader a pousse le prix (t -2,94), sous le seuil. On la remesure avec les
cotations a la seconde (magasin ``seconde_micro_bbo``, 24 coins liquides, du 10/11 au 29/11) et des prix executables.

  poussee  = mouvement du milieu du carnet entre le debut et la fin de l'execution du leader, dans son sens (bps) ;
  contrer  = traiter a l'inverse du leader : on VEND au prix acheteur s'il a achete, on rachete au prix vendeur 15,
             30 ou 60 minutes plus tard ; 9 bps de frais ;
  deux entrees : 5 secondes apres le dernier fill du leader (ce qu'un suivi en direct permettrait) et a l'instant ou
             la decision est connue aujourd'hui (6 minutes apres) ;
  temoin   : memes regles sur les decisions SANS poussee (entre -2 et +2 bps).
Declare au registre avant mesure ; unite statistique = le jour ; EXPLORATOIRE.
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
import magasin_barres as M  # noqa: E402
import pistes_copie_table as P1  # noqa: E402
from pistes_liquidations import fade_aux_prix_reels  # noqa: E402

SORTIE = P1.SORTIE.with_name("POUSSEE_DES_LEADERS.json")
TENUES_S = (900, 1800, 3600)


def poussee_bps(signe: np.ndarray, t0_s: np.ndarray, t_fin_s: np.ndarray, secondes: np.ndarray, bid: np.ndarray, ask: np.ndarray) -> np.ndarray:
    """Mouvement du milieu du carnet entre la seconde AVANT le premier fill et la seconde du dernier fill, compte dans
    le sens du leader. NaN si une des deux cotations manque ou est perimee."""
    b0, a0 = M.cotation_a(secondes, bid, ask, t0_s - 1)
    b1, a1 = M.cotation_a(secondes, bid, ask, t_fin_s)
    with np.errstate(invalid="ignore", divide="ignore"):
        return signe * ((b1 + a1) / (b0 + a0) - 1.0) * 1e4


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["coin", "signe", "action", "t0", "t_last", "t_available", "jour", "notional"])
    q = M.charger_secondes(root)
    t = t[t["coin"].isin(list(q))].reset_index(drop=True)
    n = len(t)
    coin, signe, jours = t["coin"].to_numpy(str), t["signe"].to_numpy(float), t["jour"].to_numpy(np.int64)
    t0, tf, tc = (t[k].to_numpy(np.int64) // 1000 for k in ("t0", "t_last", "t_available"))
    pousse = np.full(n, np.nan)
    res = {(e, h): np.full(n, np.nan) for e in ("5 s apres le dernier fill", "quand la decision est connue (6 min)") for h in TENUES_S}
    for c in np.unique(coin):
        m = coin == c
        s, b, a = q[c]
        pousse[m] = poussee_bps(signe[m], t0[m], tf[m], s, b, a)
        for h in TENUES_S:
            res[("5 s apres le dernier fill", h)][m] = fade_aux_prix_reels(-signe[m], tf[m], s, b, a, tenue_s=h, latence_s=5)["net"]
            res[("quand la decision est connue (6 min)", h)][m] = fade_aux_prix_reels(-signe[m], tc[m], s, b, a, tenue_s=h, latence_s=0)["net"]
    connu = np.isfinite(pousse)
    cas = {"le leader a pousse le prix d'au moins 10 bps": pousse >= 10, "d'au moins 20 bps": pousse >= 20,
           "TEMOIN sans poussee (entre -2 et +2 bps)": np.abs(pousse) <= 2, "le prix est alle CONTRE le leader d'au moins 10 bps": pousse <= -10}
    sortie: dict = {"table": tables[-1].name, "coins": sorted(q), "decisions_sur_ces_coins": int(n), "decisions_avec_poussee_connue": int(connu.sum()),
                    "poussee_mediane_bps": round(float(np.nanmedian(pousse)), 2) if connu.any() else None,
                    "part_des_decisions_a_10_bps_ou_plus": round(float(np.nanmean(pousse[connu] >= 10)), 4) if connu.any() else None,
                    "regle": "contrer le leader aux vrais prix (vente a l'acheteur, rachat au vendeur, ou l'inverse), 9 bps de frais",
                    "cas": {}, "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for nom, m in cas.items():
        sortie["cas"][nom] = {"decisions": int((connu & m).sum()),
                              **{f"{e} | tenue {h // 60} min": D.par_jour(np.where(connu & m, v, np.nan), jours) for (e, h), v in res.items()}}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k not in ("cas", "coins")}, ensure_ascii=False))
    for nom, bloc in s["cas"].items():
        print(f"  {nom} : {bloc['decisions']} decisions")
        for k, v in bloc.items():
            if k != "decisions":
                print(f"      {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
