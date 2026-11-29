"""Statistiques du moteur de decouverte (27/11/2026) : series journalieres, bootstrap, tests multiples.

Sorties de ``copy_vault_decouverte`` (plafond de 800 lignes par module) ; aucune dependance vers lui : ``config`` est
lu par ses attributs (``bloc_bootstrap_jours``, ``tirages``, ``graine``). Pur, deterministe.

``IndexJours`` (27/11) : sur la table a deux sources (266 000 decisions), chaque cellule refaisait un tri (``np.unique``)
pour grouper par (jour, leader) : 1,5 s par jugement, 80 min pour un banc. Les groupes sont calcules UNE fois par table ;
la serie d'une cellule devient deux ``bincount``. Resultat IDENTIQUE AU BIT a ``serie_journaliere`` : memes valeurs
additionnees dans le meme ordre (lignes dans l'ordre du tableau, groupes dans l'ordre trie des cles).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np


class IndexJours:
    """Groupes (jour, leader) d'une table, calcules une fois ; ``serie`` rend la meme chose que ``serie_journaliere``."""

    def __init__(self, jour: np.ndarray, unite: np.ndarray):
        base = int(unite.max()) + 1 if unite.size else 1
        cles = jour.astype(np.int64) * base + unite.astype(np.int64)
        uniques, self.groupe = np.unique(cles, return_inverse=True)
        self.n_groupes = int(uniques.size)
        self.jours, self.jour_du_groupe = np.unique(uniques // base, return_inverse=True)
        self.n_jours = int(self.jours.size)

    def serie(self, valeurs: np.ndarray, masque: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        m = masque & np.isfinite(valeurs)
        if not m.any():
            return np.array([], dtype=np.int64), np.array([])
        g = self.groupe[m]
        n = np.bincount(g, minlength=self.n_groupes)
        s = np.bincount(g, weights=valeurs[m], minlength=self.n_groupes)
        present = n > 0
        moy = s[present] / n[present]
        jd = self.jour_du_groupe[present]
        nj = np.bincount(jd, minlength=self.n_jours)
        sj = np.bincount(jd, weights=moy, minlength=self.n_jours)
        pj = nj > 0
        return self.jours[pj], sj[pj] / nj[pj]


def serie_journaliere(valeurs: np.ndarray, jour: np.ndarray, unite: np.ndarray, masque: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Moyenne par (jour, leader), puis par jour : un leader hyperactif ne pese pas plus qu'un autre."""
    m = masque & np.isfinite(valeurs)
    if not m.any():
        return np.array([], dtype=np.int64), np.array([])
    j, u, v = jour[m].astype(np.int64), unite[m].astype(np.int64), valeurs[m]
    base = int(unite.max()) + 1 if unite.size else 1
    cles, inv = np.unique(j * base + u, return_inverse=True)
    moy = np.bincount(inv, weights=v) / np.bincount(inv)
    jours, inv2 = np.unique(cles // base, return_inverse=True)
    return jours, np.bincount(inv2, weights=moy) / np.bincount(inv2)


def moyennes_bootstrap(x: np.ndarray, *, bloc: int, tirages: int, graine: int) -> np.ndarray:
    n = x.size
    rng = np.random.default_rng(graine)
    b = max(1, min(int(bloc), n))
    nb = -(-n // b)
    departs = rng.integers(0, n, size=(int(tirages), nb))
    index = (departs[:, :, None] + np.arange(b)[None, None, :]) % n
    return x[index.reshape(int(tirages), -1)[:, :n]].mean(axis=1)


def resumer(x: np.ndarray, config: Any, *, avec_bootstrap: bool = True) -> dict[str, Any]:
    n = int(x.size)
    if n == 0:
        return {"n_jours": 0}
    moyenne = float(x.mean())
    ecart = float(x.std(ddof=1)) if n > 1 else float("nan")
    sortie = {"n_jours": n, "moyenne_bps": moyenne, "ecart_bps": ecart,
              "sharpe_jour": moyenne / ecart if n > 1 and ecart > 0 else float("nan")}
    if n > 3 and ecart > 0:
        z = (x - moyenne) / x.std(ddof=0)
        sortie["asymetrie"], sortie["kurtosis"] = float((z ** 3).mean()), float((z ** 4).mean())
    else:
        sortie["asymetrie"], sortie["kurtosis"] = 0.0, 3.0
    if avec_bootstrap and n >= 4:
        boot = moyennes_bootstrap(x, bloc=config.bloc_bootstrap_jours, tirages=config.tirages, graine=config.graine)
        sortie["ic95"] = [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))]
        sortie["p_un_cote"] = float((boot <= 0).mean())
    return sortie


def benjamini_hochberg(p: Mapping[str, float], q: float) -> set[str]:
    """Ids retenus au taux de fausses decouvertes ``q`` (Benjamini-Hochberg, une seule fois pour toute la famille)."""
    tries = sorted(p.items(), key=lambda kv: (kv[1], kv[0]))
    m, retenus = len(tries), 0
    for k, (_, pv) in enumerate(tries, 1):
        if pv <= q * k / m:
            retenus = k
    return {i for i, _ in tries[:retenus]}


def essais_effectifs_li_ji(series: Sequence[tuple[np.ndarray, np.ndarray]], jours: np.ndarray) -> float | None:
    """Nombre effectif Li–Ji uniquement pour des séries finies observées sur les mêmes jours.

    Des jours manquants ou une série constante rendent la corrélation non mesurable ici; on renvoie alors ``None``
    afin que l'appelant conserve le nombre brut d'essais au lieu d'imputer une valeur ou d'omettre une cellule.
    """
    jours = np.asarray(jours)
    if jours.ndim != 1 or jours.size < 3 or not np.issubdtype(jours.dtype, np.integer) or len(series) < 2:
        return None
    if np.unique(jours).size != jours.size or np.any(np.diff(jours) <= 0):
        return None
    colonnes = []
    for js, xs in series:
        try:
            js, xs = np.asarray(js), np.asarray(xs, dtype=float)
        except (TypeError, ValueError, OverflowError):
            return None
        if (js.ndim != 1 or not np.issubdtype(js.dtype, np.integer) or xs.ndim != 1
                or js.size != jours.size or xs.size != jours.size or not np.array_equal(js, jours)
                or not np.isfinite(xs).all()):
            return None
        ecart = float(np.std(xs))
        if not np.isfinite(ecart) or ecart <= 0.0:
            return None
        colonnes.append(xs)
    try:
        valeurs = np.linalg.eigvalsh(np.corrcoef(np.vstack(colonnes)))
    except np.linalg.LinAlgError:
        return None
    if not np.isfinite(valeurs).all():
        return None
    tol = np.finfo(float).eps * max(1, len(colonnes)) * 16
    if float(valeurs.min()) < -tol:
        return None
    valeurs = np.maximum(valeurs, 0.0)
    effectif = float(np.sum((valeurs >= 1.0) + (valeurs - np.floor(valeurs))))
    return min(float(len(colonnes)), effectif) if np.isfinite(effectif) and effectif > 0.0 else None


def exces_meme_sens(valeurs: np.ndarray, jour: np.ndarray, unite: np.ndarray, cote: np.ndarray,
                    masque: np.ndarray) -> np.ndarray:
    """Net de chaque decision MOINS la moyenne, equilibree par leader, des decisions de meme sens de position le
    meme jour. Retire le regime de marche : une cellule qui n'est que « vendeuse en marche baissier » a un exces
    nul. Mesure d'EVALUATION (elle lit les resultats du jour), jamais un signal. NaN hors du masque."""
    ok = masque & np.isfinite(valeurs)
    sortie = np.full(valeurs.shape, np.nan)
    if not ok.any():
        return sortie
    j0, n_unites = int(jour[ok].min()), int(unite.max()) + 1
    g2 = (jour[ok].astype(np.int64) - j0) * 2 + (cote[ok] > 0)
    u3, inv3 = np.unique(g2 * n_unites + unite[ok].astype(np.int64), return_inverse=True)
    m3 = np.bincount(inv3, weights=valeurs[ok]) / np.bincount(inv3)
    u2, inv2 = np.unique(u3 // n_unites, return_inverse=True)
    m2 = np.bincount(inv2, weights=m3) / np.bincount(inv2)
    sortie[ok] = valeurs[ok] - m2[np.searchsorted(u2, g2)]
    return sortie


__all__ = ["IndexJours", "benjamini_hochberg", "essais_effectifs_li_ji", "exces_meme_sens", "moyennes_bootstrap",
           "resumer", "serie_journaliere"]
