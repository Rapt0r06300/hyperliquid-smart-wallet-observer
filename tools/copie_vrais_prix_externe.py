r"""La copie des leaders aux VRAIS prix du carnet, sur 30 journees pleines (30/11/2026). PAPER, lecture seule.

Demande de Florent : ne pas attendre le 6/12 (30 journees de NOS carnets). Ici les carnets viennent d'une SOURCE
EXTERNE (CryptoHFTData, une photo toutes les ~12 s, octobre 2026, 40 coins) et les decisions des leaders de NOS
releves de transactions (``fills_backfill``). Validation SEPAREE : ce resultat ne remplace pas le compteur du labo.

  decision  = fills d'un meme leader, coin et sens separes de moins de 6 minutes ; connue 6 minutes apres le dernier
              fill (meme convention que le moteur) ; on ne garde que les ENTREES (la position grossit) ;
  copie     = meme sens que le leader : achat au prix VENDEUR de la derniere photo du carnet (vieille de 30 s au
              plus), revente au prix ACHETEUR 1 h, 4 h ou 24 h plus tard ; 9 bps de frais ; « contrer » = l'inverse ;
  jugement  = moyenne par jour, t sur les jours. Declare au registre avant mesure.
"""
from __future__ import annotations

import argparse
import datetime as dt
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

import collecter_cryptohftdata as C  # noqa: E402
import decroissance_avantage_leader as D  # noqa: E402
import facteurs_marche as T  # noqa: E402
import magasin_barres as M  # noqa: E402

SORTIE = T.RAPPORTS.parent / "COPIE_VRAIS_PRIX_EXTERNE.json"
ECART_MS, RETARD_MS, PERIME_MS, FRAIS_BPS = 360_000, 360_000, 30_000, 9.0
HORIZONS_H = (1, 4, 24)
JOUR_MS = 86_400_000


def decisions(ts: np.ndarray, signe: np.ndarray, usd: np.ndarray, avant: np.ndarray, taille: np.ndarray,
              ecart_ms: int = ECART_MS) -> dict[str, np.ndarray]:
    """Un (leader, coin), fills TRIES par instant. Regroupe les fills consecutifs de meme sens separes de moins de
    ``ecart_ms``. Par groupe : debut, fin, sens, dollars, et ``entree`` (la position est plus grosse apres qu'avant)."""
    if ts.size == 0:
        return {k: np.array([]) for k in ("t0", "t_fin", "signe", "usd", "entree")}
    coupe = np.concatenate([[True], (np.diff(ts) >= ecart_ms) | (signe[1:] != signe[:-1])])
    debut = np.flatnonzero(coupe)
    fin = np.concatenate([debut[1:], [ts.size]]) - 1
    apres = avant[fin] + signe[fin] * taille[fin]
    return {"t0": ts[debut], "t_fin": ts[fin], "signe": signe[debut], "usd": np.add.reduceat(usd, debut),
            "entree": np.abs(apres) > np.abs(avant[debut]) * (1 + 1e-9) + 1e-12}


def cotation(ts: np.ndarray, bid: np.ndarray, ask: np.ndarray, t: np.ndarray, perime_ms: int = PERIME_MS):
    """Derniere photo du carnet a l'instant ``t`` ou avant ; NaN si elle a plus de ``perime_ms``."""
    if ts.size == 0:
        return np.full(t.size, np.nan), np.full(t.size, np.nan)
    i = np.searchsorted(ts, t, "right") - 1
    ok = i >= 0
    i = np.maximum(i, 0)
    ok &= t - ts[i] <= perime_ms
    return np.where(ok, bid[i], np.nan), np.where(ok, ask[i], np.nan)


def net_de_la_copie(signe: np.ndarray, t_ms: np.ndarray, ts: np.ndarray, bid: np.ndarray, ask: np.ndarray, tenue_ms: int) -> np.ndarray:
    """Copie dans le sens du leader aux prix executables, frais retires (bps). Acheteur : achete au vendeur, revend a
    l'acheteur. Vendeur : vend a l'acheteur, rachete au vendeur. NaN si une des deux cotations manque."""
    be, ae = cotation(ts, bid, ask, t_ms)
    bx, ax = cotation(ts, bid, ask, t_ms + tenue_ms)
    with np.errstate(invalid="ignore", divide="ignore"):
        brut = np.where(signe > 0, bx / ae - 1.0, be / ax - 1.0) * 1e4
    return brut - FRAIS_BPS


def lire_fills(root: Path, jours: set[int], coins: set[str]) -> dict[tuple[str, str], np.ndarray]:
    """Fills de nos releves pour ces jours et ces coins, par (leader, coin), dedoublonnes et tries."""
    lire = M._charger_json()
    brut: dict[tuple[str, str], set] = {}
    for s in M._shards(root, "fills_backfill"):
        if "fills" not in s["shard"].split("__", 1)[-1]:
            continue
        with ouvrir_lecture(root / s["shard"], "rb") as h:
            for ligne in h:
                try:
                    r = lire(ligne)
                    ts, c = int(r["ts_ms"]), r["coin"]
                    if c not in coins or ts // JOUR_MS not in jours:
                        continue
                    brut.setdefault((str(r["vault"]).lower(), c), set()).add(
                        (ts, float(r["signe"]), float(r["px"]), float(r["sz"]), float(r["start_position"])))
                except (ValueError, KeyError, TypeError):
                    continue
    return {k: np.array(sorted(v), dtype=float) for k, v in brut.items()}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    manifeste = json.loads((root / C.DOSSIER / "MANIFESTE.json").read_text(encoding="utf-8"))
    dates = [d for d in manifeste["jours"] if (root / C.DOSSIER / "carnets" / d).is_dir()]
    jours = {(dt.date.fromisoformat(d) - dt.date(1970, 1, 1)).days: d for d in dates}
    carnets: dict[str, tuple] = {}
    for coin in manifeste["coins"]:
        blocs = [np.load(f, allow_pickle=False) for d in dates for f in [root / C.DOSSIER / "carnets" / d / f"{coin}.npz"] if f.is_file()]
        if blocs:
            ts = np.concatenate([b["ts"] for b in blocs]).astype(np.int64)
            ordre = np.argsort(ts, kind="stable")
            carnets[coin] = (ts[ordre], np.concatenate([b["bid"] for b in blocs])[ordre], np.concatenate([b["ask"] for b in blocs])[ordre])
    fills = lire_fills(root, set(jours) | {max(jours) + 1} if jours else set(), set(carnets))
    lignes = {k: [] for k in ("jour", "signe", "usd", "leader", *[f"suivre_{h}h" for h in HORIZONS_H])}
    for (leader, coin), a in fills.items():
        d = decisions(a[:, 0].astype(np.int64), a[:, 1], a[:, 2] * a[:, 3], a[:, 4], a[:, 3])
        m = d["entree"].astype(bool) & np.isin(d["t0"] // JOUR_MS, list(jours))
        if not m.any():
            continue
        t_connu = d["t_fin"][m] + RETARD_MS
        ts, bid, ask = carnets[coin]
        lignes["jour"].append(t_connu // JOUR_MS); lignes["signe"].append(d["signe"][m]); lignes["usd"].append(d["usd"][m])
        lignes["leader"].append(np.full(int(m.sum()), hash(leader) % 10 ** 9))
        for h in HORIZONS_H:
            lignes[f"suivre_{h}h"].append(net_de_la_copie(d["signe"][m], t_connu, ts, bid, ask, h * 3_600_000))
    if not lignes["jour"]:
        raise SystemExit("aucune decision : carnets ou fills absents pour ces jours")
    x = {k: np.concatenate(v) for k, v in lignes.items()}
    sortie = {"origine": "carnets : SOURCE EXTERNE CryptoHFTData ; decisions : nos releves de transactions ; validation separee",
              "jours_de_carnets": len(dates), "du": dates[0], "au": dates[-1], "coins": len(carnets),
              "leaders": int(np.unique(x["leader"]).size), "entrees": int(x["jour"].size),
              "regle": "entree 6 min apres le dernier fill, aux prix du carnet (photo de 30 s au plus), 9 bps de frais", "horizons": {},
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    gros = x["usd"] >= 10_000
    for h in HORIZONS_H:
        v = x[f"suivre_{h}h"]
        contrer = -(v + FRAIS_BPS) - FRAIS_BPS                         # sens inverse : meme ecart du carnet paye, memes frais
        sortie["horizons"][f"{h} h"] = {"suivre": D.par_jour(v, x["jour"]), "contrer (approche)": D.par_jour(contrer, x["jour"]),
                                        "suivre, entrees d'au moins 10 000 USD": D.par_jour(np.where(gros, v, np.nan), x["jour"]),
                                        "suivre, achats": D.par_jour(np.where(x["signe"] > 0, v, np.nan), x["jour"]),
                                        "suivre, ventes": D.par_jour(np.where(x["signe"] < 0, v, np.nan), x["jour"]),
                                        "part_des_entrees_avec_carnet": round(float(np.isfinite(v).mean()), 3)}
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture)
    print(json.dumps({k: v for k, v in s.items() if k != "horizons"}, ensure_ascii=False))
    for h, bloc in s["horizons"].items():
        for k, v in bloc.items():
            print(f"  {h} | {k} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
