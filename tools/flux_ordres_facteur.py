r"""Le flux d'ordres predit-il les rendements entre coins ? (29/11/2026). PAPER, lecture seule, hors famille CopyVault.

Source de l'idee : Anastasopoulos et al. 2026 (Journal of Financial Markets) -- le flux d'ordres (volume acheteur moins
vendeur) explique et predit la coupe transversale des rendements crypto. Donnee : barres « flux » du magasin (famille
``trades_marche``, jamais lue par une etude avant le 29/11) et bougies 1 h du coffre.

Signal a l'heure h : desequilibre = (achats - ventes) / (achats + ventes) sur la fenetre qui se TERMINE a h (1 h, 4 h,
24 h). Rendement mesure : de la cloture de h a la cloture de h + horizon (meme duree que la fenetre). Univers a chaque
heure : les 50 coins sans espace de noms les plus traites des 24 dernieres heures (au moins 1 M USD).
Mesures : correlation de rang entre coins (IC), heure par heure, moyennee par JOUR puis t sur les jours ; et ecart de
rendement brut entre le cinquieme le plus achete et le cinquieme le plus vendu. EXPLORATOIRE.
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

SORTIE = T.RAPPORTS / "FLUX_ORDRES.json"
HEURE_MS = 3_600_000
FENETRES_H = (1, 4, 24)


def ic_et_ecart(signal: np.ndarray, rendement: np.ndarray, minimum: int = 20) -> tuple[float, float]:
    """Correlation de rang entre coins, et rendement du cinquieme haut moins celui du cinquieme bas (en fraction).
    NaN si moins de ``minimum`` coins lisibles ou si le signal est constant."""
    ok = np.isfinite(signal) & np.isfinite(rendement)
    if ok.sum() < minimum or np.ptp(signal[ok]) == 0:
        return float("nan"), float("nan")
    s, r = signal[ok], rendement[ok]
    rs, rr = np.argsort(np.argsort(s, kind="stable")), np.argsort(np.argsort(r, kind="stable"))
    ic = float(np.corrcoef(rs, rr)[0, 1])
    k = max(1, ok.sum() // 5)
    ordre = np.argsort(s, kind="stable")
    return ic, float(r[ordre[-k:]].mean() - r[ordre[:k]].mean())


def _par_jour(valeurs: np.ndarray, heures: np.ndarray) -> dict:
    ok = np.isfinite(valeurs)
    if ok.sum() < 48:
        return {"heures": int(ok.sum())}
    jours = heures[ok] // 24
    u = np.unique(jours)
    m = np.array([valeurs[ok][jours == j].mean() for j in u])
    t = float(m.mean() / (m.std(ddof=1) / m.size ** 0.5)) if m.size > 2 and m.std(ddof=1) > 0 else None
    return {"heures": int(ok.sum()), "jours": int(u.size), "moyenne": float(m.mean()), "t_par_jour": None if t is None else round(t, 2)}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    flux = M.charger_flux(root, pas_minutes=60)
    flux = flux[~flux["coin"].str.contains(":")]
    if flux.empty:
        raise SystemExit("magasin vide : lancer tools/magasin_barres.py d'abord")
    coins = sorted(flux["coin"].unique())
    rang = {c: i for i, c in enumerate(coins)}
    h0, h1 = int(flux["pas"].min()), int(flux["pas"].max())
    n_h = h1 - h0 + 1
    achat, vente = np.zeros((n_h, len(coins))), np.zeros((n_h, len(coins)))
    li, co = (flux["pas"].to_numpy(np.int64) - h0), flux["coin"].map(rang).to_numpy(np.int64)
    achat[li, co], vente[li, co] = flux["achat_usd"].to_numpy(float), flux["vente_usd"].to_numpy(float)
    close = np.full((n_h + 25, len(coins)), np.nan)                 # cloture de la bougie 1 h qui s'ouvre a l'heure h
    for r in T._lignes(root, T._shards(root, "candle", "candles_1h")):
        c, t = r.get("coin"), r.get("t_ms")
        if c in rang and isinstance(t, int) and t % HEURE_MS == 0 and isinstance(r.get("recv_ms"), (int, float)) and r["recv_ms"] >= t + HEURE_MS:
            k = t // HEURE_MS - h0
            if 0 <= k < close.shape[0]:
                try:
                    close[k, rang[c]] = float(r["c"])
                except (TypeError, ValueError):
                    pass
    import pandas as pd

    total = pd.DataFrame(achat + vente)
    vol24 = total.rolling(24, min_periods=20).sum().to_numpy()
    seuil = np.sort(np.where(vol24 >= 1e6, vol24, -np.inf), axis=1)[:, -50][:, None] if len(coins) >= 50 else np.full((n_h, 1), 1e6)
    univers = (vol24 >= 1e6) & (vol24 >= seuil)
    heures = np.arange(h0, h1 + 1)
    sortie = {"coins": len(coins), "heures": int(n_h), "du": T._jour(h0 // 24), "au": T._jour(h1 // 24),
              "coins_dans_l_univers_mediane": int(np.median(univers.sum(axis=1))), "fenetres": {},
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for f in FENETRES_H:
        a, v = pd.DataFrame(achat).rolling(f, min_periods=f).sum().to_numpy(), pd.DataFrame(vente).rolling(f, min_periods=f).sum().to_numpy()
        with np.errstate(invalid="ignore", divide="ignore"):
            signal = np.where(univers & ((a + v) > 0), (a - v) / (a + v), np.nan)
            # la barre h couvre [h, h+1[ ; le signal est connu a h+1 = cloture de la bougie h ; rendement de cette cloture a +f heures
            futur = close[f:n_h + f] / close[:n_h] - 1.0
            meme = close[:n_h] / np.concatenate([np.full((f, len(coins)), np.nan), close[:n_h - f]]) - 1.0 if n_h > f else np.full_like(signal, np.nan)
        ic, ecart, ic0 = np.full(n_h, np.nan), np.full(n_h, np.nan), np.full(n_h, np.nan)
        pas = range(0, n_h, f)                                       # periodes NON chevauchantes
        for k in pas:
            ic[k], ecart[k] = ic_et_ecart(signal[k], futur[k])
            ic0[k], _ = ic_et_ecart(signal[k], meme[k])
        sortie["fenetres"][f"{f}h"] = {"ic_avec_le_rendement_de_la_meme_periode": _par_jour(ic0, heures),
                                       "ic_avec_le_rendement_suivant": _par_jour(ic, heures),
                                       "ecart_haut_moins_bas_bps": {**(e := _par_jour(ecart * 1e4, heures)),
                                                                    "moyenne": round(e["moyenne"], 2) if "moyenne" in e else None}}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "fenetres"}, ensure_ascii=False))
    for f, x in s["fenetres"].items():
        for nom, y in x.items():
            print(f"  {f:4s} {nom:42s} moyenne {y.get('moyenne')} | t {y.get('t_par_jour')} | {y.get('heures')} periodes, {y.get('jours')} j")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
