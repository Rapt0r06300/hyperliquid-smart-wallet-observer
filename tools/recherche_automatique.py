r"""Recherche automatique de signaux sur le magasin, avec garde-fous (« Labo » 49, 30/11/2026). PAPER, lecture seule.

Procedure DECLAREE AVANT de tourner (registre ``DECLARATION_RECHERCHE_AUTOMATIQUE``), jamais modifiee apres coup :
  1. huit signaux horaires par coin, connus a la fin de l'heure t (etats ``asset_ctx`` de nos releves) ;
  2. cible : rendement du prix de marque de la fin de l'heure t a la fin de l'heure t+4 ;
  3. chaque heure, correlation de rang entre signal et cible sur les coins (au moins 20) ; moyenne par jour ;
  4. CHOIX sur les deux premiers tiers des jours seulement : |t| >= 3 ;
  5. TEST unique des choisis sur le dernier tiers : meme signe et t >= 2 -> « candidat a une etude complete ».
Une correlation n'est pas un gain : frais et ecarts du carnet ne sont pas comptes ici. Un candidat doit ensuite passer
une etude declaree, aux couts reels, comme toutes les pistes.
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

import magasin_barres as M  # noqa: E402

SORTIE = Path("runtime") / "reports" / "copy_vault_quant_lab" / "facteurs_marche" / "RECHERCHE_AUTOMATIQUE.json"
HORIZON_H, MIN_COINS = 4, 20


def signaux(d):
    """``d`` : etats horaires (coin, periode, mark, oi, funding, premium_bps, impact_bid, impact_ask, vol24h). Ajoute les
    huit signaux et la cible, coin par coin, sans jamais regarder apres l'heure t pour un signal."""
    d = d.sort_values(["coin", "periode"]).copy()
    g = d.groupby("coin", sort=False)
    suiv = lambda col, k: g[col].shift(-k).where(g["periode"].shift(-k) == d["periode"] + k)          # noqa: E731
    prec = lambda col, k: g[col].shift(k).where(g["periode"].shift(k) == d["periode"] - k)             # noqa: E731
    d["cible"] = np.log(suiv("mark", HORIZON_H) / d["mark"])
    d["s_prime"] = d["premium_bps"]
    d["s_funding"] = d["funding"]
    d["s_oi_1h"] = np.log(d["oi"] / prec("oi", 1))
    d["s_oi_24h"] = np.log(d["oi"] / prec("oi", 24))
    d["s_retour_1h"] = np.log(d["mark"] / prec("mark", 1))
    d["s_retour_24h"] = np.log(d["mark"] / prec("mark", 24))
    d["s_ecart_impact"] = (d["impact_ask"] - d["impact_bid"]) / d["mark"] * 1e4
    moyenne_vol = g["vol24h"].transform(lambda s: s.rolling(7 * 24, min_periods=72).mean().shift(1))
    d["s_surprise_volume"] = d["vol24h"] / moyenne_vol
    return d


NOMS = ("s_prime", "s_funding", "s_oi_1h", "s_oi_24h", "s_retour_1h", "s_retour_24h", "s_ecart_impact", "s_surprise_volume")


def ic_par_jour(d, nom: str) -> dict[int, float]:
    """Correlation de rang par heure (au moins ``MIN_COINS`` coins), moyennee par jour."""
    x = d[["periode", nom, "cible"]].replace([np.inf, -np.inf], np.nan).dropna()
    par_heure = {}
    for h, g in x.groupby("periode"):
        if len(g) >= MIN_COINS and g[nom].nunique() > 1:
            par_heure[int(h)] = float(g[nom].rank().corr(g["cible"].rank()))
    jours: dict[int, list[float]] = {}
    for h, v in par_heure.items():
        if np.isfinite(v):
            jours.setdefault(h // 24, []).append(v)
    return {j: float(np.mean(v)) for j, v in jours.items()}


def t_de(valeurs: list[float]) -> tuple[float | None, float | None]:
    v = np.array(valeurs, dtype=float)
    if v.size < 3 or v.std(ddof=1) == 0:
        return (float(v.mean()) if v.size else None), None
    return float(v.mean()), float(v.mean() / (v.std(ddof=1) / np.sqrt(v.size)))


def procedure(d) -> dict:
    d = signaux(d)
    ics = {n: ic_par_jour(d, n) for n in NOMS}
    jours = sorted({j for v in ics.values() for j in v})
    if len(jours) < 9:
        return {"jours": len(jours), "verdict": "TROP_COURT"}
    coupe = jours[int(len(jours) * 2 / 3)]
    lignes = {}
    for n, v in ics.items():
        m_a, t_a = t_de([x for j, x in v.items() if j < coupe])
        m_b, t_b = t_de([x for j, x in v.items() if j >= coupe])
        choisi = t_a is not None and abs(t_a) >= 3.0
        candidat = bool(choisi and t_b is not None and np.sign(t_b) == np.sign(t_a) and abs(t_b) >= 2.0)
        lignes[n] = {"ic_choix": None if m_a is None else round(m_a, 4), "t_choix": None if t_a is None else round(t_a, 2),
                     "choisi": choisi, "ic_test": None if m_b is None else round(m_b, 4), "t_test": None if t_b is None else round(t_b, 2),
                     "candidat": candidat}
    return {"jours": len(jours), "jours_de_choix": sum(1 for j in jours if j < coupe), "jours_de_test": sum(1 for j in jours if j >= coupe),
            "signaux": lignes, "candidats": [n for n, x in lignes.items() if x["candidat"]]}


def mesurer(root: Path, *, ecrire: bool) -> dict:
    import budget_memoire as BM

    with BM.budget(3.0) as surveillance:
        d = M.charger_etats(root, "asset_ctx", 60)
        surveillance.controle()
        d = d[~d["coin"].str.contains(":")]
        sortie = procedure(d)
    sortie.update({"memoire": surveillance.bilan(), "cible": f"rendement du prix de marque sur {HORIZON_H} h",
                   "prudence": "une correlation n'est pas un gain : aucun cout compte ; un candidat doit passer une etude declaree aux couts reels",
                   "paper_read_only": True, "real_execution": False, "calcule_a": time.time()})
    if ecrire:
        (root / SORTIE).write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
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
