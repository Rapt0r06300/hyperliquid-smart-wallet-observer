r"""Trois facons de deposer dans les vaults, en marche avant mensuelle (30/11/2026). PAPER, lecture seule.

Idees 44, 47 et 50 du tableau. Meme matrice que ``regle_selection_vaults`` : rendement mensuel de Dietz de chaque vault
(un depot n'est pas un gain), part du leader de 10 % des gains retiree ; chaque mois, la regle ne lit que les mois
ecoules, puis on regarde le mois suivant.

  rotation_hlp       (idee 44) chaque mois : HLP, ou les vaults reguliers (regle de selection) si leur moyenne des 3
                     derniers mois a battu celle de HLP ; compare a HLP seul
  calmes_contre_agites (idee 47) quart des vaults au rendement mensuel le plus REGULIER (ecart type des 6 derniers mois)
                     contre le quart le plus agite
  nouveaux_marches   (idee 50) vaults dont au moins 30 % des jours actifs du mois ecoule portaient sur un coin cote depuis
                     moins de 60 jours, contre les autres vaults actifs (positions des leaders, magasin de barres)

Idee 46 (argent propre du leader) : la part du leader dans son vault n'est PAS enregistree par nos collecteurs (seule sa
commission l'est) -- non mesurable sans ajouter ce champ a la collecte. Declare avant mesure.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import etude_copiabilite as E  # noqa: E402
import facteurs_marche as T  # noqa: E402
import magasin_barres as M  # noqa: E402
import regle_selection_vaults as V  # noqa: E402

from hl_observer.backtesting import copy_vault_persistence as P  # noqa: E402

SORTIE = T.RAPPORTS.parent / "VAULTS_VARIANTES.json"


def resume(x: list[float]) -> dict:
    v = np.array([a for a in x if np.isfinite(a)])
    if v.size < 3:
        return {"mois": int(v.size)}
    t = float(v.mean() / (v.std(ddof=1) / np.sqrt(v.size))) if v.std(ddof=1) > 0 else None
    return {"mois": int(v.size), "net_mensuel_moyen_pct": round(float(v.mean() * 100), 2), "t": round(t, 2) if t is not None else None,
            "mois_gagnants": round(float((v > 0).mean()), 2), "pire_mois_pct": round(float(v.min() * 100), 2),
            "sur_100_usdc_par_mois": round(float(v.mean() * 100), 2)}


def moyenne(suivant: np.ndarray, masque: np.ndarray) -> float:
    x = suivant[masque & np.isfinite(suivant)]
    return float(V.net_de_part(x).mean()) if x.size else float("nan")


def rotation_hlp(matrice: np.ndarray, i_hlp: int, k: int, reguliers: np.ndarray) -> tuple[float, float]:
    """(rendement du mois k de la rotation, rendement de HLP seul). Decision avec les mois < k seulement."""
    hlp_passe = matrice[i_hlp, max(0, k - 3):k]
    reg_passe = [moyenne(matrice[:, j], reguliers) for j in range(max(0, k - 3), k)]
    choisir_reg = (reguliers.any() and np.isfinite(reg_passe).sum() == len(reg_passe) and np.isfinite(hlp_passe).all()
                   and np.nanmean(reg_passe) > np.mean(hlp_passe))
    hlp_k = matrice[i_hlp, k]
    return (moyenne(matrice[:, k], reguliers) if choisir_reg else hlp_k), hlp_k


def calmes_et_agites(matrice: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    passe = matrice[:, max(0, k - 6):k]
    ok = np.isfinite(passe).sum(axis=1) >= 5
    ecart = np.where(ok, np.nanstd(np.where(ok[:, None], passe, 0.0), axis=1, ddof=1), np.nan)
    rang = np.flatnonzero(np.isfinite(ecart))
    calmes, agites = np.zeros(matrice.shape[0], bool), np.zeros(matrice.shape[0], bool)
    if rang.size >= 8:
        ordre = rang[np.argsort(ecart[rang], kind="stable")]
        q = rang.size // 4
        calmes[ordre[:q]], agites[ordre[-q:]] = True, True
    return calmes, agites


def part_nouveaux_marches(root: Path, vaults: list[str], periodes: np.ndarray, period_days: int = 30) -> np.ndarray:
    """Part des jours actifs de chaque vault, pendant chaque periode, passes sur un coin cote depuis moins de 60 jours."""
    import pistes_copie_table_3 as C3

    premier = C3.premier_jour_de_cotation(root)
    z = np.load(root / M.MAGASIN / "positions_leaders.npz", allow_pickle=False)
    rang = {str(v): i for i, v in enumerate(vaults)}
    ligne = np.array([rang.get(str(x), -1) for x in z["vaults"]])[z["v"]]
    age = z["j"] - np.array([premier.get(str(c), 10 ** 9) for c in z["coins"]])[z["c"]]
    periode = z["j"] // period_days
    col = {int(p): j for j, p in enumerate(periodes)}
    total = np.zeros((len(vaults), len(periodes)))
    neufs = np.zeros_like(total)
    for li, p, a in zip(ligne, periode, age):
        j = col.get(int(p))
        if li < 0 or j is None:
            continue
        total[li, j] += 1
        neufs[li, j] += 0 <= a < 60
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(total > 0, neufs / total, np.nan)


def mesurer(root: Path, *, ecrire: bool) -> dict:
    shards, _ = E.select_shards(root, {"vault_portfolio": ""})
    curves = E.fusionner_points(list(E.load_snapshots(shards["vault_portfolio"])))
    config = dataclasses.replace(P.PersistenceConfig(), stale_fraction=0.5)
    vaults, matrice, periodes = P.return_matrix(curves, period_days=30, config=config)
    i_hlp = vaults.index(V.HLP) if V.HLP in vaults else None
    neufs = part_nouveaux_marches(root, vaults, periodes)
    rot, hlp, calmes, agites, avec_neufs, sans_neufs = [], [], [], [], [], []
    for k in range(12, matrice.shape[1]):
        reguliers = np.array([V.passe_la_regle(matrice[i, :k]) for i in range(len(vaults))])
        if i_hlp is not None:
            r, h = rotation_hlp(matrice, i_hlp, k, reguliers)
            rot.append(r)
            hlp.append(h)
        c, a = calmes_et_agites(matrice, k)
        calmes.append(moyenne(matrice[:, k], c))
        agites.append(moyenne(matrice[:, k], a))
        actif = np.isfinite(neufs[:, k - 1])
        avec_neufs.append(moyenne(matrice[:, k], actif & (np.nan_to_num(neufs[:, k - 1]) >= 0.3)))
        sans_neufs.append(moyenne(matrice[:, k], actif & (np.nan_to_num(neufs[:, k - 1]) < 0.3)))
    d = lambda a, b: [x - y for x, y in zip(a, b)]  # noqa: E731
    sortie = {"vaults_avec_courbe": len(vaults), "mois": int(matrice.shape[1]),
              "rotation_hlp": {"rotation": resume(rot), "hlp_seul": resume(hlp), "rotation_moins_hlp": resume(d(rot, hlp))},
              "calmes_contre_agites": {"calmes": resume(calmes), "agites": resume(agites), "calmes_moins_agites": resume(d(calmes, agites))},
              "nouveaux_marches": {"avec": resume(avec_neufs), "sans": resume(sans_neufs), "avec_moins_sans": resume(d(avec_neufs, sans_neufs))},
              "idee_46": "non mesurable : la part du leader dans son vault n'est pas collectee (seule sa commission l'est)",
              "critere_declare": "une regle n'est candidate que si son net mensuel est > 0 avec t >= 3 ET bat sa reference (t >= 2)",
              "paper_read_only": True, "real_execution": False, "calcule_a": time.time()}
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
