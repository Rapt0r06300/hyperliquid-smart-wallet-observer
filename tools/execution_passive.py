r"""Execution en ordres PASSIFS : que coute-t-elle vraiment ? (29/11/2026). PAPER, lecture seule.

Question : au lieu d'acheter tout de suite au prix vendeur (ordre agressif, frais 4,5 bps), poser un ordre au meilleur
prix acheteur (frais 1,5 bps) et, s'il n'est pas servi au bout de H, acheter alors au prix vendeur. On gagne l'ecart
quand on est servi ; on paie le prix qui a file quand on ne l'est pas (selection adverse). Les deux se mesurent sur
les meilleurs prix enregistres en direct (``micro_bbo``), sans rien supposer.

Regle de service PRUDENTE : l'ordre d'achat est servi seulement si le meilleur prix acheteur passe STRICTEMENT sous son
prix (le niveau entier a ete consomme). Cout exprime en points de base du prix milieu au moment de la decision.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DONNEES = Path("runtime") / "research_lab" / "data"
SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "EXECUTION_PASSIVE.json"
FRAIS_AGRESSIF_BPS, FRAIS_PASSIF_BPS = 4.5, 1.5
HORIZONS_S = (60, 300, 3600)
FRAICHEUR_MS = 60_000


def simuler_passif(ts: np.ndarray, bid: np.ndarray, ask: np.ndarray, *, pas_s: int, horizon_s: int) -> dict[str, np.ndarray]:
    """Pour chaque instant de decision (grille de ``pas_s``) et chaque cote : cout agressif immediat et cout de la
    strategie « passif puis agressif a H », en bps du milieu a la decision. Decisions sans cotation fraiche ecartees."""
    agressif, passif, servi = [], [], []
    if ts.size < 2:
        return {"agressif": np.array([]), "passif": np.array([]), "servi": np.array([], dtype=bool)}
    for t0 in range(int(ts[0]) + pas_s * 1000, int(ts[-1]) - horizon_s * 1000, pas_s * 1000):
        i0 = int(np.searchsorted(ts, t0, "right")) - 1
        i1 = int(np.searchsorted(ts, t0 + horizon_s * 1000, "right")) - 1
        if i0 < 0 or i1 <= i0 or t0 - ts[i0] > FRAICHEUR_MS or t0 + horizon_s * 1000 - ts[i1] > FRAICHEUR_MS:
            continue
        b0, a0 = bid[i0], ask[i0]
        milieu = 0.5 * (b0 + a0)
        if not (b0 > 0 and a0 > b0):
            continue
        apres_bid, apres_ask = bid[i0 + 1:i1 + 1], ask[i0 + 1:i1 + 1]
        # achat
        ok = bool(apres_bid.min() < b0)
        agressif.append((a0 - milieu) / milieu * 1e4 + FRAIS_AGRESSIF_BPS)
        passif.append((b0 - milieu) / milieu * 1e4 + FRAIS_PASSIF_BPS if ok
                      else (ask[i1] - milieu) / milieu * 1e4 + FRAIS_AGRESSIF_BPS)
        servi.append(ok)
        # vente
        ok = bool(apres_ask.max() > a0)
        agressif.append((milieu - b0) / milieu * 1e4 + FRAIS_AGRESSIF_BPS)
        passif.append((milieu - a0) / milieu * 1e4 + FRAIS_PASSIF_BPS if ok
                      else (milieu - bid[i1]) / milieu * 1e4 + FRAIS_AGRESSIF_BPS)
        servi.append(ok)
    return {"agressif": np.array(agressif), "passif": np.array(passif), "servi": np.array(servi, dtype=bool)}


def lire_bbo(root: Path, memoire_min_go: float = 1.5) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Meilleurs prix par coin, UNE cotation par seconde (la derniere), en flux : peu de memoire."""
    import psutil

    par_coin: dict[str, dict[int, tuple[int, float, float]]] = {}
    for e in sorted(os.scandir(root / DONNEES), key=lambda e: e.name):
        if not (e.name.startswith("micro_bbo_") and e.name.endswith(".jsonl.gz")):
            continue
        if psutil.virtual_memory().available / 1e9 < memoire_min_go:
            raise SystemExit("memoire insuffisante : lecture arretee, rien n'est ecrit (les collecteurs passent avant)")
        with gzip.open(e.path, "rt", encoding="utf-8") as h:
            for ligne in h:
                if not ligne.strip():
                    continue
                r = json.loads(ligne)
                coin, t, b, a = r.get("coin"), r.get("ts_ex"), r.get("bid"), r.get("ask")
                if not isinstance(coin, str) or not isinstance(t, int) or not isinstance(b, (int, float)) or not isinstance(a, (int, float)):
                    continue
                par_coin.setdefault(coin, {})[t // 1000] = (t, float(b), float(a))
    sortie = {}
    for coin, d in par_coin.items():
        x = np.array(sorted(d.values()))
        if x.shape[0] >= 600:
            sortie[coin] = (x[:, 0].astype(np.int64), x[:, 1], x[:, 2])
    return sortie


def mesurer(root: Path, *, ecrire: bool) -> dict:
    bbo = lire_bbo(root)
    debut, fin = min(int(v[0][0]) for v in bbo.values()), max(int(v[0][-1]) for v in bbo.values())
    sortie = {"coins": len(bbo), "heures": round((fin - debut) / 3.6e6, 1), "horizons": {},
              "frais_bps": {"agressif": FRAIS_AGRESSIF_BPS, "passif": FRAIS_PASSIF_BPS},
              "regle_de_service": "servi si le meilleur prix du meme cote passe strictement au-dela du prix pose",
              "limite": "une seule periode d'enregistrement ; a refaire quand le coffre en aura plusieurs semaines",
              "paper_read_only": True, "real_execution": False}
    for h in HORIZONS_S:
        par_coin, tout = {}, {"agressif": [], "passif": [], "servi": []}
        for coin, (ts, bid, ask) in bbo.items():
            s = simuler_passif(ts, bid, ask, pas_s=300, horizon_s=h)
            if s["agressif"].size >= 50:
                par_coin[coin] = {"n": int(s["agressif"].size), "agressif": float(s["agressif"].mean()),
                                  "passif": float(s["passif"].mean()), "servi": float(s["servi"].mean())}
                for k in tout:
                    tout[k].append(s[k])
        if not par_coin:
            continue
        a, p, sv = (np.concatenate(tout[k]) for k in ("agressif", "passif", "servi"))
        gains = np.array([v["agressif"] - v["passif"] for v in par_coin.values()])
        sortie["horizons"][str(h)] = {
            "decisions": int(a.size), "coins": len(par_coin), "taux_de_service": round(float(sv.mean()), 3),
            "cout_agressif_bps": round(float(a.mean()), 2), "cout_passif_bps": round(float(p.mean()), 2),
            "cout_si_servi_bps": round(float(p[sv].mean()), 2) if sv.any() else None,
            "cout_si_non_servi_bps": round(float(p[~sv].mean()), 2) if (~sv).any() else None,
            "economie_bps": round(float(a.mean() - p.mean()), 2),
            "economie_mediane_par_coin_bps": round(float(np.median(gains)), 2),
            "coins_ou_le_passif_coute_moins": round(float((gains > 0).mean()), 2),
            "erreur_type_economie_bps": round(float((a - p).std(ddof=1) / a.size ** 0.5), 3)}
    sortie["calcule_a"] = time.time()
    if ecrire:
        cible = root / SORTIE
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    return sortie


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sans-ecriture", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(mesurer(Path(a.root), ecrire=not a.sans_ecriture), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
