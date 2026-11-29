r"""Facteurs de marche -- tests de RESISTANCE d'une cellule (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Rejoue une cellule gelee sous des hypotheses plus dures : couts doubles, execution deux jours apres le signal,
sous-periodes, puis Monte-Carlo par blocs de la perte maximale et du resultat sur un an. Le panel est coupe a la date
du verrou : le hors-echantillon n'est jamais lu. Ces chiffres decrivent la solidite d'une piste, ils ne la prouvent pas.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402

from hl_observer.backtesting import facteurs_marche as F  # noqa: E402
from hl_observer.backtesting import facteurs_marche_modeles as M  # noqa: E402


def _resume(net: np.ndarray, sel: np.ndarray) -> dict:
    x = net[sel & np.isfinite(net)]
    if x.size < 30:
        return {"jours": int(x.size)}
    cumul = np.cumsum(x)
    return {"jours": int(x.size), "net_bps": round(float(x.mean() * 1e4), 2),
            "sharpe_annualise": round(float(x.mean() / x.std(ddof=1) * 365 ** 0.5), 2),
            "perte_max_pct": round(float((np.maximum.accumulate(cumul) - cumul).max() * 100), 1)}


def mesurer(root: Path, vague: int, signal: str, sens: int, rebalancement: int, *, ecrire: bool) -> dict:
    protocole = F.Protocole()
    gel = json.loads((root / T.RAPPORTS / f"PROTOCOLE_GELE{T._suffixe(vague)}.json").read_text(encoding="utf-8"))
    cellule = next(c for c in gel["cellules"] if c["signal"] == signal and c["sens"] == sens
                   and c["rebalancement"] == rebalancement and not c.get("equilibre_beta") and not c.get("tampon"))
    coupes = gel["coupes"]
    panel = T.charger_panel(root, protocole, jusqu_a=coupes["fin_valid"])          # LE VERROU
    assert int(panel.jours.max()) <= coupes["fin_valid"]
    eligible = F.univers(panel, protocole)
    scores = F.signaux(panel, eligible)
    if signal in M.MODELES:
        scores = {**scores, **M.scores_modeles(panel, eligible, scores)}
    r = F.rendements(panel)
    couts = T.cout_par_coin(gel, panel.coins, protocole)
    sel = (panel.jours >= coupes["debut"]) & (panel.jours <= coupes["fin_valid"])

    def jouer(proto=protocole, cout=couts):
        return F.simuler(panel, r, eligible, scores[signal], sens=sens, rebalancement=rebalancement, protocole=proto,
                         cout_par_coin=cout, large=bool(cellule.get("large")))["net"]

    base = jouer()
    sortie = {"cellule": {k: cellule.get(k) for k in ("id", "signal", "sens", "rebalancement", "large")},
              "vague": vague, "dernier_jour_lu": T._jour(int(panel.jours.max())),
              "reference": _resume(base, sel),
              "couts_doubles": _resume(jouer(cout=None if couts is None else couts * 2.0), sel),
              "couts_triples": _resume(jouer(cout=None if couts is None else couts * 3.0), sel),
              "execution_a_deux_jours": _resume(jouer(proto=dataclasses.replace(protocole, decalage_execution_jours=2)), sel)}
    bornes = np.linspace(coupes["debut"], coupes["fin_valid"] + 1, 5)
    sortie["sous_periodes"] = [{"du": T._jour(int(a)), "au": T._jour(int(b) - 1),
                                **_resume(base, (panel.jours >= a) & (panel.jours < b))} for a, b in zip(bornes[:-1], bornes[1:])]
    x = base[sel & np.isfinite(base)]
    rng = np.random.default_rng(protocole.graine + 4)
    bloc, annee, tirages = 10, 365, 2000
    gains, pertes = np.empty(tirages), np.empty(tirages)
    for i in range(tirages):
        debuts = rng.integers(0, x.size - bloc, size=annee // bloc + 1)
        chemin = np.concatenate([x[d:d + bloc] for d in debuts])[:annee]
        cumul = np.cumsum(chemin)
        gains[i], pertes[i] = cumul[-1], (np.maximum.accumulate(cumul) - cumul).max()
    sortie["monte_carlo_un_an"] = {
        "tirages": tirages, "bloc_jours": bloc,
        "gain_median_pct": round(float(np.median(gains) * 100), 1), "gain_5e_centile_pct": round(float(np.quantile(gains, 0.05) * 100), 1),
        "probabilite_annee_perdante": round(float((gains < 0).mean()), 3),
        "perte_max_mediane_pct": round(float(np.median(pertes) * 100), 1), "perte_max_95e_centile_pct": round(float(np.quantile(pertes, 0.95) * 100), 1),
        "probabilite_perte_max_superieure_20_pct": round(float((pertes > 0.20).mean()), 3)}
    sortie.update({"paper_read_only": True, "real_execution": False})
    if ecrire:
        T._ecrire(root / T.RAPPORTS / f"STRESS_{signal}_{'haut' if sens > 0 else 'bas'}_{rebalancement}j_V{vague}.json", sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--vague", type=int, default=8)
    ap.add_argument("--signal", default="volume_surprise")
    ap.add_argument("--sens", type=int, default=1)
    ap.add_argument("--rebalancement", type=int, default=1)
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(mesurer(Path(a.root), a.vague, a.signal, a.sens, a.rebalancement, ecrire=not a.sans_ecriture),
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
