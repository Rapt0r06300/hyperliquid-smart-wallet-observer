r"""Le flux d'ordres du marche au moment ou un leader agit (29/11/2026). PAPER, lecture seule ; CopyVault.

Idee 58 (volume inhabituel sur le coin) et « Labo » 17 (flux des minutes precedentes). Donnee : magasin ``flux`` (nos
transactions de marche par coin et par minute, du 08/11 au 29/11) joint aux entrees des leaders. Tout est pris AVANT
l'instant ou la decision est connue. Declare au registre avant mesure ; unite statistique = le jour ; EXPLORATOIRE.
  58   volume du coin sur l'heure precedente rapporte a sa moyenne horaire des 7 jours precedents : >= 3 fois (volume
       inhabituel) contre <= 1 fois (calme)
  17   desequilibre du flux agressif sur les 15 minutes precedentes : le marche achete nettement (>= +30 %) ou vend
       nettement (<= -30 %) ; le leader va dans le meme sens ou a contre-sens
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

SORTIE = P1.SORTIE.with_name("PISTES_COPIE_FLUX.json")


def sommes_avant(minutes: np.ndarray, valeurs: np.ndarray, t_min: np.ndarray, fenetre: int) -> np.ndarray:
    """Un coin, ``minutes`` triees. Somme des ``valeurs`` sur les ``fenetre`` minutes COMPLETES qui precedent ``t_min``
    (la minute ``t_min`` elle-meme, en cours, est exclue). Zero s'il n'y a eu aucune transaction."""
    cumul = np.concatenate([[0.0], np.cumsum(valeurs)])
    haut = np.searchsorted(minutes, t_min, "left")                  # minutes < t_min
    bas = np.searchsorted(minutes, t_min - fenetre, "left")
    return cumul[haut] - cumul[bas]


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    f = M.charger_flux(root, pas_minutes=1)
    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["coin", "signe", "action", "t_available", "jour", "net_suivre_4h", "net_suivre_24h",
                                             "net_contrer_4h"])
    t = t[t["action"].isin(["OPEN", "ADD"])].reset_index(drop=True)
    n = len(t)
    coin, signe, jours = t["coin"].to_numpy(str), t["signe"].to_numpy(float), t["jour"].to_numpy(np.int64)
    tm = t["t_available"].to_numpy(np.int64) // 60_000
    debut = int(f["pas"].min())
    vol_1h, vol_7j, net_15, brut_15 = (np.full(n, np.nan) for _ in range(4))
    for c, g in f.groupby("coin", sort=False):
        m = coin == c
        if not m.any():
            continue
        minutes = g["pas"].to_numpy(np.int64)
        a, v = g["achat_usd"].to_numpy(float), g["vente_usd"].to_numpy(float)
        vol_1h[m] = sommes_avant(minutes, a + v, tm[m], 60)
        vol_7j[m] = sommes_avant(minutes, a + v, tm[m] - 60, 7 * 1440) / (7 * 24)       # moyenne horaire des 7 jours d'avant
        net_15[m], brut_15[m] = sommes_avant(minutes, a - v, tm[m], 15), sommes_avant(minutes, a + v, tm[m], 15)
    assez = tm - debut >= 8 * 1440                                                      # 7 jours d'historique + l'heure
    with np.errstate(invalid="ignore", divide="ignore"):
        surprise = np.where(assez & (vol_7j > 0), vol_1h / vol_7j, np.nan)
        deseq = np.where(brut_15 > 0, net_15 / brut_15, np.nan)
    S = lambda col, m: D.par_jour(np.where(m, t[col].to_numpy(float), np.nan), jours)                           # noqa: E731
    trois = lambda m: {"suivre 4h": S("net_suivre_4h", m), "suivre 24h": S("net_suivre_24h", m), "contrer 4h": S("net_contrer_4h", m)}  # noqa: E731
    pistes = {
        "58_volume_inhabituel": {"decisions_avec_volume_connu": int(np.isfinite(surprise).sum()),
                                 "volume de l'heure >= 3 fois l'habituel": trois(surprise >= 3), "<= 1 fois (calme)": trois(surprise <= 1)},
        "17_flux_des_15_minutes_precedentes": {
            "decisions_avec_flux_connu": int(np.isfinite(deseq).sum()),
            "le marche pousse dans le sens du leader (>= 30 %)": trois(np.sign(deseq) * (np.abs(deseq) >= 0.3) == signe),
            "le marche pousse a contre-sens": trois(np.sign(deseq) * (np.abs(deseq) >= 0.3) == -signe),
            "flux equilibre (< 10 %)": trois(np.abs(deseq) < 0.1)}}
    sortie = {"table": tables[-1].name, "entrees": int(n), "pistes": pistes, "paper_read_only": True, "real_execution": False,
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
    for nom, bloc in s["pistes"].items():
        for k, v in bloc.items():
            if isinstance(v, dict):
                for kk, vv in v.items():
                    print(f"  {nom} | {k} | {kk} : {vv}")
            else:
                print(f"  {nom} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
