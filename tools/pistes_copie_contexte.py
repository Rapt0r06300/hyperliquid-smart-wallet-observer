r"""Contexte d'une decision de leader : levier, perte en cours du vault, ecart avec Binance (29/11/2026). PAPER.

Trois familles du coffre jamais jointes aux decisions (nos enregistrements, depuis fin octobre 2026) :
  ``snapshot``          etat de chaque vault : levier, perte depuis son plus haut -> idees 25 et 29/30
  ``venue_dispersion``  ecart de prix entre Hyperliquid et Binance, par coin   -> idee 54
Chaque decision recoit le DERNIER releve anterieur (jamais un releve posterieur ; perime au-dela de 6 h pour un vault,
de 10 min pour un prix). Declare au registre avant mesure ; unite statistique = le jour ; EXPLORATOIRE.
  25  levier du vault au moment d'une entree : eleve (>= 3) contre faible (< 1)
  29  vault en forte perte (<= -20 % sous son plus haut) contre vault pres de son plus haut (>= -2 %)
  54  le leader traite dans le sens qui REFERME l'ecart avec Binance (achete quand Hyperliquid est moins cher d'au
      moins 5 bps, vend quand il est plus cher) contre le sens qui l'ouvre
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from hl_observer.datasets.flux_compresse import ouvrir_lecture

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import decroissance_avantage_leader as D  # noqa: E402
import magasin_barres as M  # noqa: E402
import pistes_copie_table as P1  # noqa: E402

SORTIE = P1.SORTIE.with_name("PISTES_COPIE_CONTEXTE.json")


def dernier_avant(t_ref: np.ndarray, valeurs: np.ndarray, t_ms: np.ndarray, perime_ms: int) -> np.ndarray:
    """``t_ref`` trie croissant. Pour chaque instant ``t_ms`` : valeur du dernier releve STRICTEMENT anterieur, NaN
    s'il n'y en a pas ou s'il a plus de ``perime_ms``."""
    i = np.searchsorted(t_ref, t_ms, "left") - 1
    ok = i >= 0
    i = np.maximum(i, 0)
    ok &= t_ms - t_ref[i] <= perime_ms
    return np.where(ok, valeurs[i], np.nan)


def etats_des_vaults(root: Path) -> dict[str, dict[str, np.ndarray]]:
    lire = M._charger_json()
    brut: dict[str, dict] = {}
    for s in M._shards(root, "snapshot"):
        with ouvrir_lecture(root / s["shard"], "rb") as h:
            for ligne in h:
                try:
                    r = lire(ligne)
                    ts, vault = int(r["ts_ms"]), str(r["vault"]).lower()
                except (ValueError, KeyError, TypeError):
                    continue
                nombre = lambda x: float(x) if isinstance(x, (int, float)) else float("nan")      # noqa: E731 -- absent reste inconnu
                brut.setdefault(vault, {})[ts] = (nombre(r.get("levier")), nombre(r.get("drawdown_pct")))
    sortie = {}
    for v, par_ts in brut.items():
        a = np.array([(ts, *par_ts[ts]) for ts in sorted(par_ts)], dtype=float).reshape(-1, 3)
        sortie[v] = {"ts": a[:, 0].astype(np.int64), "levier": a[:, 1], "perte": a[:, 2]}
    return sortie


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    tables = sorted((root / D.CACHE).glob("table_*.parquet"), key=lambda p: p.stat().st_mtime)
    t = pd.read_parquet(tables[-1], columns=["unit", "coin", "signe", "action", "t0", "t_available", "jour", "net_suivre_4h",
                                             "net_suivre_24h", "net_contrer_4h", "net_contrer_24h"])
    n = len(t)
    unite, coin = t["unit"].str.lower().to_numpy(str), t["coin"].to_numpy(str)
    signe, jours = t["signe"].to_numpy(float), t["jour"].to_numpy(np.int64)
    t0, tc = t["t0"].to_numpy(np.int64), t["t_available"].to_numpy(np.int64)
    entree = t["action"].isin(["OPEN", "ADD"]).to_numpy()
    S = lambda col, m: D.par_jour(np.where(m, t[col].to_numpy(float), np.nan), jours)                           # noqa: E731
    quatre = lambda m: {"suivre 4h": S("net_suivre_4h", m), "suivre 24h": S("net_suivre_24h", m),             # noqa: E731
                        "contrer 4h": S("net_contrer_4h", m), "contrer 24h": S("net_contrer_24h", m)}
    # --- vaults : levier et perte en cours, dernier instantane avant le DEBUT de la decision
    etats = etats_des_vaults(root)
    levier, perte = np.full(n, np.nan), np.full(n, np.nan)
    for v in np.unique(unite):
        if v in etats:
            m = unite == v
            levier[m] = dernier_avant(etats[v]["ts"], etats[v]["levier"], t0[m], 6 * 3_600_000)
            perte[m] = dernier_avant(etats[v]["ts"], etats[v]["perte"], t0[m], 6 * 3_600_000)
    pistes: dict = {"decisions_avec_etat_du_vault": int((entree & np.isfinite(levier)).sum()),
                    "levier_median": round(float(np.nanmedian(levier[entree])), 2) if np.isfinite(levier[entree]).any() else None,
                    "25_levier_a_l_entree": {"levier >= 3": quatre(entree & (levier >= 3)), "levier < 1": quatre(entree & (levier < 1))},
                    "29_perte_en_cours_du_vault": {"vault a -20 % ou pire sous son plus haut": quatre(entree & (perte <= -20)),
                                                   "vault a moins de 2 % de son plus haut": quatre(entree & (perte >= -2))}}
    # --- ecart avec Binance, dernier releve du coin avant que la decision soit connue
    d = M.charger_etats(root, "venue_dispersion", 1)
    ecart = np.full(n, np.nan)
    for c, g in d.groupby("coin", sort=False):
        m = coin == c
        if m.any():
            g = g.sort_values("ts")
            ecart[m] = dernier_avant(g["ts"].to_numpy(np.int64), g["ecart_prix_bps"].to_numpy(float), tc[m], 10 * 60_000)
    referme = entree & (((signe > 0) & (ecart <= -5)) | ((signe < 0) & (ecart >= 5)))
    ouvre = entree & (((signe > 0) & (ecart >= 5)) | ((signe < 0) & (ecart <= -5)))
    pistes["54_ecart_avec_binance"] = {"decisions_avec_ecart_connu": int((entree & np.isfinite(ecart)).sum()),
                                       "ecart_absolu_median_bps": round(float(np.nanmedian(np.abs(ecart[entree]))), 2) if np.isfinite(ecart[entree]).any() else None,
                                       "le leader referme l'ecart (>= 5 bps)": quatre(referme), "le leader ouvre l'ecart": quatre(ouvre),
                                       "ecart faible (< 2 bps)": quatre(entree & (np.abs(ecart) < 2))}
    sortie = {"table": tables[-1].name, "pistes": pistes, "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def _aplatir(prefixe: str, noeud, lignes: list) -> None:
    if isinstance(noeud, dict) and any(isinstance(v, dict) for v in noeud.values()):
        for k, v in noeud.items():
            _aplatir(f"{prefixe} | {k}", v, lignes)
    else:
        lignes.append(f"  {prefixe} : {noeud}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    lignes: list = []
    _aplatir("", s["pistes"], lignes)
    print("\n".join(lignes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
