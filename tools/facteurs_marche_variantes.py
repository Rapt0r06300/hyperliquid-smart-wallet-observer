r"""Facteurs de marche -- variantes de la meilleure piste (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Cinq cellules declarees avant mesure, toutes en portefeuille large et couts mesures, panel coupe a la date du verrou :
  regime_haussier / regime_baissier : surprise de volume (1 j) tenue seulement quand BTC a monte / baisse sur 60 jours ;
  volatilite_ciblee                 : meme strategie, exposition reduite quand son bruit des 30 derniers jours depasse
                                      0,5 % par jour (jamais augmentee : levier 1) ;
  combinaison_1j / combinaison_7j   : score = somme des rangs des 14 signaux, ponderes par leur IC moyen des 180
                                      derniers jours CONNUS (marche avant).
Chaque cellule est comparee a la barre du meilleur hasard de la vague 8 (62 cellules) : en dessous, inutile d'aller plus loin.
"""
from __future__ import annotations

import argparse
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
from hl_observer.backtesting.facteurs_marche_modeles import rangs_centres  # noqa: E402


def _stats(net: np.ndarray, jours: np.ndarray, coupes: dict) -> dict:
    sel = (jours >= coupes["debut"]) & (jours <= coupes["fin_valid"]) & np.isfinite(net)
    x = net[sel]
    if x.size < 30 or x.std(ddof=1) == 0:
        return {"jours": int(x.size)}
    tr, va = sel & (jours <= coupes["fin_train"]), sel & (jours > coupes["fin_train"])
    return {"jours": int(x.size), "net_bps": round(float(x.mean() * 1e4), 2), "sharpe_jour": float(x.mean() / x.std(ddof=1)),
            "sharpe_annualise": round(float(x.mean() / x.std(ddof=1) * 365 ** 0.5), 2),
            "train_bps": round(float(net[tr].mean() * 1e4), 2), "valid_bps": round(float(net[va].mean() * 1e4), 2)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    protocole = F.Protocole()
    gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE_V8.json").read_text(encoding="utf-8"))
    coupes = gel["coupes"]
    panel = T.charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    r = F.rendements(panel)
    couts = T.cout_par_coin(gel, panel.coins, protocole)
    base = F.simuler(panel, r, eligible, scores["volume_surprise"], sens=1, rebalancement=1, protocole=protocole,
                     cout_par_coin=couts, large=True)["net"]
    cout_moyen = float(np.mean(couts))
    resultats = {"reference_surprise_de_volume": _stats(base, panel.jours, coupes)}
    # --- regime : tendance de BTC sur 60 jours, connue a la cloture d - 2 pour le rendement du jour d (meme retard)
    btc = pd.Series(panel.close[:, panel.coins.index("BTC")])
    tendance = (btc / btc.shift(60) - 1.0).shift(2).to_numpy()
    for nom, actif in (("regime_haussier", tendance > 0), ("regime_baissier", tendance < 0)):
        net = np.where(actif, base, 0.0)
        bascule = np.zeros_like(net)
        bascule[1:] = (actif[1:] != actif[:-1]).astype(float) * cout_moyen       # entrer ou sortir : une rotation complete
        net = np.where(np.isfinite(base) & np.isfinite(tendance), net - bascule, np.nan)
        resultats[nom] = _stats(net, panel.jours, coupes)
    # --- volatilite ciblee : exposition = min(1, 0,5 % / bruit des 30 derniers jours connus), jamais de levier
    bruit = pd.Series(base).rolling(30, min_periods=20).std().shift(1).to_numpy()
    exposition = np.minimum(1.0, 0.005 / bruit)
    resultats["volatilite_ciblee"] = _stats(np.where(np.isfinite(exposition), base * exposition, np.nan), panel.jours, coupes)
    resultats["volatilite_ciblee"]["exposition_moyenne"] = round(float(np.nanmean(exposition)), 2)
    # --- combinaison : rangs ponderes par l'IC moyen des 180 derniers jours CONNUS (l'IC du jour s se connait a s + 2)
    ic = np.column_stack([F.ic_journalier(panel, eligible, scores[s], horizon=1) for s in F.SIGNAUX])
    poids = pd.DataFrame(ic).shift(2).rolling(180, min_periods=90).mean().to_numpy()
    combine = np.zeros_like(panel.close)
    for k, s in enumerate(F.SIGNAUX):
        combine += np.nan_to_num(poids[:, k])[:, None] * rangs_centres(scores[s], eligible)
    combine = np.where(eligible & np.isfinite(poids).any(axis=1)[:, None], combine, np.nan)
    for reb in (1, 7):
        net = F.simuler(panel, r, eligible, combine, sens=1, rebalancement=reb, protocole=protocole, cout_par_coin=couts,
                        large=True)["net"]
        resultats[f"combinaison_{reb}j"] = _stats(net, panel.jours, coupes)
    v8 = json.loads((root / T.RAPPORTS / "CAMPAGNE_V8.json").read_text(encoding="utf-8"))["placebo"]
    barre = float(v8["max_q95"])
    for nom, s in resultats.items():
        s["depasse_la_barre_du_hasard"] = bool(s.get("sharpe_jour", -1.0) >= barre)
    sortie = {"cellules": resultats, "barre_sharpe_annualise": round(barre * 365 ** 0.5, 2),
              "dernier_jour_lu": T._jour(int(panel.jours.max())), "paper_read_only": True, "real_execution": False}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "VARIANTES.json", sortie)
        with (root / T.RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "VARIANTES", "ts": time.time(),
                                "depassent": [n for n, s in resultats.items() if s["depasse_la_barre_du_hasard"]]}) + chr(10))
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print("barre du meilleur hasard (Sharpe annualise) :", s["barre_sharpe_annualise"])
    for nom, x in s["cellules"].items():
        print(f"  {nom:30s} net {x.get('net_bps')} bps/j | Sharpe {x.get('sharpe_annualise')} | TRAIN {x.get('train_bps')} | "
              f"VALID {x.get('valid_bps')} | jours {x.get('jours')} | depasse : {x['depasse_la_barre_du_hasard']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
