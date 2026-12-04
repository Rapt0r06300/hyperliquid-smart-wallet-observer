r"""Liquidations et depassements de prix (29/11/2026). PAPER, lecture seule, hors famille CopyVault -- a valider.

Deux familles du coffre jamais lues par le labo (nos enregistrements seulement, sources externes exclues) :
  ``overshoot``   378 000 instants ou le prix du carnet s'ecarte de l'oracle, avec le prix 15, 30, 60 et 120 secondes
                  apres (26 jours, 208 coins) -> idees 55 et 75 : traiter CONTRE l'ecart, le prix revient-il ?
  ``liquidation`` fills de liquidation ou nos vaults suivis sont partie (30 jours) -> idees 16 et 76 : apres une
                  rafale de liquidations sur un coin, le prix rebondit-il dans les 5, 30 et 60 minutes ?
Declare au registre avant mesure ; unite statistique = le jour ; EXPLORATOIRE. Le cout a battre est rappele dans le
resultat : 9 bps de frais plus l'ecart du carnet (11 bps de demi-ecart d'impact en mediane, 26 pour les coins chers).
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
import facteurs_marche as T  # noqa: E402
import magasin_barres as M  # noqa: E402
from twap_annonces import prix_a  # noqa: E402

SORTIE = T.RAPPORTS / "PISTES_LIQUIDATIONS.json"
TRANCHES = ((20.0, 50.0), (50.0, 100.0), (100.0, 300.0), (300.0, 2000.0))
ESPACEMENT_MS = 300_000


def premiers_d_episode(t_ms: np.ndarray, groupes: np.ndarray, espacement_ms: int = ESPACEMENT_MS) -> np.ndarray:
    """Vrai pour la premiere ligne de chaque episode : aucune autre ligne du meme groupe dans les ``espacement_ms``
    precedentes (un episode qui dure ne compte qu'une fois)."""
    garde = np.zeros(t_ms.size, dtype=bool)
    ordre = np.lexsort((t_ms, groupes))
    dernier_groupe, dernier_t = None, 0
    for i in ordre:
        if groupes[i] != dernier_groupe or t_ms[i] - dernier_t >= espacement_ms:
            garde[i] = True
        dernier_groupe, dernier_t = groupes[i], t_ms[i]
    return garde


def _lire(root: Path, famille: str):
    for s in M._shards(root, famille):
        with ouvrir_lecture(root / s["shard"], "rt", encoding="utf-8") as h:
            for ligne in h:
                if ligne.strip():
                    try:
                        yield json.loads(ligne)
                    except ValueError:
                        continue


def depassements(root: Path) -> dict:
    import pandas as pd

    d = pd.DataFrame(_lire(root, "overshoot")).drop_duplicates(subset=["coin", "ts_ms"])
    n_lu = len(d)
    d = d[(d["prix_fige"] != True) & (d["mid_at_event"] > 0) & d["overshoot_bps"].abs().between(20.0, 2000.0)]      # noqa: E712
    d = d[premiers_d_episode(d["ts_ms"].to_numpy(np.int64), d["coin"].to_numpy(str))]
    sens = np.where(d["overshoot_bps"].to_numpy(float) > 0, -1.0, 1.0)                 # carnet au-dessus de l'oracle : on VEND
    jours = (d["ts_ms"].to_numpy(np.int64) // 86_400_000)
    ecart = d["overshoot_bps"].abs().to_numpy(float)
    m0 = d["mid_at_event"].to_numpy(float)
    bloc: dict = {"instants_lus": int(n_lu), "episodes_gardes": int(len(d)), "coins": int(d["coin"].nunique()), "jours": int(np.unique(jours).size),
                  "regle": "premier instant d'un episode (5 min sans autre depassement du coin), prix figes ecartes, on traite contre l'ecart",
                  "cout_a_battre_bps": "9 de frais + 2 demi-ecarts du carnet (mediane 11, coins chers 26) : de 30 a 60 bps"}
    for bas, haut in TRANCHES:
        g = (ecart >= bas) & (ecart < haut)
        ligne = {"episodes": int(g.sum())}
        for h in (15, 30, 60, 120):
            brut = sens * (d[f"mid_fwd_{h}s"].to_numpy(float) / m0 - 1.0) * 1e4
            ligne[f"retour brut a {h} s"] = D.par_jour(np.where(g, brut, np.nan), jours)
        bloc[f"ecart de {bas:g} a {haut:g} bps"] = ligne
    return bloc


def rafales(root: Path) -> dict:
    import pandas as pd

    q = pd.DataFrame(_lire(root, "liquidation"))
    q = q.drop_duplicates(subset=["tid", "hash", "ts_ms", "coin"])
    q["usd"] = q["px"].astype(float) * q["sz"].astype(float)
    liquide = q["liquidatedUser"].astype(str).str.lower() == q["vault"].astype(str).str.lower()
    q["flux"] = np.where(liquide, 1.0, -1.0) * q["signe"].astype(float)                 # sens de l'ordre FORCE
    q["bloc"] = q["ts_ms"] // ESPACEMENT_MS
    g = q.groupby(["coin", "bloc"]).agg(usd=("usd", "sum"), net=("flux", lambda s: float(np.sign(s.sum()))), fin=("ts_ms", "max")).reset_index()
    g = g[(g["usd"] >= 10_000) & (g["net"] != 0)]
    g = g[premiers_d_episode(g["fin"].to_numpy(np.int64), g["coin"].to_numpy(str), 3_600_000)]
    b5 = D.bougies_5m(root)
    jours = g["fin"].to_numpy(np.int64) // 86_400_000
    bloc: dict = {"fills_de_liquidation": int(len(q)), "vaults": int(q["vault"].nunique()), "dollars": round(float(q["usd"].sum())),
                  "part_ou_le_vault_est_le_liquide": round(float(liquide.mean()), 3),
                  "rafales (>= 10 000 USD en 5 min, 1 h sans autre rafale du coin)": int(len(g))}
    for h in (5, 30, 60):
        rebond = np.full(len(g), np.nan)
        for i, (c, fin, net) in enumerate(zip(g["coin"].to_numpy(str), g["fin"].to_numpy(np.int64), g["net"].to_numpy(float))):
            if c in b5:
                clot, px = b5[c]
                p0, p1 = prix_a(clot, px, np.array([fin])), prix_a(clot, px, np.array([fin + h * 60_000 + D.PAS_MS]))
                rebond[i] = -net * (p1[0] / p0[0] - 1.0) * 1e4                       # CONTRE l'ordre force
        bloc[f"rebond brut a {h} min"] = D.par_jour(rebond, jours) if np.isfinite(rebond).sum() >= 30 else {
            "rafales_mesurees": int(np.isfinite(rebond).sum()),
            "moyenne_bps": round(float(np.nanmean(rebond)), 1) if np.isfinite(rebond).any() else None}
    return bloc


SORTIE_REELS = T.RAPPORTS / "PISTES_LIQUIDATIONS_PRIX_REELS.json"
FRAIS_AGRESSIFS_BPS = 9.0                       # deux ordres agressifs a 4,5 bps
LATENCE_S = 2                                    # delai entre la detection et notre ordre


def fade_aux_prix_reels(sens: np.ndarray, t_s: np.ndarray, secondes: np.ndarray, bid: np.ndarray, ask: np.ndarray, *,
                        tenue_s: int, latence_s: int = LATENCE_S) -> dict[str, np.ndarray]:
    """On traite contre l'ecart aux VRAIS prix : achat au vendeur puis revente a l'acheteur (ou l'inverse), ``latence_s``
    secondes apres la detection, sortie ``tenue_s`` secondes plus tard. Renvoie net (frais retires), reference de
    milieu a milieu et ecart du carnet a l'entree, en bps ; NaN si une cotation manque ou est perimee."""
    te = t_s + latence_s
    be, ae = M.cotation_a(secondes, bid, ask, te)
    bx, ax = M.cotation_a(secondes, bid, ask, te + tenue_s)
    with np.errstate(invalid="ignore", divide="ignore"):
        brut = np.where(sens > 0, bx / ae - 1.0, be / ax - 1.0) * 1e4
        milieu = sens * ((bx + ax) / (be + ae) - 1.0) * 1e4
        ecart = (ae - be) / (ae + be) * 2e4
    return {"net": brut - FRAIS_AGRESSIFS_BPS, "milieu": milieu, "ecart_entree": ecart}


def prix_reels(root: Path, *, ecrire: bool) -> dict:
    import pandas as pd

    d = pd.DataFrame(_lire(root, "overshoot")).drop_duplicates(subset=["coin", "ts_ms"])
    d = d[(d["prix_fige"] != True) & (d["mid_at_event"] > 0) & d["overshoot_bps"].abs().between(20.0, 2000.0)]      # noqa: E712
    d = d[premiers_d_episode(d["ts_ms"].to_numpy(np.int64), d["coin"].to_numpy(str))]
    q = M.charger_secondes(root)
    d = d[d["coin"].isin(list(q))]
    coin, t_s = d["coin"].to_numpy(str), d["ts_ms"].to_numpy(np.int64) // 1000
    sens = np.where(d["overshoot_bps"].to_numpy(float) > 0, -1.0, 1.0)
    ecart_oracle = d["overshoot_bps"].abs().to_numpy(float)
    jours = t_s // 86_400
    sortie: dict = {"coins_a_la_seconde": sorted(q), "episodes_sur_ces_coins": int(len(d)), "latence_s": LATENCE_S,
                    "regle": "achat au prix vendeur puis revente au prix acheteur (ou l'inverse), 9 bps de frais",
                    "tenues": {}, "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    for tenue in (15, 30, 60, 120):
        r = {k: np.full(len(d), np.nan) for k in ("net", "milieu", "ecart_entree")}
        for c in np.unique(coin):
            m = coin == c
            x = fade_aux_prix_reels(sens[m], t_s[m], *q[c], tenue_s=tenue)
            for k in r:
                r[k][m] = x[k]
        bloc = {"episodes_mesures": int(np.isfinite(r["net"]).sum()),
                "ecart_du_carnet_a_l_entree_median_bps": round(float(np.nanmedian(r["ecart_entree"])), 2) if np.isfinite(r["ecart_entree"]).any() else None}
        for nom, g in (("tous", np.ones(len(d), bool)), ("ecart a l'oracle 20-50 bps", ecart_oracle < 50), ("ecart a l'oracle >= 50 bps", ecart_oracle >= 50)):
            bloc[nom] = {"net aux vrais prix": D.par_jour(np.where(g, r["net"], np.nan), jours),
                         "reference de milieu a milieu (avant tout cout)": D.par_jour(np.where(g, r["milieu"], np.nan), jours)}
        sortie["tenues"][f"{tenue} s"] = bloc
    if ecrire:
        T._ecrire(root / SORTIE_REELS, sortie)
    return sortie


def mesurer(root: Path, *, ecrire: bool) -> dict:
    sortie = {"55_75_depassements_de_prix": depassements(root), "16_76_rafales_de_liquidations": rafales(root),
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if ecrire:
        T._ecrire(root / SORTIE, sortie)
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--prix-reels", action="store_true", help="fade des depassements aux vrais prix acheteur et vendeur (micro_bbo)")
    a = ap.parse_args(argv)
    if a.prix_reels:
        s = prix_reels(Path(a.root), ecrire=not a.sans_ecriture)
        print(json.dumps({k: v for k, v in s.items() if k != "tenues"}, ensure_ascii=False)[:400])
        for tenue, bloc in s["tenues"].items():
            print(f"  {tenue} | episodes {bloc['episodes_mesures']} | ecart du carnet a l'entree {bloc['ecart_du_carnet_a_l_entree_median_bps']} bps")
            for nom in ("tous", "ecart a l'oracle 20-50 bps", "ecart a l'oracle >= 50 bps"):
                for k, v in bloc[nom].items():
                    print(f"      {nom} | {k} : {v}")
        return 0
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    for nom, bloc in s.items():
        if isinstance(bloc, dict):
            for k, v in bloc.items():
                if isinstance(v, dict) and any(isinstance(x, dict) for x in v.values()):
                    for kk, vv in v.items():
                        print(f"  {nom} | {k} | {kk} : {vv}")
                else:
                    print(f"  {nom} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
