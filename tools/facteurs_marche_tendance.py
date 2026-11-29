r"""Facteurs de marche -- suivi de tendance DIRECTIONNEL (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Six cellules declarees avant mesure : rendement passe sur 30, 60 ou 90 jours, en long/court ou en long seulement, sur
les 10 coins eligibles les plus liquides (10 USDC chacun), rotation hebdomadaire, couts mesures, funding porte.
Reference : detenir ces 10 coins a parts egales. Placebo : decalage circulaire du signal de chaque coin dans le temps.
Le panel est coupe a la date du verrou du premier gel : le hors-echantillon n'est jamais lu.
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

CELLULES = [(L, seul) for L in (30, 60, 90) for seul in (False, True)]


def _stats(net: np.ndarray, jours: np.ndarray, coupes: dict) -> dict:
    sel = (jours >= coupes["debut"]) & (jours <= coupes["fin_valid"]) & np.isfinite(net)
    tr = sel & (jours <= coupes["fin_train"])
    va = sel & (jours > coupes["fin_train"])
    x = net[sel]
    if x.size < 30:
        return {"jours": int(x.size)}
    return {"jours": int(x.size), "net_bps": float(x.mean() * 1e4), "sharpe_annualise": float(x.mean() / x.std(ddof=1) * 365 ** 0.5),
            "sharpe_jour": float(x.mean() / x.std(ddof=1)), "train_bps": float(net[tr].mean() * 1e4),
            "valid_bps": float(net[va].mean() * 1e4), "pire_jour_bps": float(x.min() * 1e4)}


def mesurer(root: Path, *, tirages: int, ecrire: bool) -> dict:
    protocole = F.Protocole()
    gel = json.loads((root / T.RAPPORTS / "PROTOCOLE_GELE.json").read_text(encoding="utf-8"))
    coupes = gel["coupes"]
    panel = T.charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    eligible = F.univers(panel, protocole)
    r = F.rendements(panel)
    mesures = json.loads((root / T.RAPPORTS / "DEMI_ECARTS_MESURES.json").read_text(encoding="utf-8"))
    couts = T.cout_par_coin({"demi_ecarts_bps": mesures["demi_ecart_bps"]}, panel.coins, protocole)
    # reference : detenir les 10 plus liquides (signal = +1 partout, donc toujours long)
    reference = F.simuler_poids(panel, r, F.cibles_tendance(panel, eligible, lookback=30, long_seulement=True,
                                                            signal=np.ones_like(panel.close)),
                                protocole=protocole, cout_par_coin=couts)["net"]
    resultats = []
    for lookback, seul in CELLULES:
        net = F.simuler_poids(panel, r, F.cibles_tendance(panel, eligible, lookback=lookback, long_seulement=seul),
                              protocole=protocole, cout_par_coin=couts)["net"]
        s = _stats(net, panel.jours, coupes)
        ok = np.isfinite(net) & np.isfinite(reference) & (panel.jours >= coupes["debut"])
        s["exces_sur_detenir_bps"] = float((net[ok] - reference[ok]).mean() * 1e4) if ok.any() else None
        resultats.append({"lookback": lookback, "long_seulement": seul, **s})
    close = pd.DataFrame(panel.close)
    passes = {L: (close / close.shift(L) - 1.0).to_numpy() for L in (30, 60, 90)}
    rng = np.random.default_rng(protocole.graine + 3)
    t0, maxima = time.time(), np.full(int(tirages), float("-inf"))
    n = panel.close.shape[0]
    for i in range(int(tirages)):
        decalages = rng.integers(90, max(91, n - 90), size=panel.close.shape[1])
        for lookback, seul in CELLULES:
            faux = np.column_stack([np.roll(passes[lookback][:, j], int(decalages[j])) for j in range(panel.close.shape[1])])
            net = F.simuler_poids(panel, r, F.cibles_tendance(panel, eligible, lookback=lookback, long_seulement=seul,
                                                              signal=faux), protocole=protocole, cout_par_coin=couts)["net"]
            maxima[i] = max(maxima[i], _stats(net, panel.jours, coupes).get("sharpe_jour", float("-inf")))
    for x in resultats:
        x["p_placebo"] = float((1 + int((maxima >= x.get("sharpe_jour", float("-inf"))).sum())) / (1 + maxima.size))
    sortie = {"cellules": resultats, "reference_detenir": _stats(reference, panel.jours, coupes),
              "placebo": {"tirages": int(maxima.size), "max_median_annualise": float(np.median(maxima) * 365 ** 0.5),
                          "max_q95_annualise": float(np.quantile(maxima, 0.95) * 365 ** 0.5), "secondes": round(time.time() - t0)},
              "dernier_jour_lu": T._jour(int(panel.jours.max())), "paper_read_only": True, "real_execution": False}
    if ecrire:
        T._ecrire(root / T.RAPPORTS / "TENDANCE.json", sortie)
        with (root / T.RAPPORTS / "REGISTRE.ndjson").open("a", encoding="utf-8") as h:
            h.write(json.dumps({"evenement": "TENDANCE", "ts": time.time(),
                                "meilleur_p": min(x["p_placebo"] for x in resultats)}) + chr(10))
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--tirages", type=int, default=200)
    ap.add_argument("--sans-ecriture", action="store_true")
    args = ap.parse_args(argv)
    s = mesurer(Path(args.root), tirages=args.tirages, ecrire=not args.sans_ecriture)
    print("reference (detenir) :", json.dumps(s["reference_detenir"]))
    print("placebo :", json.dumps(s["placebo"]))
    for x in s["cellules"]:
        print(f"  L={x['lookback']:2d} {'long seul ' if x['long_seulement'] else 'long/court'} net {x.get('net_bps', float('nan')):+6.1f} bps/j "
              f"Sharpe {x.get('sharpe_annualise', float('nan')):+.2f} TRAIN {x.get('train_bps', float('nan')):+6.1f} VALID "
              f"{x.get('valid_bps', float('nan')):+6.1f} exces {x.get('exces_sur_detenir_bps') or float('nan'):+6.1f} p {x['p_placebo']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
