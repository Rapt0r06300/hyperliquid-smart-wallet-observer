r"""Derive du week-end sur les contrats d'actions d'Hyperliquid (idee 86, 30/11/2026). PAPER, lecture seule.

Le week-end, Wall Street est fermee : l'oracle des contrats d'actions (marche ``xyz``) reste fige, mais le contrat
continue de s'echanger. Au lundi, l'ouverture fixe le vrai cours. Question declaree : le mouvement du contrat pendant
le week-end (vendredi 21 h UTC -> dimanche 22 h UTC) se PROLONGE-t-il ou se CORRIGE-t-il jusqu'au lundi 15 h UTC
(apres l'ouverture de 14 h 30) ? Deux regles : suivre le mouvement, ou le contrer, du dimanche 22 h au lundi 15 h.
Frais : 25 bps aller-retour (frais doubles des marches HIP-3 + ecart). Nos bougies a la minute, rien d'externe.
Unite statistique : le WEEK-END (les actions d'un meme week-end bougent ensemble).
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

import magasin_barres as M  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "DERIVE_WEEK_END_ACTIONS.json"
FRAIS_BPS = 25.0
FENETRE_MIN = 10


def instants_du_week_end(vendredi: dt.date) -> tuple[int, int, int]:
    """Minutes (depuis 1970) : vendredi 21 h, dimanche 22 h, lundi 15 h (UTC)."""
    base = dt.datetime(vendredi.year, vendredi.month, vendredi.day, tzinfo=dt.timezone.utc)
    m = lambda d: int(d.timestamp() // 60)                                     # noqa: E731
    return m(base + dt.timedelta(hours=21)), m(base + dt.timedelta(days=2, hours=22)), m(base + dt.timedelta(days=3, hours=15))


def prix_avant(prix: dict[int, float], minute: int, fenetre: int = FENETRE_MIN) -> float | None:
    """Derniere cloture connue a ``minute`` ou dans les ``fenetre`` minutes d'avant."""
    for k in range(fenetre + 1):
        if minute - k in prix:
            return prix[minute - k]
    return None


def mesurer_week_ends(prix: dict[str, dict[int, float]], vendredis: list[dt.date], frais_bps: float = FRAIS_BPS) -> dict:
    lignes = []
    for v in vendredis:
        f, s, l = instants_du_week_end(v)
        for coin, p in prix.items():
            a, b, c = prix_avant(p, f), prix_avant(p, s), prix_avant(p, l)
            if a and b and c:
                w, m = np.log(b / a) * 1e4, np.log(c / b) * 1e4
                if abs(w) >= 1:
                    lignes.append({"vendredi": v.isoformat(), "coin": coin, "week_end_bps": round(w, 2), "lundi_bps": round(m, 2),
                                   "suivre_bps": round(np.sign(w) * m - frais_bps, 2), "contrer_bps": round(-np.sign(w) * m - frais_bps, 2)})
    par_we: dict[str, dict[str, list]] = {}
    for x in lignes:
        par_we.setdefault(x["vendredi"], {"suivre": [], "contrer": []})
        par_we[x["vendredi"]]["suivre"].append(x["suivre_bps"])
        par_we[x["vendredi"]]["contrer"].append(x["contrer_bps"])

    def resume(cle):
        v = np.array([np.mean(d[cle]) for d in par_we.values()])
        if v.size < 2:
            return {"week_ends": int(v.size), "moyenne_bps": round(float(v.mean()), 2) if v.size else None}
        return {"week_ends": int(v.size), "moyenne_bps": round(float(v.mean()), 2),
                "t": round(float(v.mean() / (v.std(ddof=1) / np.sqrt(v.size))), 2) if v.std(ddof=1) > 0 else None,
                "par_week_end_bps": [round(float(x), 1) for x in v]}

    w = np.array([x["week_end_bps"] for x in lignes])
    m = np.array([x["lundi_bps"] for x in lignes])
    return {"observations": len(lignes), "contrats": len({x["coin"] for x in lignes}),
            "correlation_week_end_lundi": round(float(np.corrcoef(w, m)[0, 1]), 3) if len(lignes) > 3 else None,
            "suivre": resume("suivre"), "contrer": resume("contrer"), "detail": lignes}


def lire_prix(root: Path) -> dict[str, dict[int, float]]:
    """Clotures a la minute des contrats ``xyz`` dans nos bougies (shards externes exclus)."""
    lire = M._charger_json()
    prix: dict[str, dict[int, float]] = {}
    for s in M._shards(root, "candle"):
        with ouvrir_lecture(root / s["shard"], "rb") as h:
            for brut in h:
                if b'"xyz:' not in brut:
                    continue
                try:
                    r = lire(brut)
                    if r.get("interval") == "1m":
                        prix.setdefault(r["coin"], {})[int(r["open_ts_ms"]) // 60_000] = float(r["close"])
                except (ValueError, KeyError, TypeError):
                    continue
    return prix


#: 1/12/2026 : SOURCE EXTERNE (CryptoHFTData), rangee a part. Nos bougies ne couvraient qu'un week-end complet ; leurs
#: prix de marque (une valeur toutes les ~30 s) couvrent les contrats ``xyz`` depuis le 9/04/2026. Meme regle, memes
#: frais, meme critere : seule la source des prix change. Jamais presentee comme un historique recu par Alina.
SORTIE_EXTERNE = SORTIE.with_name("DERIVE_WEEK_END_ACTIONS_EXTERNE.json")
CACHE_EXTERNE = SORTIE.parent / "hip3_funding" / "horaire"
MESURES_MIN_PAR_HEURE = 100                  # ~120 a 240 attendues : en dessous, la derniere valeur peut dater


def lire_prix_externe(root: Path) -> dict[str, dict[int, float]]:
    """Dernier prix de marque de chaque heure des contrats ``xyz`` (cache horaire de ``etude_hip3_funding.py``), pose a
    la derniere minute de l'heure : ``prix_avant`` le retrouve a l'heure ronde suivante (fenetre de 10 minutes)."""
    import pandas as pd

    prix: dict[str, dict[int, float]] = {}
    for f in sorted((root / CACHE_EXTERNE).glob("*.parquet")):
        d = pd.read_parquet(f, columns=["symbol", "heure", "mark", "n"])
        d = d[d["symbol"].str.startswith("xyz:") & (d["n"] >= MESURES_MIN_PAR_HEURE) & (d["mark"] > 0)]
        for coin, heure, mark in zip(d["symbol"], d["heure"], d["mark"]):
            prix.setdefault(coin, {})[(int(heure) + 1) * 60 - 1] = float(mark)
    return prix


def mesurer(root: Path, *, ecrire: bool, externe: bool = False, frais_bps: float = FRAIS_BPS) -> dict:
    prix = lire_prix_externe(root) if externe else lire_prix(root)
    minutes = [m for p in prix.values() for m in p]
    if not minutes:
        raise SystemExit("aucune bougie de contrat d'action")
    d0 = dt.datetime.fromtimestamp(min(minutes) * 60, dt.timezone.utc).date()
    d1 = dt.datetime.fromtimestamp(max(minutes) * 60, dt.timezone.utc).date()
    vendredis = [d0 + dt.timedelta(days=k) for k in range((d1 - d0).days + 1) if (d0 + dt.timedelta(days=k)).weekday() == 4]
    r = mesurer_week_ends(prix, vendredis, frais_bps)
    sortie = {**{k: v for k, v in r.items() if k != "detail"}, "du": d0.isoformat(), "au": d1.isoformat(),
              "vendredis": [v.isoformat() for v in vendredis], "frais_bps": frais_bps,
              "critere_declare": "une regle n'est candidate que si son net moyen par week-end est > 0 avec t >= 3",
              "detail": r["detail"], "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
    if externe:
        sortie["source"] = "EXTERNE CryptoHFTData : prix de MARQUE (pas des prix echanges), jamais SAFE"
    if ecrire:
        (root / (SORTIE_EXTERNE if externe else SORTIE)).write_text(json.dumps(sortie, ensure_ascii=False, indent=1),
                                                                     encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    ap.add_argument("--externe", action="store_true",
                    help="prix de marque CryptoHFTData (source EXTERNE, plus longue) au lieu de nos bougies")
    ap.add_argument("--frais-bps", type=float, default=FRAIS_BPS, help="aller-retour ; 25 = regle declaree")
    a = ap.parse_args(argv)
    s = mesurer(Path(a.root), ecrire=not a.sans_ecriture, externe=a.externe, frais_bps=a.frais_bps)
    print(json.dumps({k: v for k, v in s.items() if k != "detail"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
