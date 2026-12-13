"""Causal Copy-Vault discovery inputs and feature construction."""
from __future__ import annotations

import bisect
import heapq
import math
from collections import Counter, deque
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from hl_observer.backtesting.copy_vault_event_study import _sans_chevauchement
from hl_observer.backtesting.copy_vault_protocol import PAPER_EQUITY_USD
from hl_observer.fees.hyperliquid_fees import TAKER_PERP_BPS

HEURE_MS, JOUR_MS = 3_600_000, 86_400_000

ACTIONS = ("OPEN", "ADD", "REDUCE", "CLOSE")

DIRECTIONS = ("suivre", "contrer")

@dataclass(frozen=True)
class DecouverteConfig:
    """Parametres declares AVANT la mesure (couts, causalite, populations, statistiques)."""

    # 27/11 soir : horizon 48 h AJOUTE avant tout regard sur ses chiffres (mecanisme : la derive du meilleur predicat,
    # « contre la tendance », grandit de 4 a 24 h alors que le cout par aller-retour est fixe). Ses cellules sont
    # pre-enregistrees et comptees dans le N du DSR comme les autres.
    horizons_h: tuple[int, ...] = (4, 12, 24, 48)
    causal_features_version: str = "copy-vault-causal-features.v3"
    gap_ms: int = 300_000
    min_decision_usd: float = 1_000.0
    reaction_ms: int = 60_000
    retard_observation_ms: int = 60_000          # backfill : instant d'observation SUPPOSE (fill + 60 s)
    taker_bps: float = TAKER_PERP_BPS
    demi_ecart_defaut_bps: float = 8.0           # coin sans ecart mesure : valeur PRUDENTE declaree, jamais zero
    glissement_bps: float = 1.0
    bande_tendance_neutre_bps: float = 0.0       # bande predeclaree; zero signifie mouvement exactement stable
    couverture_funding_min: float = 0.9
    fenetre_consensus_ms: int = 4 * HEURE_MS
    historique_min: int = 10
    historique_a_priori: float = 20.0
    taille_min_historique: int = 20
    embargo_ms: int = JOUR_MS
    blocs_pbo: int = 8
    bloc_bootstrap_jours: int = 2
    tirages: int = 2000
    graine: int = 20_261_127
    max_geles: int = 5
    max_surveillance: int = 5
    capital_usd: float = PAPER_EQUITY_USD

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

def temps_disponibilite_ms(out: pd.DataFrame, config: DecouverteConfig | None = None) -> np.ndarray:
    """Borne basse causale de disponibilite; jamais avant le dernier fill ni sa reception connue."""
    config = config or DecouverteConfig()
    t0 = out["t0"].to_numpy(dtype=np.int64) if len(out) else np.array([], dtype=np.int64)
    dernier = out["t_last"].to_numpy(dtype=np.int64) if "t_last" in out.columns else t0
    base = np.maximum(t0, dernier)
    limite_int64 = np.iinfo(np.int64).max
    if "obs" in out.columns:
        observation = pd.to_numeric(out["obs"], errors="coerce").to_numpy(dtype=float)
        observation_valide = (np.isfinite(observation) & (observation > 0)
                              & (observation >= base) & (observation == np.floor(observation))
                              & (observation <= limite_int64))
        observation_ms = np.where(observation_valide, observation, -1).astype(np.int64)
    else:
        observation_ms = np.full(base.shape, -1, dtype=np.int64)
    minimum = np.maximum(base, observation_ms)
    gap_ms = max(0, int(config.gap_ms))
    delay_ms = max(0, int(config.retard_observation_ms))
    deadline = base + gap_ms
    if "aggregation_closed_at_ms" in out.columns:
        cloture = pd.to_numeric(out["aggregation_closed_at_ms"], errors="coerce").to_numpy(dtype=float)
        cloture_valide = (np.isfinite(cloture) & (cloture > 0) & (cloture >= minimum) & (cloture >= deadline)
                          & (cloture == np.floor(cloture)) & (cloture <= limite_int64))
        cloture_ms = np.where(cloture_valide, cloture, -1).astype(np.int64)
        minimum = np.where(cloture_valide, np.maximum(minimum, cloture_ms),
                           np.maximum(minimum, deadline + delay_ms))
    else:
        minimum = np.maximum(minimum, deadline + delay_ms)
    fallback = minimum
    if "t_available" in out.columns:
        disponible = pd.to_numeric(out["t_available"], errors="coerce").to_numpy(dtype=float)
        valide = (np.isfinite(disponible) & (disponible >= minimum)
                  & (disponible == np.floor(disponible)) & (disponible <= limite_int64))
        return np.where(valide, disponible, fallback).astype(np.int64)
    return fallback

def masque_observation_directe(out: pd.DataFrame, config: DecouverteConfig | None = None) -> np.ndarray:
    """Preuve directe seulement si réception et clôture de l'agrégat sont observées."""
    if (not len(out) or "observe_en_direct" not in out.columns or "obs" not in out.columns
            or "t_available" not in out.columns or "aggregation_closed_at_ms" not in out.columns):
        return np.zeros(len(out), dtype=bool)
    declare = out["observe_en_direct"].map(
        lambda value: isinstance(value, (bool, np.bool_)) and bool(value)
    ).to_numpy(dtype=bool)
    obs_raw = pd.to_numeric(out["obs"], errors="coerce").to_numpy(dtype=float)
    available_raw = pd.to_numeric(out["t_available"], errors="coerce").to_numpy(dtype=float)
    closure_raw = pd.to_numeric(out["aggregation_closed_at_ms"], errors="coerce").to_numpy(dtype=float)
    limite_int64 = np.iinfo(np.int64).max
    timestamps_valides = (np.isfinite(obs_raw) & (obs_raw > 0) & (obs_raw == np.floor(obs_raw))
                          & (obs_raw <= limite_int64) & np.isfinite(available_raw)
                          & (available_raw == np.floor(available_raw)) & (available_raw <= limite_int64)
                          & np.isfinite(closure_raw) & (closure_raw > 0)
                          & (closure_raw == np.floor(closure_raw)) & (closure_raw <= limite_int64))
    obs = np.where(timestamps_valides, obs_raw, -1).astype(np.int64)
    available_explicit = np.where(timestamps_valides, available_raw, -1).astype(np.int64)
    closure = np.where(timestamps_valides, closure_raw, -1).astype(np.int64)
    t0 = out["t0"].to_numpy(dtype=np.int64)
    t_last = (pd.to_numeric(out["t_last"], errors="coerce").fillna(-1).to_numpy(dtype=np.int64)
              if "t_last" in out.columns else t0)
    disponible = temps_disponibilite_ms(out, config)
    delai_groupe = max(0, int((config or DecouverteConfig()).gap_ms))
    return (declare & timestamps_valides & (obs >= t_last) & (closure >= obs)
            & (closure >= t_last + delai_groupe)
            & (available_explicit == closure) & (disponible == closure))

def _funding_cumule(
    funding: Mapping[tuple[str, int], float], coins: Iterable[str]
) -> tuple[dict[str, tuple[int, np.ndarray, np.ndarray]], int]:
    """Par coin : (premiere heure, somme cumulee des taux, nombre cumule d'heures connues) -> somme sur une plage en O(1)."""
    par_coin: dict[str, dict[int, float]] = {}
    voulus = set(coins)
    invalides = 0
    for cle, taux in funding.items():
        if not isinstance(cle, tuple) or len(cle) != 2:
            invalides += 1
            continue
        coin, heure = cle
        if not isinstance(coin, str) or coin not in voulus:
            continue
        if isinstance(heure, (bool, np.bool_)) or not isinstance(heure, (int, np.integer)):
            invalides += 1
            continue
        if isinstance(taux, (bool, np.bool_)) or not isinstance(taux, (int, float, np.integer, np.floating)):
            invalides += 1
            continue
        valeur = float(taux)
        if not math.isfinite(valeur):
            invalides += 1
            continue
        par_coin.setdefault(coin, {})[int(heure)] = valeur
    sortie = {}
    for coin, heures in par_coin.items():
        h0, h1 = min(heures), max(heures)
        valeurs = np.zeros(h1 - h0 + 1)
        connues = np.zeros(h1 - h0 + 1)
        for h, f in heures.items():
            valeurs[h - h0], connues[h - h0] = f, 1.0
        sortie[coin] = (h0, np.concatenate([[0.0], np.cumsum(valeurs)]), np.concatenate([[0.0], np.cumsum(connues)]))
    return sortie, invalides

def _somme_funding(cumul, coin: str, debut_h: np.ndarray, fin_h: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Somme des taux des heures [debut_h, fin_h] et part des heures connues."""
    if coin not in cumul:
        return np.full(debut_h.shape, np.nan), np.zeros(debut_h.shape)
    h0, cs, cn = cumul[coin]
    n = cs.size - 1
    a = np.clip(debut_h - h0, 0, n)
    b = np.clip(fin_h - h0 + 1, 0, n)
    somme = cs[b] - cs[a]
    connues = cn[b] - cn[a]
    total = (fin_h - debut_h + 1).astype(float)
    return somme, np.where(total > 0, connues / total, 0.0)


def _prix_entree_apres_cible(panel: Any, cible: np.ndarray, colonne: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Retient le premier close présent à/après la cible; une bougie manquante ne devient pas un prix frais."""
    if getattr(panel, "provenance", None) != "HYPERLIQUID_CANDLE_CLOSE_RETROSPECTIVE":
        return cible.copy(), panel.at(cible, colonne)
    temps = np.asarray(panel.ts, dtype=np.int64)
    prix = np.asarray(panel.px, dtype=float)
    entree = np.full(cible.shape, -1, dtype=np.int64)
    valeur = np.full(cible.shape, np.nan, dtype=float)
    for c in np.unique(colonne):
        selection = np.flatnonzero(colonne == c)
        idx = np.searchsorted(temps, cible[selection], side="left")
        while idx.size:
            dans_panel = idx < len(temps)
            if not np.any(dans_panel):
                break
            valide = np.zeros(idx.shape, dtype=bool)
            valide[dans_panel] = np.isfinite(prix[idx[dans_panel], c]) & (prix[idx[dans_panel], c] > 0.0)
            a_avancer = dans_panel & ~valide
            if not np.any(a_avancer):
                break
            idx[a_avancer] += 1
        trouve = idx < len(temps)
        lignes = selection[trouve]
        idx_ok = idx[trouve]
        entree[lignes] = temps[idx_ok]
        valeur[lignes] = prix[idx_ok, c]
    return entree, valeur


def _prix_sortie_au_temps(panel: Any, cible: np.ndarray, colonne: np.ndarray) -> np.ndarray:
    """Une sortie sur bougies exige le close cible; n'utilise pas silencieusement le close précédent."""
    if getattr(panel, "provenance", None) != "HYPERLIQUID_CANDLE_CLOSE_RETROSPECTIVE":
        return panel.at(cible, colonne)
    temps = np.asarray(panel.ts, dtype=np.int64)
    prix = np.asarray(panel.px, dtype=float)
    idx = np.searchsorted(temps, cible, side="left")
    exact = np.zeros(cible.shape, dtype=bool)
    dans_panel = idx < len(temps)
    if np.any(dans_panel):
        exact[dans_panel] = temps[idx[dans_panel]] == cible[dans_panel]
    resultat = np.full(cible.shape, np.nan, dtype=float)
    positions = np.flatnonzero(exact)
    if positions.size:
        resultat[positions] = prix[idx[positions], colonne[positions]]
    resultat[~np.isfinite(resultat) | (resultat <= 0.0)] = np.nan
    return resultat

def enrichir(dec: pd.DataFrame, panel: Any, *, bar_ms: int, funding: Mapping[tuple[str, int], float],
             demi_ecarts: Mapping[str, float], config: DecouverteConfig | None = None) -> tuple[pd.DataFrame, dict[str, int]]:
    """Prix d'entree et de sortie, couts, funding porte, et les predicats -- tous lus AVANT l'entree.

    Le predicat de tendance est pris au temps de disponibilite du signal. L'entree attend le premier close present
    apres la reaction; une sortie sur bougies sans close exact reste non mesurable, sans reemploi d'un close stale.
    Pour le backfill sans observation reelle, le delai suppose part du dernier fill, pas du premier."""
    config = config or DecouverteConfig()
    rejets: Counter[str] = Counter()
    out = dec.copy()
    if not len(out):
        return out, {}
    colonne = out["coin"].map(lambda c: -1 if panel.column(c) is None else panel.column(c)).to_numpy()
    rejets["coin_sans_prix"] = int((colonne < 0).sum())
    out = out.loc[colonne >= 0].reset_index(drop=True)
    colonne = colonne[colonne >= 0].astype(np.int64)
    if not len(out):
        return out, dict(rejets)
    signe = out["signe"].to_numpy(dtype=float)
    disponible = temps_disponibilite_ms(out, config)
    out["t_available"] = disponible
    if "observe_en_direct" not in out.columns:
        out["observe_en_direct"] = False
    out["observe_en_direct"] = out["observe_en_direct"].map(
        lambda value: bool(value) if isinstance(value, (bool, np.bool_)) else False
    )
    entree_cible = -(-(disponible + config.reaction_ms) // bar_ms) * bar_ms
    entree, p0 = _prix_entree_apres_cible(panel, entree_cible, colonne)
    p_avant = panel.at(entree - 24 * HEURE_MS, colonne)
    p_signal = panel.at(disponible, colonne)
    p_signal_avant = panel.at(disponible - 24 * HEURE_MS, colonne)
    out["entree"] = entree
    out["entree_cible"] = entree_cible
    out["jour"] = entree // JOUR_MS
    with np.errstate(invalid="ignore", divide="ignore"):
        mouvement_entree = (p0 / p_avant - 1.0) * 1e4
        mouvement_signal = (p_signal / p_signal_avant - 1.0) * 1e4
    out["mouvement_24h_bps"] = mouvement_signal
    out["mouvement_24h_entree_bps"] = mouvement_entree
    bande = config.bande_tendance_neutre_bps
    bande_valide = (not isinstance(bande, (bool, np.bool_))
                    and isinstance(bande, (int, float, np.integer, np.floating))
                    and math.isfinite(float(bande)) and float(bande) >= 0.0)
    mouvement_signe = np.where(np.isin(signe, (-1.0, 1.0)), signe * mouvement_signal, np.nan)
    if bande_valide:
        tendance = np.where(~np.isfinite(mouvement_signe), "inconnue",
                            np.where(mouvement_signe > float(bande), "avec",
                                     np.where(mouvement_signe < -float(bande), "contre", "stable")))
    else:
        tendance = np.full(len(out), "inconnue", dtype=object)
        rejets["configuration_bande_tendance_invalide"] += len(out)
    out["tendance"] = tendance
    rejets["tendance_stable"] = int(np.count_nonzero(tendance == "stable"))
    rejets["tendance_inconnue"] = int(np.count_nonzero(tendance == "inconnue"))

    def valeur_cout(value: Any) -> float | None:
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
            return None
        parsed = float(value)
        return parsed if math.isfinite(parsed) and parsed >= 0.0 else None

    spread = np.full(len(out), np.nan, dtype=float)
    spread_statut = np.empty(len(out), dtype=object)
    for i, coin in enumerate(out["coin"].to_numpy()):
        fourni = demi_ecarts.get(coin)
        parsed = valeur_cout(fourni)
        if parsed is not None:
            spread[i] = parsed
            spread_statut[i] = "mesure_fournie_non_horodatee"
        else:
            defaut = valeur_cout(config.demi_ecart_defaut_bps)
            if defaut is not None:
                spread[i] = defaut
                spread_statut[i] = ("defaut_declare_mesure_invalide" if coin in demi_ecarts
                                    else "defaut_declare_absence_mesure")
            else:
                spread_statut[i] = "inconnu_defaut_cout_invalide"
    out["ecart_mesure"] = spread_statut == "mesure_fournie_non_horodatee"
    out["demi_ecart_statut"] = spread_statut
    rejets["demi_ecart_absent_defaut"] = int(np.count_nonzero(spread_statut == "defaut_declare_absence_mesure"))
    rejets["demi_ecart_invalide_defaut"] = int(np.count_nonzero(spread_statut == "defaut_declare_mesure_invalide"))
    composantes_valides = all(valeur_cout(v) is not None for v in (config.taker_bps, config.glissement_bps))
    cout = np.full(len(out), np.nan, dtype=float)
    if composantes_valides:
        with np.errstate(over="ignore", invalid="ignore"):
            cout = 2.0 * (float(config.taker_bps) + spread + float(config.glissement_bps))
        cout[~np.isfinite(cout)] = np.nan
        out["cout_statut"] = np.where(np.isfinite(cout), spread_statut, "inconnu_composante_cout_invalide")
    else:
        out["cout_statut"] = "inconnu_composante_cout_invalide"
        rejets["configuration_cout_invalide"] += len(out)
    rejets["cout_inconnu"] = int(np.count_nonzero(~np.isfinite(cout)))
    out["cout_bps"] = cout
    cumul, funding_invalides = _funding_cumule(funding, out["coin"].unique())
    rejets["funding_taux_ou_heure_invalide"] = funding_invalides
    heure_entree = entree // HEURE_MS
    coins = out["coin"].to_numpy()
    taux_avant = np.full(len(out), np.nan)
    couverture_avant = np.zeros(len(out), dtype=float)
    for coin in np.unique(coins):
        m = coins == coin
        s, part = _somme_funding(cumul, coin, heure_entree[m] - 1, heure_entree[m] - 1)
        taux_avant[m] = np.where(part == 1.0, s, np.nan)
        couverture_avant[m] = part
    out["funding_heure_pre_entree"] = heure_entree - 1
    out["funding_taux_pre_entree"] = taux_avant
    out["funding_couverture_pre_entree"] = couverture_avant
    out["funding_statut_pre_entree"] = np.where(couverture_avant == 1.0, "observe", "absent")
    out["funding"] = np.where(couverture_avant != 1.0, "inconnu",
                              np.where(taux_avant == 0.0, "neutre",
                                       np.where(signe * taux_avant < 0, "recoit", "paie")))
    croise = out["crossed"].to_numpy(dtype=float) if "crossed" in out.columns else np.full(len(out), np.nan)
    out["agressif"] = np.where(np.isnan(croise), "inconnu", np.where(croise > 0.5, "oui", "non"))
    heure_utc = (disponible // HEURE_MS) % 24
    out["session"] = np.where(heure_utc < 8, "asie", np.where(heure_utc < 14, "europe", "us"))
    for h in config.horizons_h:
        p1 = _prix_sortie_au_temps(panel, entree + h * HEURE_MS, colonne)
        with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
            brut = signe * (p1 / p0 - 1.0) * 1e4
        brut[~np.isfinite(brut)] = np.nan
        porte = np.full(len(out), np.nan)
        part_horizon = np.zeros(len(out), dtype=float)
        cumul_observe = np.full(len(out), np.nan, dtype=float)
        for coin in np.unique(coins):
            m = coins == coin
            s, part = _somme_funding(cumul, coin, heure_entree[m] + 1, heure_entree[m] + h)
            part_horizon[m] = part
            porte[m] = np.where(part == 1.0, s, np.nan)
            cumul_observe[m] = np.where(part > 0.0, s * 1e4, np.nan)
        funding_bps = signe * porte * 1e4                        # coût observé complet; aucun trou n'est extrapole
        out[f"funding_cumule_observe_bps_{h}h"] = cumul_observe
        out[f"funding_couverture_{h}h"] = part_horizon
        out[f"funding_statut_{h}h"] = np.where(part_horizon == 1.0, "complet",
                                               np.where(part_horizon > 0.0, "partiel_non_impute", "absent"))
        seuil = config.couverture_funding_min
        seuil_valide = (not isinstance(seuil, (bool, np.bool_))
                        and isinstance(seuil, (int, float, np.integer, np.floating))
                        and math.isfinite(float(seuil)) and 0.0 < float(seuil) <= 1.0)
        out[f"funding_seuil_diagnostic_atteint_{h}h"] = (part_horizon >= float(seuil)) if seuil_valide else False
        if not seuil_valide:
            rejets["configuration_seuil_funding_invalide"] += len(out)
        out[f"brut_{h}h"] = brut
        with np.errstate(invalid="ignore", over="ignore"):
            net_suivre = brut - cout - funding_bps
            net_contrer = -brut - cout + funding_bps
        net_suivre[~np.isfinite(net_suivre)] = np.nan
        net_contrer[~np.isfinite(net_contrer)] = np.nan
        out[f"net_suivre_{h}h"] = net_suivre
        out[f"net_contrer_{h}h"] = net_contrer
        rejets[f"net_inconnu_{h}h"] = int((~np.isfinite(net_suivre)).sum())
    # une seule position par (leader, coin, sens) : une decision prise pendant qu'une copie est tenue est ignoree
    groupe = pd.factorize(pd.MultiIndex.from_frame(out[["unit", "coin", "signe"]]))[0]
    for h in config.horizons_h:
        # L'occupation dépend de l'entrée réellement admise, pas de la disponibilité future
        # du prix de sortie, du funding ou du PnL. Une sortie inconnue reste donc bloquante
        # jusqu'à l'horizon; une entrée sans prix ne réserve aucune place.
        entree_admise = np.isfinite(p0) & (p0 > 0.0) & (entree >= 0)
        garde = np.zeros(len(out), dtype=bool)
        idx = np.flatnonzero(entree_admise)
        garde[idx] = _sans_chevauchement(entree[idx], groupe[idx], h * HEURE_MS)
        retire = entree_admise & ~garde
        rejets[f"chevauchement_{h}h"] = int(retire.sum())
        for d in DIRECTIONS:
            col = out[f"net_{d}_{h}h"].to_numpy(dtype=float).copy()
            col[retire] = np.nan
            out[f"net_{d}_{h}h"] = col
    _predicats_causaux(out, config)
    return out, dict(rejets)

def _predicats_causaux(out: pd.DataFrame, config: DecouverteConfig) -> None:
    """Taille, consensus, opposition, historique : chacun ne lit que des decisions ANTERIEURES (en place)."""
    n = len(out)
    t_disponible = temps_disponibilite_ms(out, config)
    unit = out["unit"].to_numpy()
    coin = out["coin"].to_numpy()
    signe = out["signe"].to_numpy(dtype=np.int64)
    notional = out["notional"].to_numpy(dtype=float)
    ordre = np.lexsort((np.arange(n), t_disponible))
    # taille : centile parmi les decisions PRECEDENTES du meme leader
    taille = np.full(n, "inconnue", dtype=object)
    vues: dict[str, list[float]] = {}
    pos = 0
    while pos < n:
        fin = pos + 1
        while fin < n and t_disponible[ordre[fin]] == t_disponible[ordre[pos]]:
            fin += 1
        groupe = ordre[pos:fin]
        for i in groupe:
            prec = vues.setdefault(unit[i], [])
            if len(prec) >= config.taille_min_historique:
                taille[i] = "grosse" if bisect.bisect_left(prec, notional[i]) / len(prec) >= 0.8 else "normale"
        for i in groupe:
            bisect.insort(vues[unit[i]], notional[i])
        pos = fin
    out["taille"] = taille
    # Consensus/opposition : decision deja disponible, jamais horodatee au premier fill de l'agregat.
    consensus = np.full(n, "seul", dtype=object)
    opposition = np.full(n, "non", dtype=object)
    for c in np.unique(coin):
        idx = np.flatnonzero(coin == c)
        idx = idx[np.lexsort((idx, t_disponible[idx]))]
        fenetre: deque[int] = deque()
        compte = {1: Counter(), -1: Counter()}
        k = 0
        while k < idx.size:
            groupe = [idx[k]]
            while k + len(groupe) < idx.size and t_disponible[idx[k + len(groupe)]] == t_disponible[idx[k]]:
                groupe.append(idx[k + len(groupe)])
            debut = t_disponible[idx[k]] - config.fenetre_consensus_ms
            while fenetre and t_disponible[fenetre[0]] < debut:
                j = fenetre.popleft()
                compte[signe[j]][unit[j]] -= 1
                if compte[signe[j]][unit[j]] <= 0:
                    del compte[signe[j]][unit[j]]
            for i in groupe:
                memes = len(compte[signe[i]]) - (1 if unit[i] in compte[signe[i]] else 0)
                contraires = len(compte[-signe[i]]) - (1 if unit[i] in compte[-signe[i]] else 0)
                consensus[i] = "accompagne" if memes > 0 else "seul"
                opposition[i] = "oui" if contraires > 0 else "non"
            for i in groupe:
                fenetre.append(i)
                compte[signe[i]][unit[i]] += 1
            k += len(groupe)
    out["consensus"] = consensus
    out["opposition"] = opposition
    # historique : net (suivre) des decisions DENOUEES du meme leader avant cette entree, par horizon
    entree = out["entree"].to_numpy(dtype=np.int64)
    for h in config.horizons_h:
        net = out[f"net_suivre_{h}h"].to_numpy(dtype=float)
        hist = np.full(n, "inconnu", dtype=object)
        ordre_e = np.lexsort((np.arange(n), entree))
        attente: dict[str, list[tuple[int, float]]] = {}
        resolu: dict[str, list[float]] = {}
        for i in ordre_e:
            tas = attente.setdefault(unit[i], [])
            acc = resolu.setdefault(unit[i], [0.0, 0.0])
            while tas and tas[0][0] <= entree[i]:
                _, v = heapq.heappop(tas)
                acc[0] += v
                acc[1] += 1.0
            if acc[1] >= config.historique_min:
                hist[i] = "gagnant" if acc[0] / (acc[1] + config.historique_a_priori) > 0 else "perdant"
            if math.isfinite(net[i]):
                heapq.heappush(tas, (int(entree[i] + h * HEURE_MS), float(net[i])))
        out[f"historique_{h}h"] = hist
