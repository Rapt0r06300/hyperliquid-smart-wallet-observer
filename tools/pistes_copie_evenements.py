r"""Trois contextes de plus pour chaque decision de leader (« Labo » 19, 21, 22 ; 30/11/2026). PAPER, lecture seule.

Chaque decision d'ENTREE (ouverture ou renfort) de la table du moteur recoit, a partir des briques d'evenements du
magasin, le DERNIER releve anterieur (jamais un releve posterieur) :
  22  position du leader sur ce coin AVANT la decision, rapportee a la valeur de son vault (instantane de moins de 6 h) :
      forte (>= 20 %) contre nulle ;
  21  ordres en attente du leader sur ce coin DANS LE MEME SENS (photo de moins de 6 h) : au moins 1 000 $ contre aucun ;
  19  liquidations sur ce coin dans l'heure qui precede le moment ou la decision est connue : au moins 50 000 $ contre aucune.
Gain mesure : celui de la table (suivre ou contrer, 4 h et 24 h, frais compris), par jour. Declare au registre avant mesure.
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
import pistes_copie_contexte as C  # noqa: E402
import pistes_copie_table as P1  # noqa: E402

SORTIE = P1.SORTIE.with_name("PISTES_COPIE_EVENEMENTS.json")
SIX_H, HEURE = 6 * 3_600_000, 3_600_000


def changements(df, cle: list[str], valeur: str):
    """Ne garde, par cle, que la premiere ligne et celles ou ``valeur`` change (une position qui ne bouge pas n'apprend rien)."""
    df = df.sort_values([*cle, "ts"], kind="stable")
    garder = np.ones(len(df), dtype=bool)
    if len(df) > 1:
        meme = np.ones(len(df) - 1, dtype=bool)
        for k in cle:
            v = df[k].to_numpy()
            meme &= v[1:] == v[:-1]
        x = df[valeur].to_numpy(float)
        egal = (x[1:] == x[:-1]) | (np.isnan(x[1:]) & np.isnan(x[:-1]))
        garder[1:] = ~(meme & egal)
    return df[garder]


def positions_reduites(root: Path, vaults: set[str] | None = None, coins: set[str] | None = None):
    """Positions des vaults reduites aux CHANGEMENTS, et seulement pour les vaults et coins demandes (memoire)."""
    import pandas as pd

    blocs = []
    for f in sorted((root / M.MAGASIN / "evenements_positions_vaults").glob("*.parquet")):
        if f.name.endswith(".tmp.parquet"):
            continue
        filtres = []                                                      # filtre a la LECTURE : les autres lignes ne montent jamais en memoire
        if vaults is not None:
            filtres.append(("vault", "in", sorted(vaults)))
        if coins is not None:
            filtres.append(("coin", "in", sorted(coins)))
        d = pd.read_parquet(f, columns=["vault", "ts", "coin", "szi", "prix_entree", "nav_usd"], filters=filtres or None)
        if len(d):
            d["vault"], d["coin"] = d["vault"].str.lower().astype("category"), d["coin"].astype("category")
            d["poids"] = (d["szi"].abs() * d["prix_entree"] / d["nav_usd"]).where(d["nav_usd"] > 0)
            d["poids"] = np.sign(d["szi"]) * d["poids"]
            # 30/11 : on reduit sur la TAILLE de la position (le poids bouge a chaque photo avec la valeur du vault et ne
            # reduisait presque rien : 5 Go). Le poids retenu est celui du dernier changement de taille.
            d["poids"] = d["poids"].astype("float32")
            blocs.append(changements(d[["vault", "ts", "coin", "szi", "poids"]], ["vault", "coin"], "szi")[["vault", "ts", "coin", "poids"]])
    if not blocs:
        return None
    d = pd.concat([b.astype({"vault": str, "coin": str}) for b in blocs], ignore_index=True)
    return d.drop_duplicates()


def liquidations_par_coin(root: Path) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    import pandas as pd

    import pistes_liquidations as Q

    q = pd.DataFrame(Q._lire(root, "liquidation"))
    if q.empty:
        return {}
    q = q.drop_duplicates(subset=["tid", "hash", "ts_ms", "coin"])
    q["usd"] = q["px"].astype(float) * q["sz"].astype(float)
    sortie = {}
    for c, g in q.sort_values("ts_ms").groupby("coin"):
        sortie[str(c)] = (g["ts_ms"].to_numpy(np.int64), np.cumsum(g["usd"].to_numpy(float)))
    return sortie


def dollars_dans_la_fenetre(ts: np.ndarray, cumul: np.ndarray, t_ms: np.ndarray, fenetre_ms: int) -> np.ndarray:
    """Somme des dollars liquides dans ]t - fenetre, t[ (strictement avant t)."""
    fin = np.searchsorted(ts, t_ms, "left") - 1
    debut = np.searchsorted(ts, t_ms - fenetre_ms, "right") - 1
    haut = np.where(fin >= 0, cumul[np.maximum(fin, 0)], 0.0)
    bas = np.where(debut >= 0, cumul[np.maximum(debut, 0)], 0.0)
    return haut - bas


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import budget_memoire as BM

    with BM.budget(5.0) as surveillance:                      # « Labo » 33 : budget declare (5 Go : 3 depasses le 30/11)
        sortie = _mesurer(root, surveillance)
    sortie["memoire"] = surveillance.bilan()
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def _mesurer(root: Path, surveillance) -> dict:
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
    pistes: dict = {}
    # 22 -- position d'avant
    pos = positions_reduites(root, set(np.unique(unite[entree]).tolist()), set(np.unique(coin[entree]).tolist()))
    surveillance.controle()
    poids = np.full(n, np.nan)
    if pos is not None:
        for (v, c), g in pos.groupby(["vault", "coin"], sort=False):
            m = (unite == str(v).lower()) & (coin == c)
            if m.any():
                g = g.sort_values("ts")
                poids[m] = C.dernier_avant(g["ts"].to_numpy(np.int64), g["poids"].to_numpy(float), t0[m], SIX_H)
    meme_sens = np.sign(np.nan_to_num(poids)) == signe
    pistes["22_position_du_leader_avant"] = {"decisions_avec_position_connue": int((entree & np.isfinite(poids)).sum()),
                                            "forte (>= 20 % du vault, meme sens)": quatre(entree & meme_sens & (np.abs(poids) >= 0.20)),
                                            "nulle avant la decision": quatre(entree & np.isfinite(poids) & (np.abs(np.nan_to_num(poids)) < 1e-9))}
    # 21 -- ordres en attente dans le meme sens
    o = M.charger_evenements(root, "ordres_leaders", ["vault", "ts", "coin", "achat_usd", "vente_usd"])
    attente = np.full(n, np.nan)
    if len(o):
        o["meme"] = 0.0
        for (v, c), g in o.groupby(["vault", "coin"], sort=False):
            m = (unite == str(v).lower()) & (coin == c)
            if m.any():
                g = g.sort_values("ts")
                achat = C.dernier_avant(g["ts"].to_numpy(np.int64), g["achat_usd"].fillna(0).to_numpy(float), t0[m], SIX_H)
                vente = C.dernier_avant(g["ts"].to_numpy(np.int64), g["vente_usd"].fillna(0).to_numpy(float), t0[m], SIX_H)
                attente[m] = np.where(signe[m] > 0, achat, vente)
    pistes["21_ordres_en_attente_du_leader"] = {"decisions_avec_photo": int((entree & np.isfinite(attente)).sum()),
                                               "au moins 1 000 $ en attente dans le meme sens": quatre(entree & (np.nan_to_num(attente) >= 1000)),
                                               "aucun ordre en attente dans ce sens": quatre(entree & np.isfinite(attente) & (attente == 0))}
    # 19 -- liquidations dans l'heure
    liq = liquidations_par_coin(root)
    dollars = np.full(n, np.nan)
    for c, (ts, cumul) in liq.items():
        m = coin == c
        if m.any():
            dollars[m] = dollars_dans_la_fenetre(ts, cumul, tc[m], HEURE)
    connu = np.isin(coin, list(liq)) & (tc >= min((v[0][0] for v in liq.values()), default=0))
    pistes["19_liquidations_dans_l_heure"] = {"decisions_couvertes": int((entree & connu).sum()),
                                             "au moins 50 000 $ liquides": quatre(entree & (np.nan_to_num(dollars) >= 50_000)),
                                             "aucune liquidation": quatre(entree & connu & (np.nan_to_num(dollars) == 0))}
    sortie = {"table": tables[-1].name, "critere_declare": "une categorie n'est candidate que si son net est > 0 avec t >= 3 sur les jours",
              "pistes": pistes, "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    surveillance.controle()
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    for nom, bloc in s["pistes"].items():
        for k, v in bloc.items():
            print(f"  {nom} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
