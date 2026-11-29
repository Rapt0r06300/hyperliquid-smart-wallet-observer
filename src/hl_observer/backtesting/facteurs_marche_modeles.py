"""Facteurs de marche, vague 2 -- MODELES (28/11/2026). PAPER, hors famille CopyVault, module pur.

Deux constructions plus riches que les signaux simples, aux reglages FIXES A PRIORI (ecrits avant d'avoir vu un seul
resultat de la vague 1) ; elles produisent un score par coin et par jour, juge par le meme simulateur et le meme juge :

1. ``ridge`` -- combinaison apprise des 14 signaux. Chaque semaine, une regression ridge transversale relie les
   rangs des signaux du jour s au rendement REALISE ensuite (de la cloture s + 1 a la cloture s + 1 + horizon). Seules
   les journees dont la cible est entierement connue a la date d'apprentissage entrent dans le calcul (purge).
2. ``acp_ou`` -- arbitrage statistique (Avellaneda et Lee, 2010) : les 3 premieres composantes principales des
   rendements standardises des 60 derniers jours servent de facteurs ; le residu cumule de chaque coin est ajuste par
   un processus d'Ornstein-Uhlenbeck ; le score est l'oppose de son ecart reduit (on achete ce qui est trop bas).
"""
from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from hl_observer.backtesting import facteurs_marche as F

MODELES = ("ridge_h7", "ridge_h1", "acp_ou", "calme_fort")
REGLAGES = {"ridge_fenetre_jours": 365, "ridge_reapprentissage_jours": 7, "ridge_min_jours": 180,
            "ridge_penalite_relative": 0.1, "acp_fenetre_jours": 60, "acp_facteurs": 3, "acp_demi_vie_max_jours": 21,
            "acp_min_coins": 20}
#: cellules de la vague 2 : (modele, rotation en jours) ; le sens est toujours « score haut = long »
CELLULES_MODELES = (("ridge_h7", 7), ("ridge_h1", 1), ("acp_ou", 1), ("acp_ou", 7))


def rangs_centres(score: np.ndarray, eligible: np.ndarray) -> np.ndarray:
    """Rang transversal de chaque coin eligible, ramene dans [-0,5 ; 0,5] ; 0 (neutre) si absent ou non eligible."""
    out = np.zeros_like(score, dtype=float)
    for t in range(score.shape[0]):
        ok = np.flatnonzero(eligible[t] & np.isfinite(score[t]))
        if ok.size >= 2:
            ordre = np.argsort(score[t, ok], kind="stable")
            rang = np.empty(ok.size)
            rang[ordre] = np.arange(ok.size)
            out[t, ok] = rang / (ok.size - 1) - 0.5
    return out


def cible(panel: F.Panel, eligible: np.ndarray, horizon: int, decalage: int) -> np.ndarray:
    """Rendement de la cloture t + decalage a la cloture t + decalage + horizon, centre parmi les eligibles du jour t.
    La ligne t LIT LE FUTUR par construction : elle ne sert qu'a l'apprentissage, une fois ce futur ecoule."""
    n = panel.close.shape[0]
    y = np.full_like(panel.close, np.nan)
    fin = n - decalage - horizon
    if fin > 0:
        y[:fin] = panel.close[decalage + horizon:] / panel.close[decalage:decalage + fin] - 1.0
    y = np.where(eligible, y, np.nan)
    return y - np.nanmean(y, axis=1, keepdims=True) if n else y


def score_ridge(panel: F.Panel, eligible: np.ndarray, scores: Mapping[str, np.ndarray], *, horizon: int,
                decalage: int = 1, reglages: Mapping[str, float] | None = None) -> np.ndarray:
    """Prediction ridge [jours x coins]. Le coefficient utilise au jour t n'a vu que des cibles closes <= t."""
    g = {**REGLAGES, **(reglages or {})}
    x = np.stack([rangs_centres(scores[nom], eligible) for nom in F.SIGNAUX], axis=2)      # [jours, coins, signaux]
    y = cible(panel, eligible, horizon, decalage)
    n_j, _n_c, n_p = x.shape
    gram, moment, compte = np.zeros((n_j + 1, n_p, n_p)), np.zeros((n_j + 1, n_p)), np.zeros(n_j + 1)
    for s in range(n_j):
        ok = np.isfinite(y[s])
        if ok.any():
            xs = x[s, ok]
            gram[s + 1], moment[s + 1], compte[s + 1] = xs.T @ xs, xs.T @ y[s, ok], 1.0
    gram, moment, compte = np.cumsum(gram, axis=0), np.cumsum(moment, axis=0), np.cumsum(compte)
    out = np.full(panel.close.shape, np.nan)
    beta = None
    for t in range(n_j):
        if int(panel.jours[t]) % int(g["ridge_reapprentissage_jours"]) == 0:
            dernier = t - decalage - horizon                # derniere journee dont la cible est close a la cloture t
            premier = max(0, dernier - int(g["ridge_fenetre_jours"]) + 1)
            if dernier >= 0 and compte[dernier + 1] - compte[premier] >= g["ridge_min_jours"]:
                a = gram[dernier + 1] - gram[premier]
                b = moment[dernier + 1] - moment[premier]
                penalite = g["ridge_penalite_relative"] * np.trace(a) / n_p
                beta = np.linalg.solve(a + penalite * np.eye(n_p), b)
        if beta is not None:
            out[t] = np.where(eligible[t], x[t] @ beta, np.nan)
    return out


def score_acp_ou(panel: F.Panel, eligible: np.ndarray, *, reglages: Mapping[str, float] | None = None) -> np.ndarray:
    """Oppose de l'ecart reduit du residu cumule (Avellaneda-Lee). NaN si le retour a la moyenne est trop lent."""
    g = {**REGLAGES, **(reglages or {})}
    f, m = int(g["acp_fenetre_jours"]), int(g["acp_facteurs"])
    r = F.rendements(panel)
    out = np.full(panel.close.shape, np.nan)
    b_max = 0.5 ** (1.0 / g["acp_demi_vie_max_jours"])
    for t in range(f, r.shape[0]):
        bloc = r[t - f + 1:t + 1]
        cols = np.flatnonzero(eligible[t] & np.isfinite(bloc).all(axis=0))
        if cols.size < g["acp_min_coins"]:
            continue
        z = bloc[:, cols]
        ecart = z.std(axis=0, ddof=1)
        if not (ecart > 0).all():
            continue
        z = (z - z.mean(axis=0)) / ecart
        _u, _s, vt = np.linalg.svd(z, full_matrices=False)
        facteurs = z @ vt[:m].T
        charges, *_ = np.linalg.lstsq(facteurs, z, rcond=None)
        cumul = np.cumsum(z - facteurs @ charges, axis=0)
        x0, x1 = cumul[:-1], cumul[1:]
        v0 = x0.var(axis=0, ddof=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            b = ((x0 - x0.mean(axis=0)) * (x1 - x1.mean(axis=0))).sum(axis=0) / (v0 * (f - 2))
            a = x1.mean(axis=0) - b * x0.mean(axis=0)
            bruit = (x1 - a - b * x0).var(axis=0, ddof=1)
            sigma = np.sqrt(bruit / (1.0 - b ** 2))
            s = (cumul[-1] - a / (1.0 - b)) / sigma
        ok = np.isfinite(s) & (b > 0) & (b < b_max) & (sigma > 0)
        out[t, cols[ok]] = -s[ok]
    return out


def score_calme_et_fort(eligible: np.ndarray, scores: Mapping[str, np.ndarray]) -> np.ndarray:
    """Vague 5 : rang(-volatilite 30 j) + rang(proximite du plus haut 60 j). NaN si l'un des deux manque."""
    connu = eligible & np.isfinite(scores["vol_30"]) & np.isfinite(scores["proche_haut_60"])
    somme = rangs_centres(-scores["vol_30"], connu) + rangs_centres(scores["proche_haut_60"], connu)
    return np.where(connu, somme, np.nan)


def scores_modeles(panel: F.Panel, eligible: np.ndarray, scores: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {"calme_fort": score_calme_et_fort(eligible, scores),
            "ridge_h7": score_ridge(panel, eligible, scores, horizon=7),
            "ridge_h1": score_ridge(panel, eligible, scores, horizon=1),
            "acp_ou": score_acp_ou(panel, eligible)}


__all__ = ["CELLULES_MODELES", "MODELES", "REGLAGES", "cible", "rangs_centres", "score_acp_ou", "score_calme_et_fort", "score_ridge",
           "scores_modeles"]
