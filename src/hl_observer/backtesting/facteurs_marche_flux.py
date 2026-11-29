"""Facteurs de marche -- signaux tires des donnees NOUVELLES (29/11/2026) : liquidations et contexte des perps.

PAPER, hors famille CopyVault, module pur. Ces familles ne commencent qu'en 2026 : elles sont explorees sur la seule
fenetre 26/02 -> 27/08/2026 (amendement du verrou du 29/11) ; les trois derniers mois restent fermes. Les fichiers
historiques viennent d'une source EXTERNE (IronFlow) : exploration seulement, jamais une preuve.

Chaque score du jour t n'utilise que des evenements et des releves dates <= fin du jour t.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np
import pandas as pd

from hl_observer.backtesting import facteurs_marche as F

SIGNAUX_NOUVEAUX = ("liq_net_1", "liq_net_3", "liq_tot_1", "doi_1", "doi_7", "prime_1", "doi_x_ret")


def liquidations_par_jour(evenements: Iterable[Mapping[str, Any]], jours: np.ndarray, coins: tuple[str, ...],
                          dernier_jour: int) -> tuple[np.ndarray, np.ndarray]:
    """Notionnel liquide par jour et par coin : (longs liquides, courts liquides). Rien apres ``dernier_jour``."""
    rang = {c: i for i, c in enumerate(coins)}
    j0 = int(jours[0]) if jours.size else 0
    longs, courts = np.zeros((jours.size, len(coins))), np.zeros((jours.size, len(coins)))
    for e in evenements:
        i = rang.get(e.get("coin"))
        ts, montant = e.get("ts_ms"), e.get("notional_usd")
        if i is None or isinstance(ts, bool) or not isinstance(ts, (int, float)) or not isinstance(montant, (int, float)):
            continue
        jour = int(ts) // F.JOUR_MS
        if jour > dernier_jour or not (0 <= jour - j0 < jours.size) or not np.isfinite(montant) or montant <= 0:
            continue
        (longs if str(e.get("side")).lower() == "long" else courts)[jour - j0, i] += float(montant)
    return longs, courts


def contexte_par_jour(releves: Iterable[Mapping[str, Any]], jours: np.ndarray, coins: tuple[str, ...],
                      dernier_jour: int) -> tuple[np.ndarray, np.ndarray]:
    """Par jour et par coin : interet ouvert au DERNIER releve du jour, et prime moyenne du jour (bps). NaN si absent."""
    rang = {c: i for i, c in enumerate(coins)}
    j0 = int(jours[0]) if jours.size else 0
    oi = np.full((jours.size, len(coins)), np.nan)
    dernier_ts = np.zeros((jours.size, len(coins)))
    somme, compte = np.zeros((jours.size, len(coins))), np.zeros((jours.size, len(coins)))
    for r in releves:
        i = rang.get(r.get("coin"))
        ts = r.get("ts_ms")
        if i is None or isinstance(ts, bool) or not isinstance(ts, (int, float)):
            continue
        jour = int(ts) // F.JOUR_MS
        if jour > dernier_jour or not (0 <= jour - j0 < jours.size):
            continue
        k = jour - j0
        valeur = r.get("oi", r.get("open_interest"))             # releve propre ou fichier historique externe
        if isinstance(valeur, (int, float)) and np.isfinite(valeur) and valeur > 0 and ts >= dernier_ts[k, i]:
            oi[k, i], dernier_ts[k, i] = float(valeur), float(ts)
        prime = r.get("premium_bps")
        if prime is None:                                         # fichier externe : prime = mark / oracle - 1
            mark, oracle = r.get("mark"), r.get("oracle")
            if (isinstance(mark, (int, float)) and isinstance(oracle, (int, float)) and oracle > 0
                    and not isinstance(mark, bool)):
                prime = (float(mark) / float(oracle) - 1.0) * 1e4
        if isinstance(prime, (int, float)) and np.isfinite(prime):
            somme[k, i] += float(prime)
            compte[k, i] += 1.0
    with np.errstate(invalid="ignore", divide="ignore"):
        prime_moyenne = np.where(compte > 0, somme / compte, np.nan)
    return oi, prime_moyenne


def signaux_nouveaux(panel: F.Panel, longs: np.ndarray, courts: np.ndarray, oi: np.ndarray,
                     prime: np.ndarray) -> dict[str, np.ndarray]:
    """Scores [jours x coins] connus a la cloture du jour t."""
    volume = pd.DataFrame(panel.volume_usd).rolling(30, min_periods=20).median().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        net = np.where(volume > 0, (longs - courts) / volume, np.nan)
        total = np.where(volume > 0, (longs + courts) / volume, np.nan)
        o = pd.DataFrame(oi)
        doi_1 = (o / o.shift(1) - 1.0).to_numpy()
        doi_7 = (o / o.shift(7) - 1.0).to_numpy()
    ret_1 = F.rendements(panel)
    return {"liq_net_1": net, "liq_net_3": pd.DataFrame(net).rolling(3, min_periods=3).sum().to_numpy(),
            "liq_tot_1": total, "doi_1": doi_1, "doi_7": doi_7, "prime_1": prime, "doi_x_ret": doi_1 * np.sign(ret_1)}


__all__ = ["SIGNAUX_NOUVEAUX", "contexte_par_jour", "liquidations_par_jour", "signaux_nouveaux"]
