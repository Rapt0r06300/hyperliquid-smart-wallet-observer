r"""Deux pistes sur le carnet d'Hyperliquid a la minute (29/11/2026). PAPER, lecture seule.

Donnee : magasin ``carnet_bbo`` (317 coins, 27 jours, nos enregistrements) : pour chaque minute, derniers prix acheteur
et vendeur, ecart moyen, desequilibre moyen des tailles au meilleur prix. Declare au registre avant mesure ; unite
statistique = le jour ; EXPLORATOIRE.
  79  desequilibre du carnet : quand les acheteurs dominent nettement au meilleur prix (desequilibre >= +0,6) ou les
      vendeurs (<= -0,6), le prix suit-il a la minute suivante et a 5 minutes ? Mesure de milieu a milieu (reference)
      puis aux VRAIS prix (achat au vendeur, revente a l'acheteur, 9 bps de frais).
  41  copier quand l'ecart achat-vente est bas : entrees des leaders selon l'ecart de la derniere minute complete avant
      que la decision soit connue, compare a la mediane du coin ; net REEL = brut - 9 bps - cet ecart.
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

SORTIE = P1.SORTIE.with_name("PISTES_CARNET.json")
FRAIS_BPS, SEUIL_DESEQUILIBRE = 9.0, 0.6


def suite_du_desequilibre(minute: np.ndarray, bid: np.ndarray, ask: np.ndarray, desequilibre: np.ndarray, pas: int,
                          seuil: float = SEUIL_DESEQUILIBRE) -> dict[str, np.ndarray]:
    """Un coin, minutes triees. Pour chaque minute ou |desequilibre| >= seuil et ou la minute ``+pas`` existe : gain en
    bps dans le sens du desequilibre, de milieu a milieu puis aux vrais prix (frais retires). NaN ailleurs."""
    n = minute.size
    j = np.arange(n) + pas
    ok = j < n
    j = np.minimum(j, n - 1)
    ok &= (minute[j] - minute == pas) & (np.abs(desequilibre) >= seuil)
    sens = np.sign(desequilibre)
    with np.errstate(invalid="ignore", divide="ignore"):
        milieu = sens * ((bid[j] + ask[j]) / (bid + ask) - 1.0) * 1e4
        reel = np.where(sens > 0, bid[j] / ask - 1.0, bid / ask[j] - 1.0) * 1e4 - FRAIS_BPS
    return {"milieu": np.where(ok, milieu, np.nan), "net": np.where(ok, reel, np.nan)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    d = M.charger_carnet(root, places=("HL",)).sort_values(["coin", "minute"], kind="stable").reset_index(drop=True)
    coin, minute = d["coin"].to_numpy(str), d["minute"].to_numpy(np.int64)
    bid, ask, des, ecart = (d[k].to_numpy(float) for k in ("bid_fin", "ask_fin", "desequilibre", "ecart_bps"))
    jours = minute // 1440
    bornes = np.flatnonzero(np.concatenate([[True], coin[1:] != coin[:-1], [True]]))
    sortie: dict = {"coins": int(np.unique(coin).size), "minutes": int(len(d)), "jours": int(np.unique(jours).size),
                    "ecart_achat_vente_median_bps": round(float(np.nanmedian(ecart)), 2), "pistes": {},
                    "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    # --- 79 : desequilibre du carnet
    bloc = {"part_des_minutes_au_dela_du_seuil": round(float(np.nanmean(np.abs(des) >= SEUIL_DESEQUILIBRE)), 4)}
    for pas in (1, 5):
        milieu, net = np.full(len(d), np.nan), np.full(len(d), np.nan)
        for a, b in zip(bornes[:-1], bornes[1:]):
            r = suite_du_desequilibre(minute[a:b], bid[a:b], ask[a:b], des[a:b], pas)
            milieu[a:b], net[a:b] = r["milieu"], r["net"]
        bloc[f"a {pas} min"] = {"milieu a milieu (reference, avant tout cout)": D.par_jour(milieu, jours), "net aux vrais prix": D.par_jour(net, jours)}
    sortie["pistes"]["79_desequilibre_du_carnet"] = bloc
    # --- 41 : ecart bas au moment de la decision
    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["coin", "action", "t_available", "jour", "brut_4h", "brut_24h"])
    t = t[t["action"].isin(["OPEN", "ADD"])].reset_index(drop=True)
    cle = pd.Series(ecart, index=pd.MultiIndex.from_arrays([coin, minute]))
    m_dec = t["t_available"].to_numpy(np.int64) // 60_000 - 1                       # derniere minute COMPLETE avant la decision
    e_dec = cle.reindex(pd.MultiIndex.from_arrays([t["coin"].to_numpy(str), m_dec])).to_numpy(float)
    mediane = pd.Series(ecart).groupby(coin).median()
    med = t["coin"].map(mediane).to_numpy(float)
    jt = t["jour"].to_numpy(np.int64)
    connu = np.isfinite(e_dec) & np.isfinite(med)
    b41 = {"decisions_avec_ecart_connu": int(connu.sum()), "ecart_median_a_la_decision_bps": round(float(np.nanmedian(e_dec)), 2)}
    for nom, g in (("ecart SOUS la mediane du coin", connu & (e_dec < med)), ("ecart AU-DESSUS de la mediane du coin", connu & (e_dec >= med)),
                   ("ecart au double de la mediane ou plus", connu & (e_dec >= 2 * med))):
        b41[nom] = {"decisions": int(g.sum()), "ecart_moyen_bps": round(float(np.nanmean(e_dec[g])), 2) if g.any() else None,
                    **{f"net reel a {h}": D.par_jour(np.where(g, t[f"brut_{h}"].to_numpy(float) - FRAIS_BPS - e_dec, np.nan), jt) for h in ("4h", "24h")}}
    sortie["pistes"]["41_ecart_bas_a_la_decision"] = b41
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "pistes"}, ensure_ascii=False))
    for nom, bloc in s["pistes"].items():
        for k, v in bloc.items():
            if isinstance(v, dict) and any(isinstance(x, dict) for x in v.values()):
                for kk, vv in v.items():
                    print(f"  {nom} | {k} | {kk} : {vv}")
            else:
                print(f"  {nom} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
