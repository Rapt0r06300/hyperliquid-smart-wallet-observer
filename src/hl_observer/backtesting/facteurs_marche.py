"""Facteurs de marche -- recherche PAPER, HORS famille CopyVault (28/11/2026). Jamais branche au moteur.

Strategies transversales (long/short neutre en dollars) sur les perps Hyperliquid, a partir des bougies JOURNALIERES
du coffre : des annees de recul, la ou la copie n'a que 18 jours de preuve. Module PUR : aucune lecture de fichier,
aucun reseau, aucun ordre, aucune cle. Il ne modifie ni ``CANONICAL_FAMILIES`` ni le planificateur.

PROTOCOLE (gele par l'outil AVANT toute mesure de rendement, voir ``Protocole``) :
- univers A DATE : anciennete, volume median glissant, funding mesurable -- uniquement avec des donnees <= t ;
- signal calcule a la cloture du jour t ; execution a la cloture du jour t + 1, jamais dans la bougie du signal
  (une execution a la meme cloture fabrique de faux gains de retour a la moyenne par rebond de fourchette) ;
- cout par cote = frais taker + demi-ecart PAR DEFAUT + glissement, applique a la rotation du portefeuille ;
- funding porte et signe ; funding absent = jour NON MESURABLE, jamais zero ;
- 100 USDC, levier 1 : 5 positions longues et 5 courtes de 10 USDC (minimum d'ordre respecte) ;
- TRAIN / VALIDATION / OOS VERROUILLE par dates ; un seul elu ouvre l'OOS, une seule fois.

Le juge n'est PAS reecrit : ``deflated_sharpe`` (DSR), ``pbo_cscv`` (PBO), ``resumer`` et ``benjamini_hochberg``.
S'y ajoute un test PLACEBO du maximum (``placebo_max``) : un candidat doit passer les CINQ portes -- DSR, PBO,
Benjamini-Hochberg, placebo, et un net positif en TRAIN comme en VALIDATION.

LIMITES DECLAREES : (1) SURVIVANT -- seuls les coins encore listes ont des bougies : cela flatte le retour a la
moyenne et penalise le momentum ; (2) bougies de backfill REST, non enregistrees en direct par Alina : exploration et
OOS historique, la preuve finale reste le suivi PAPER a venir ; (3) le demi-ecart n'est mesure que sur les carnets
recents : la valeur par defaut (prudente) sert pour toutes les dates ; (4) le portage a deja ete regarde par l'etude
du 26/11 (``portage_couvert``) : les signaux ``carry_*`` ne sont pas vierges ; (5) les poids ne sont pas reequilibres
entre deux rotations (ordres sous le minimum).
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from scipy.stats import rankdata

from hl_observer.backtesting.copy_vault_decouverte_stats import benjamini_hochberg, moyennes_bootstrap, resumer
from hl_observer.backtesting.robustesse_selection import pbo_cscv
from hl_observer.research.deflated_sharpe import deflated_sharpe

SCHEMA = "hypersmart.facteurs_marche.v1"
FAMILLE = "facteurs_marche_hors_copy_vault"
JOUR_MS = 86_400_000
SIGNAUX = ("ret_1", "ret_3", "ret_7", "ret_14", "ret_30", "ret_60", "vol_30", "carry_1", "carry_7",
           "volume_surprise", "max_30", "proche_haut_60", "resid_7", "resid_30")
GARDE_FOUS = {"dsr_min": 0.95, "pbo_max": 0.5, "q_fdr": 0.10, "p_placebo_max": 0.05, "p_oos_max": 0.05}


@dataclass(frozen=True)
class Protocole:
    version: int = 1
    min_jours_historique: int = 90          # bougies deja vues avant d'etre eligible
    fenetre_volume: int = 30                # mediane glissante du volume en dollars
    volume_min_usd: float = 1_000_000.0
    univers_taille: int = 50                # les plus liquides seulement
    par_jambe: int = 5                      # 5 longs + 5 courts de 10 USDC sur 100
    decalage_execution_jours: int = 1       # execution a la cloture t + 1
    frais_taker_bps: float = 4.5
    demi_ecart_bps: float = 8.0
    glissement_bps: float = 1.0
    heures_funding_min: int = 20            # sur 24 : en dessous, funding du jour non mesurable
    rebalancements: tuple[int, ...] = (1, 7)
    part_train: float = 0.5
    part_valid: float = 0.25                # le reste = OOS verrouille
    blocs_pbo: int = 8
    bloc_bootstrap_jours: int = 5
    tirages: int = 2000
    graine: int = 20261128

    @property
    def cout_cote(self) -> float:
        return (self.frais_taker_bps + self.demi_ecart_bps + self.glissement_bps) / 1e4

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "rebalancements": list(self.rebalancements)}

    def empreinte(self) -> str:
        texte = json.dumps({"p": self.as_dict(), "signaux": SIGNAUX, "garde_fous": GARDE_FOUS, "schema": SCHEMA},
                           sort_keys=True)
        return hashlib.sha256(texte.encode()).hexdigest()[:24]


@dataclass
class Panel:
    jours: np.ndarray            # numero de jour UTC (t_ms // JOUR_MS), contigu
    coins: tuple[str, ...]
    close: np.ndarray            # [jours x coins], NaN si absent
    volume_usd: np.ndarray
    funding: np.ndarray          # somme journaliere des taux horaires ; NaN = non mesurable
    rejets: dict[str, int]


def construire_panel(bougies: Iterable[Mapping[str, Any]], funding: Mapping[str, Any] | None = None, *,
                     protocole: Protocole | None = None, pas_ms: int = JOUR_MS) -> Panel:
    """Bougies journalieres -> matrices. Garde la derniere reception par (coin, jour) et REFUSE une bougie recue
    avant sa propre cloture (un tirage de backfill peut contenir la bougie encore en cours).

    ``pas_ms`` (29/11) : pas de la grille. Avec un pas plus court que le jour (4 h), ``Panel.jours`` porte le numero
    de BARRE (t_ms // pas_ms) et le funding d'une barre vaut la somme du jour divisee par le nombre de barres du
    jour : exact pour une position tenue toute la journee, approche pour une rotation en cours de journee."""
    protocole = protocole or Protocole()
    rejets = {"espace_de_noms": 0, "hors_grille": 0, "valeur_invalide": 0, "sans_reception": 0, "bougie_en_cours": 0,
              "doublon_remplace": 0}
    garde: dict[tuple[str, int], tuple[int, float, float]] = {}
    for r in bougies:
        coin = r.get("coin")
        if not isinstance(coin, str) or not coin or ":" in coin:
            rejets["espace_de_noms"] += 1
            continue
        t, recv = r.get("t_ms"), r.get("recv_ms")
        if isinstance(t, bool) or not isinstance(t, int) or t % pas_ms:
            rejets["hors_grille"] += 1
            continue
        try:
            c, v = float(r.get("c")), float(r.get("v"))
        except (TypeError, ValueError):
            rejets["valeur_invalide"] += 1
            continue
        if not (math.isfinite(c) and math.isfinite(v)) or c <= 0 or v < 0:
            rejets["valeur_invalide"] += 1
            continue
        if isinstance(recv, bool) or not isinstance(recv, (int, float)):
            rejets["sans_reception"] += 1
            continue
        if recv < t + pas_ms:
            rejets["bougie_en_cours"] += 1
            continue
        cle = (coin, t // pas_ms)
        if cle in garde:
            rejets["doublon_remplace"] += 1
            if garde[cle][0] >= recv:
                continue
        garde[cle] = (int(recv), c, v * c)
    if not garde:
        vide = np.zeros((0, 0))
        return Panel(np.array([], dtype=np.int64), (), vide, vide, vide, rejets)
    coins = tuple(sorted({k[0] for k in garde}))
    rang = {c: i for i, c in enumerate(coins)}
    j0, j1 = min(k[1] for k in garde), max(k[1] for k in garde)
    jours = np.arange(j0, j1 + 1, dtype=np.int64)
    close = np.full((jours.size, len(coins)), np.nan)
    volume = np.full_like(close, np.nan)
    for (coin, jour), (_recv, c, v) in garde.items():
        close[jour - j0, rang[coin]], volume[jour - j0, rang[coin]] = c, v
    fund = np.full_like(close, np.nan)
    if funding and funding.get("jour0") is not None and pas_ms != JOUR_MS:
        par_jour = JOUR_MS // pas_ms
        f0, somme, heures = int(funding["jour0"]), np.asarray(funding["somme"]), np.asarray(funding["heures"])
        jour_de_barre = jours // par_jour - f0
        dans = (jour_de_barre >= 0) & (jour_de_barre < somme.shape[1])
        for i, coin in enumerate(funding["coins"]):
            if coin in rang:
                s, h = somme[i, jour_de_barre[dans]], heures[i, jour_de_barre[dans]]
                fund[dans, rang[coin]] = np.where(h >= protocole.heures_funding_min, s / par_jour, np.nan)
    elif funding and funding.get("jour0") is not None:
        f0, somme, heures = int(funding["jour0"]), np.asarray(funding["somme"]), np.asarray(funding["heures"])
        for i, coin in enumerate(funding["coins"]):
            if coin not in rang:
                continue
            a, b = max(j0, f0), min(j1, f0 + somme.shape[1] - 1)
            if a > b:
                continue
            s, h = somme[i, a - f0:b - f0 + 1], heures[i, a - f0:b - f0 + 1]
            fund[a - j0:b - j0 + 1, rang[coin]] = np.where(h >= protocole.heures_funding_min, s, np.nan)
    return Panel(jours, coins, close, volume, fund, rejets)


def funding_par_jour(par_coin: Mapping[str, tuple[np.ndarray, np.ndarray]]) -> dict[str, Any]:
    """Somme des taux horaires et nombre d'heures par coin et par jour UTC, une heure comptee une seule fois (la
    premiere lue). Meme sortie que ``portage_couvert.funding_journalier``, en colonnes compactes (5 M de lignes)."""
    propres: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for coin, (ts, taux) in par_coin.items():
        ts, taux = np.asarray(ts, dtype=np.int64), np.asarray(taux, dtype=float)
        ok = np.isfinite(taux) & (ts > 0)
        if not ok.any():
            continue
        heure, taux = ts[ok] // 3_600_000, taux[ok]
        _, premier = np.unique(heure, return_index=True)
        propres[coin] = (heure[premier] // 24, taux[premier])
    if not propres:
        return {"jour0": None, "coins": [], "somme": np.zeros((0, 0)), "heures": np.zeros((0, 0))}
    jour0 = min(int(j.min()) for j, _ in propres.values())
    n = max(int(j.max()) for j, _ in propres.values()) - jour0 + 1
    coins = sorted(propres)
    somme, heures = np.zeros((len(coins), n)), np.zeros((len(coins), n))
    for i, coin in enumerate(coins):
        jour, taux = propres[coin]
        somme[i] = np.bincount(jour - jour0, weights=taux, minlength=n)
        heures[i] = np.bincount(jour - jour0, minlength=n)
    return {"jour0": jour0, "coins": coins, "somme": somme, "heures": heures}


def borner(panel: Panel, dernier_jour: int) -> Panel:
    """Le VERROU de l'OOS : rien apres ``dernier_jour`` ne sort de cette fonction."""
    garde = panel.jours <= int(dernier_jour)
    return Panel(panel.jours[garde], panel.coins, panel.close[garde], panel.volume_usd[garde], panel.funding[garde],
                 dict(panel.rejets))


def rendements(panel: Panel) -> np.ndarray:
    r = np.full_like(panel.close, np.nan)
    if panel.close.shape[0] > 1:
        r[1:] = panel.close[1:] / panel.close[:-1] - 1.0
    return r


def univers(panel: Panel, protocole: Protocole | None = None) -> np.ndarray:
    """Eligibilite A DATE [jours x coins] : chaque ligne t ne lit que des donnees <= t."""
    protocole = protocole or Protocole()
    if not panel.jours.size:
        return np.zeros((0, 0), dtype=bool)
    fini = np.isfinite(panel.close)
    anciennete = np.cumsum(fini, axis=0) >= protocole.min_jours_historique
    hier = np.zeros_like(fini)
    hier[1:] = fini[:-1]
    mediane = pd.DataFrame(panel.volume_usd).rolling(
        protocole.fenetre_volume, min_periods=int(0.8 * protocole.fenetre_volume)).median().to_numpy()
    base = fini & hier & anciennete & np.isfinite(panel.funding) & (mediane >= protocole.volume_min_usd)
    classe = np.where(base, mediane, -np.inf)
    ordre = np.argsort(-classe, axis=1, kind="stable")
    rang = np.empty_like(ordre)
    np.put_along_axis(rang, ordre, np.broadcast_to(np.arange(classe.shape[1]), classe.shape), axis=1)
    return base & (rang < protocole.univers_taille)


def signaux(panel: Panel, eligible: np.ndarray) -> dict[str, np.ndarray]:
    """Scores [jours x coins] connus a la cloture du jour t (fenetres finissant en t, jamais apres)."""
    close, vol, fund = pd.DataFrame(panel.close), pd.DataFrame(panel.volume_usd), pd.DataFrame(panel.funding)
    r = pd.DataFrame(rendements(panel))
    out: dict[str, np.ndarray] = {}
    for k in (1, 3, 7, 14, 30, 60):
        out[f"ret_{k}"] = (close / close.shift(k) - 1.0).to_numpy()
    out["vol_30"] = r.rolling(30, min_periods=20).std().to_numpy()
    out["carry_1"] = fund.to_numpy()
    out["carry_7"] = fund.rolling(7, min_periods=7).mean().to_numpy()
    out["volume_surprise"] = (vol.rolling(7, min_periods=5).mean() / vol.rolling(60, min_periods=40).mean()).to_numpy()
    out["max_30"] = r.rolling(30, min_periods=20).max().to_numpy()
    out["proche_haut_60"] = (close / close.rolling(60, min_periods=40).max()).to_numpy()
    # residu au facteur de marche : marche = moyenne equiponderee des coins eligibles LA VEILLE ; beta estime jusqu'a
    # t - 1 (60 jours) ; le residu du jour t n'entre donc jamais dans son propre beta.
    veille = np.zeros_like(eligible)
    veille[1:] = eligible[:-1]
    rv = r.to_numpy()
    compte = (veille & np.isfinite(rv)).sum(axis=1)
    marche = np.where(compte >= 5, np.nansum(np.where(veille, rv, np.nan), axis=1) / np.maximum(compte, 1), np.nan)
    m = pd.Series(marche)
    cov = r.rolling(60, min_periods=40).cov(m)
    var = m.rolling(60, min_periods=40).var()
    beta = cov.div(var, axis=0).shift(1)
    residu = r - beta.mul(m, axis=0)
    for k in (7, 30):
        out[f"resid_{k}"] = residu.rolling(k, min_periods=k).sum().to_numpy()
    return out


def beta_marche(panel: Panel, eligible: np.ndarray, fenetre: int = 60) -> np.ndarray:
    """Beta de chaque coin au marche equipondere des eligibles de la veille, estime jusqu'a t - 1 (connu a t)."""
    r = pd.DataFrame(rendements(panel))
    veille = np.zeros_like(eligible)
    veille[1:] = eligible[:-1]
    rv = r.to_numpy()
    compte = (veille & np.isfinite(rv)).sum(axis=1)
    marche = pd.Series(np.where(compte >= 5, np.nansum(np.where(veille, rv, np.nan), axis=1) / np.maximum(compte, 1),
                                np.nan))
    mini = int(fenetre * 2 / 3)
    cov, var = r.rolling(fenetre, min_periods=mini).cov(marche), marche.rolling(fenetre, min_periods=mini).var()
    return cov.div(var, axis=0).shift(1).to_numpy()


def generer_cellules(protocole: Protocole | None = None) -> list[dict[str, Any]]:
    """La grille PRE-ENREGISTREE : signal x sens x frequence. Le sens perdant de chaque signal est un essai compte."""
    protocole = protocole or Protocole()
    cellules = []
    for nom in SIGNAUX:
        for sens in (1, -1):
            for reb in protocole.rebalancements:
                brut = json.dumps({"s": nom, "d": sens, "r": reb, "p": protocole.empreinte()}, sort_keys=True)
                cellules.append({"id": hashlib.sha256(brut.encode()).hexdigest()[:16], "signal": nom, "sens": sens,
                                 "rebalancement": int(reb)})
    return cellules


def simuler(panel: Panel, r: np.ndarray, eligible: np.ndarray, score: np.ndarray, *, sens: int, rebalancement: int,
            protocole: Protocole | None = None, tampon: int | None = None,
            beta: np.ndarray | None = None, cout_par_coin: np.ndarray | None = None,
            large: bool = False) -> dict[str, np.ndarray]:
    """Portefeuille long/short equipondere. Decision a la cloture t (jour UTC % rebalancement == 0), execution a la
    cloture t + decalage. ``net[d]`` = rendement du jour d en fraction du capital, NaN si non mesurable.

    ``tampon`` (vague 4) : une position deja tenue n'est remplacee que si son rang sort des ``tampon`` premiers
    de son cote, au lieu des ``par_jambe`` premiers. Meme information, moins de rotation, donc moins de couts.
    ``beta`` (vague 4) : matrice des betas connus a t ; le nombre de longs et de courts (toujours 2 x par_jambe
    positions egales) est alors choisi pour annuler le beta net du portefeuille.
    ``cout_par_coin`` (vague 6) : cout par cote propre a chaque coin (frais + demi-ecart MESURE + glissement), en
    fraction ; absent, le cout uniforme du protocole s'applique.
    ``large`` (vague 7) : portefeuille d'INFERENCE -- tous les coins classes, poids proportionnels au rang centre
    (somme nulle, exposition brute 1). Meme information que les 10 positions, bruit bien plus faible."""
    protocole = protocole or Protocole()
    n_j, n_c = r.shape
    k, lag = protocole.par_jambe, protocole.decalage_execution_jours
    cible = np.zeros(n_c)
    file: list[tuple[int, np.ndarray]] = []       # (jour d'effet, poids)
    tenu = np.zeros(n_c)
    net, brut, cout, fund, rotation = (np.full(n_j, np.nan) for _ in range(5))
    investi, du = False, 0.0                      # ``du`` : couts d'ordres pas encore imputes a un jour mesure
    for d in range(n_j):
        # 1) le rendement du jour d rapporte aux poids tenus depuis la cloture d - 1
        if d > 0 and investi:
            actifs = tenu != 0
            if np.isfinite(r[d, actifs]).all() and np.isfinite(panel.funding[d, actifs]).all():
                brut[d] = float(tenu[actifs] @ r[d, actifs])
                fund[d] = float(tenu[actifs] @ panel.funding[d, actifs])     # le long PAIE un funding positif
                cout[d], du = du, 0.0
                net[d] = brut[d] - fund[d] - cout[d]
        # 2) a la cloture d : une decision plus ancienne devient effective
        while file and file[0][0] <= d:
            _, nouveau = file.pop(0)
            tour = float(np.abs(nouveau - tenu).sum())
            ancien, tenu = tenu, nouveau
            investi = bool(np.count_nonzero(tenu) >= 4 * k) if large else bool(np.count_nonzero(tenu) == 2 * k)
            # paye au premier jour mesurable qui suit, jamais perdu
            du += (tour * protocole.cout_cote if cout_par_coin is None
                   else float(np.abs(nouveau - ancien) @ cout_par_coin))
            if d + 1 < n_j:
                rotation[d + 1] = tour
        # 3) a la cloture d : nouvelle decision si c'est un jour de rotation
        if int(panel.jours[d]) % rebalancement == 0:
            ok = eligible[d] & np.isfinite(score[d])
            precedente, cible = cible, np.zeros(n_c)
            idx = np.flatnonzero(ok)
            # un score identique pour tous ne classe rien : pas de portefeuille tire du seul ordre des coins
            if idx.size >= 4 * k and float(np.ptp(score[d, idx])) > 0.0:
                ordre = idx[np.argsort(-sens * score[d, idx], kind="stable")]
                if large:
                    centre = (idx.size - 1) / 2.0 - np.arange(idx.size)      # le mieux classe recoit le plus
                    poids = centre / np.abs(centre).sum()
                    if beta is not None:                                     # neutre au marche ET en dollars
                        b = np.where(np.isfinite(beta[d, ordre]), beta[d, ordre], 1.0)
                        base = np.column_stack([np.ones(idx.size), b])
                        poids = poids - base @ np.linalg.lstsq(base, poids, rcond=None)[0]
                        norme = float(np.abs(poids).sum())
                        poids = poids / norme if norme > 0 else poids
                    cible[ordre] = poids
                    file.append((d + lag, cible))
                    continue
                if beta is not None:
                    longs, courts = _equilibrer_beta(ordre, beta[d], k)
                elif tampon is None:
                    longs, courts = ordre[:k], ordre[-k:]
                else:
                    zone = min(int(tampon), idx.size // 2)          # les deux cotes ne se recouvrent jamais
                    longs = _garder_puis_completer(np.flatnonzero(precedente > 0), ordre[:zone], ordre, k)
                    courts = _garder_puis_completer(np.flatnonzero(precedente < 0), ordre[-zone:], ordre[::-1], k)
                cible[longs], cible[courts] = 0.5 / k, -0.5 / k      # 10 USDC par position, quel que soit le cote
            file.append((d + lag, cible))
    return {"net": net, "brut": brut, "cout": cout, "funding": fund, "rotation": rotation}


def simuler_poids(panel: Panel, r: np.ndarray, cibles: np.ndarray, *, protocole: Protocole | None = None,
                  cout_par_coin: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """Comptabilite generique d'un portefeuille dont les poids cibles sont donnes : ``cibles[d]`` (ligne finie) est
    DECIDE a la cloture d et execute a la cloture d + decalage ; une ligne NaN = pas de decision ce jour-la.
    Memes regles que ``simuler`` : couts a la rotation, funding porte, jour non mesurable si un coin tenu manque."""
    protocole = protocole or Protocole()
    n_j, n_c = r.shape
    lag = protocole.decalage_execution_jours
    tenu, file, du = np.zeros(n_c), [], 0.0
    net, brut, cout, fund, rotation = (np.full(n_j, np.nan) for _ in range(5))
    for d in range(n_j):
        actifs = tenu != 0
        if d > 0 and actifs.any():
            if np.isfinite(r[d, actifs]).all() and np.isfinite(panel.funding[d, actifs]).all():
                brut[d] = float(tenu[actifs] @ r[d, actifs])
                fund[d] = float(tenu[actifs] @ panel.funding[d, actifs])
                cout[d], du = du, 0.0
                net[d] = brut[d] - fund[d] - cout[d]
        while file and file[0][0] <= d:
            _, nouveau = file.pop(0)
            ecart = np.abs(nouveau - tenu)
            du += float(ecart.sum() * protocole.cout_cote if cout_par_coin is None else ecart @ cout_par_coin)
            if d + 1 < n_j:
                rotation[d + 1] = float(ecart.sum())
            tenu = nouveau
        if np.isfinite(cibles[d]).all():
            file.append((d + lag, cibles[d].copy()))
    return {"net": net, "brut": brut, "cout": cout, "funding": fund, "rotation": rotation}


def cibles_tendance(panel: Panel, eligible: np.ndarray, *, lookback: int, long_seulement: bool, nombre: int = 10,
                    rebalancement: int = 7, signal: np.ndarray | None = None) -> np.ndarray:
    """Poids cibles du suivi de tendance : les ``nombre`` coins eligibles les plus liquides, 1 / nombre chacun dans le
    sens de leur rendement passe (ou rien si negatif en mode long seulement). ``signal`` remplace ce rendement (placebo)."""
    close, volume = pd.DataFrame(panel.close), pd.DataFrame(panel.volume_usd)
    passe = (close / close.shift(lookback) - 1.0).to_numpy() if signal is None else signal
    liquidite = volume.rolling(30, min_periods=24).median().to_numpy()
    cibles = np.full(panel.close.shape, np.nan)
    for d in range(panel.close.shape[0]):
        if int(panel.jours[d]) % rebalancement:
            continue
        ok = np.flatnonzero(eligible[d] & np.isfinite(passe[d]) & np.isfinite(liquidite[d]))
        ligne = np.zeros(panel.close.shape[1])
        if ok.size >= nombre:
            choisis = ok[np.argsort(-liquidite[d, ok], kind="stable")[:nombre]]
            sens = np.sign(passe[d, choisis])
            ligne[choisis] = (np.maximum(sens, 0.0) if long_seulement else sens) / nombre
        cibles[d] = ligne
    return cibles


def panier(nets: Mapping[str, np.ndarray], cellules: list[dict[str, Any]], jours: np.ndarray,
           coupes: Mapping[str, int]) -> tuple[np.ndarray, list[str]]:
    """Panier equipondere des cellules au net moyen positif en TRAIN ET en VALIDATION (regle fixe, sans reglage).
    Rend la serie journaliere (NaN quand aucune cellule retenue n'est mesurable) et les ids retenus."""
    train = (jours >= coupes["debut"]) & (jours <= coupes["fin_train"])
    valid = (jours > coupes["fin_train"]) & (jours <= coupes["fin_valid"])
    retenus = []
    for c in cellules:
        x = nets[c["id"]]
        xt, xv = x[train & np.isfinite(x)], x[valid & np.isfinite(x)]
        if xt.size >= 30 and xv.size >= 30 and xt.mean() > 0 and xv.mean() > 0:
            retenus.append(c["id"])
    if not retenus:
        return np.full(jours.shape, np.nan), []
    pile = np.vstack([nets[i] for i in retenus])
    mesurables = np.isfinite(pile).sum(axis=0)
    serie = np.where(mesurables > 0, np.nansum(pile, axis=0) / np.maximum(mesurables, 1), np.nan)
    return serie, retenus


def sharpe_de_selection(serie: np.ndarray, jours: np.ndarray, coupes: Mapping[str, int]) -> float:
    x = serie[(jours >= coupes["debut"]) & (jours <= coupes["fin_valid"]) & np.isfinite(serie)]
    return float(x.mean() / x.std(ddof=1)) if x.size >= 30 and x.std(ddof=1) > 0 else float("-inf")


def placebo_panier(panel: Panel, r: np.ndarray, eligible: np.ndarray, scores: Mapping[str, np.ndarray],
                   cellules: list[dict[str, Any]], coupes: Mapping[str, int], protocole: Protocole | None = None, *,
                   tirages: int = 200, beta: np.ndarray | None = None,
                   cout_par_coin: np.ndarray | None = None) -> np.ndarray:
    """Placebo de la PROCEDURE : a chaque tirage, toutes les cellules sont resimulees sur des scores permutes entre
    coins, la meme regle forme le panier, et on garde son Sharpe de selection (-inf si aucun panier)."""
    protocole = protocole or Protocole()
    rng = np.random.default_rng(protocole.graine + 2)
    sortie = np.full(int(tirages), float("-inf"))
    for i in range(int(tirages)):
        perm = rng.permutation(len(panel.coins))
        nets = {c["id"]: simuler(panel, r, eligible, scores[c["signal"]][:, perm], sens=c["sens"],
                                 rebalancement=c["rebalancement"], protocole=protocole, tampon=c.get("tampon"),
                                 beta=beta if c.get("equilibre_beta") else None, cout_par_coin=cout_par_coin,
                                 large=bool(c.get("large")))["net"] for c in cellules}
        sortie[i] = sharpe_de_selection(panier(nets, cellules, panel.jours, coupes)[0], panel.jours, coupes)
    return sortie


def _equilibrer_beta(ordre: np.ndarray, beta_jour: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """n longs en tete et 2k - n courts en queue, n de k-2 a k+2, tels que le beta net soit le plus proche de 0.
    Un beta inconnu vaut 1 (neutre). A egalite, la repartition la plus proche de k / k l'emporte."""
    b = np.where(np.isfinite(beta_jour), beta_jour, 1.0)
    meilleur, choix = None, (ordre[:k], ordre[-k:])
    for n in sorted(range(max(1, k - 2), k + 3), key=lambda x: abs(x - k)):
        longs, courts = ordre[:n], ordre[-(2 * k - n):]
        ecart = abs(float(b[longs].sum() - b[courts].sum()))
        if meilleur is None or ecart < meilleur - 1e-12:
            meilleur, choix = ecart, (longs, courts)
    return choix


def _garder_puis_completer(tenus: np.ndarray, zone: np.ndarray, classement: np.ndarray, k: int) -> np.ndarray:
    """Les positions tenues encore dans la zone tampon restent ; les places libres vont aux mieux classes."""
    dans_zone = set(zone.tolist())
    gardes = [int(i) for i in tenus if int(i) in dans_zone][:k]
    pris = set(gardes)
    for i in classement:
        if len(gardes) >= k:
            break
        if int(i) not in pris:
            gardes.append(int(i))
            pris.add(int(i))
    return np.array(gardes, dtype=np.int64)


def placebo_max(panel: Panel, r: np.ndarray, eligible: np.ndarray, scores: Mapping[str, np.ndarray],
                cellules: list[dict[str, Any]], coupes: Mapping[str, int], protocole: Protocole | None = None, *,
                tirages: int = 200, beta: np.ndarray | None = None,
                cout_par_coin: np.ndarray | None = None) -> np.ndarray:
    """Distribution NULLE du meilleur Sharpe de selection parmi toutes les cellules (test du maximum).

    A chaque tirage, UNE permutation des coins est appliquee a tous les scores : chaque coin recoit le signal d'un
    autre. La persistance des scores est conservee (meme rotation, meme cout), les vrais rendements aussi ; seul
    le lien signal -> rendement du coin est casse. Une cellule n'est candidate que si son Sharpe depasse 95 %
    de ces maxima : la question posee est bien « le MEILLEUR de 56 essais peut-il etre du hasard ? »."""
    protocole = protocole or Protocole()
    rng = np.random.default_rng(protocole.graine)
    sel = (panel.jours >= coupes["debut"]) & (panel.jours <= coupes["fin_valid"])
    maxima = np.full(int(tirages), np.nan)
    for b in range(int(tirages)):
        perm = rng.permutation(len(panel.coins))
        meilleur = -math.inf
        for c in cellules:
            net = simuler(panel, r, eligible, scores[c["signal"]][:, perm], sens=c["sens"],
                          rebalancement=c["rebalancement"], protocole=protocole, tampon=c.get("tampon"),
                          beta=beta if c.get("equilibre_beta") else None,
                          cout_par_coin=cout_par_coin, large=bool(c.get("large")))["net"]
            x = net[sel & np.isfinite(net)]
            if x.size >= 30 and x.std(ddof=1) > 0:
                meilleur = max(meilleur, float(x.mean() / x.std(ddof=1)))
        maxima[b] = meilleur
    return maxima[np.isfinite(maxima)]


def essais_effectifs(nets: Mapping[str, np.ndarray], sel: np.ndarray) -> dict[str, Any]:
    """Nombre d'essais INDEPENDANTS equivalent a un jeu de cellules correlees (Li & Ji 2005, valeurs propres de la
    matrice de correlation). Deux cellules miroirs (meme signal, sens oppose) ou deux rythmes du meme signal ne valent
    pas deux essais. Sert a lire la barre du Sharpe : le test placebo du maximum, lui, tient deja compte de ces liens."""
    ids = [k for k, v in nets.items() if np.isfinite(v[sel]).sum() >= 30 and np.nanstd(v[sel]) > 0]
    if len(ids) < 2:
        return {"essais": len(ids), "essais_effectifs": float(len(ids)), "jours": 0}
    x = np.column_stack([nets[k][sel] for k in ids])
    x = x[np.isfinite(x).all(axis=1)]
    lam = np.abs(np.linalg.eigvalsh(np.corrcoef(x, rowvar=False)))
    return {"essais": len(ids), "essais_effectifs": float(((lam >= 1.0) + (lam - np.floor(lam))).sum()), "jours": int(x.shape[0])}


def sharpe_max_attendu(essais: float, jours: int) -> float:
    """Sharpe PAR JOUR que le meilleur de ``essais`` essais independants sans aucun avantage atteint en moyenne sur
    ``jours`` jours (Bailey & Lopez de Prado : esperance du maximum de N lois normales, variance 1 / (T - 1))."""
    from statistics import NormalDist

    n = max(float(essais), 1.0 + 1e-9)
    if jours < 3:
        return float("nan")
    z = NormalDist().inv_cdf
    gamma = 0.5772156649015329
    return float(((1.0 - gamma) * z(1.0 - 1.0 / n) + gamma * z(1.0 - 1.0 / (n * math.e))) / math.sqrt(jours - 1))


def decouper(jours_mesurables: np.ndarray, protocole: Protocole | None = None) -> dict[str, int]:
    """Dates du decoupage, calculees sur les seuls COMPTES de coins eligibles (aucun rendement lu)."""
    protocole = protocole or Protocole()
    j = np.sort(np.asarray(jours_mesurables, dtype=np.int64))
    if j.size < 40:
        raise ValueError("trop peu de jours mesurables pour decouper")
    return {"debut": int(j[0]), "fin_train": int(j[int(j.size * protocole.part_train) - 1]),
            "fin_valid": int(j[int(j.size * (protocole.part_train + protocole.part_valid)) - 1]), "fin": int(j[-1])}


def juger(nets: Mapping[str, np.ndarray], cellules: list[dict[str, Any]], jours: np.ndarray, coupes: Mapping[str, int],
          protocole: Protocole | None = None, *, placebo: np.ndarray | None = None) -> dict[str, Any]:
    """TRAIN + VALIDATION seulement. DSR deflate par TOUTES les cellules, PBO par frequence, Benjamini-Hochberg.
    ``placebo`` = distribution nulle du MEILLEUR Sharpe (``placebo_max``) : sans elle, aucun candidat.
    L'ELU (un seul) = meilleur Sharpe TRAIN parmi les cellules positives en TRAIN ET en VALIDATION."""
    protocole = protocole or Protocole()
    train = (jours >= coupes["debut"]) & (jours <= coupes["fin_train"])
    valid = (jours > coupes["fin_train"]) & (jours <= coupes["fin_valid"])
    resultats, par_groupe = [], {}
    for c in cellules:
        x = nets[c["id"]] * 1e4
        xt, xv = x[train & np.isfinite(x)], x[valid & np.isfinite(x)]
        xs = x[(train | valid) & np.isfinite(x)]
        r = {**c, "train": resumer(xt, protocole, avec_bootstrap=False),
             "valid": resumer(xv, protocole, avec_bootstrap=False), "selection": resumer(xs, protocole)}
        resultats.append(r)
        s = r["selection"].get("sharpe_jour", float("nan"))
        if math.isfinite(s):
            par_groupe.setdefault(c["rebalancement"], []).append(s)
    n_essais = len(cellules)
    limites = np.linspace(coupes["debut"], coupes["fin_valid"] + 1, protocole.blocs_pbo + 1)
    pbo: dict[str, Any] = {}
    for reb in sorted({c["rebalancement"] for c in cellules}):
        matrice, exclues = [], 0
        for c in cellules:
            if c["rebalancement"] != reb:
                continue
            x = nets[c["id"]] * 1e4
            ligne = []
            for a, b in zip(limites[:-1], limites[1:]):
                bloc = x[(jours >= a) & (jours < b) & np.isfinite(x)]
                ligne.append(float(bloc.mean()) if bloc.size >= 5 else None)
            if any(v is None for v in ligne):
                exclues += 1
            else:
                matrice.append(ligne)
        p = pbo_cscv(matrice) if len(matrice) >= 2 else {"pbo": None}
        pbo[str(reb)] = {"pbo": p.get("pbo"), "configs": len(matrice), "exclues_bloc_vide": exclues}
    pvaleurs = {}
    for r in resultats:
        e = r["selection"]
        groupe = par_groupe.get(r["rebalancement"], [])
        n = int(e.get("n_jours", 0))
        # Variance des Sharpe d'essais SOUS L'HYPOTHESE NULLE = bruit d'echantillonnage 1 / (T - 1). La variance
        # mesuree entre cellules est inutilisable ici : chaque cellule a un MIROIR (l'autre sens) et un vrai effet
        # est capte par plusieurs signaux ; elle releve alors la barre contre l'effet lui-meme (banc : un Sharpe
        # de 0,67 par jour obtenait un DSR de 0,008). Le test PLACEBO ci-dessous couvre ce que la theorie ignore
        # (queues epaisses, autocorrelation, cellules correlees).
        variance = 1.0 / max(n - 1, 1)
        d = (deflated_sharpe(e["sharpe_jour"], n_trials=n_essais, var_sr_trials=variance, n_obs=n,
                             skew=e.get("asymetrie", 0.0), kurt=e.get("kurtosis", 3.0))
             if n >= 30 and math.isfinite(e.get("sharpe_jour", float("nan"))) else None)
        r["dsr"] = d["dsr"] if d else None
        r["variance_groupe_mesuree"] = float(np.var(groupe, ddof=1)) if len(groupe) >= 2 else None
        s_obs = e.get("sharpe_jour", float("nan"))
        r["p_max_placebo"] = (float((1 + int((placebo >= s_obs).sum())) / (1 + placebo.size))
                              if placebo is not None and placebo.size and math.isfinite(s_obs) else None)
        if "p_un_cote" in e:
            pvaleurs[r["id"]] = e["p_un_cote"]
    retenus_bh = benjamini_hochberg(pvaleurs, GARDE_FOUS["q_fdr"]) if pvaleurs else set()
    elu, meilleur = None, -math.inf
    for r in resultats:
        st, sv = r["train"].get("sharpe_jour", float("nan")), r["valid"].get("sharpe_jour", float("nan"))
        p = pbo[str(r["rebalancement"])]["pbo"]
        r["bh"] = r["id"] in retenus_bh
        r["candidat"] = bool(r["dsr"] is not None and r["dsr"] >= GARDE_FOUS["dsr_min"] and p is not None
                             and p <= GARDE_FOUS["pbo_max"] and r["bh"]
                             and r["p_max_placebo"] is not None and r["p_max_placebo"] <= GARDE_FOUS["p_placebo_max"]
                             and r["train"].get("moyenne_bps", -1.0) > 0 and r["valid"].get("moyenne_bps", -1.0) > 0)
        if math.isfinite(st) and math.isfinite(sv) and st > 0 and sv > 0 and st > meilleur:
            elu, meilleur = r["id"], st
    return {"schema": SCHEMA, "resultats": resultats, "pbo": pbo, "n_essais": n_essais, "elu_oos": elu,
            "candidats": [r["id"] for r in resultats if r["candidat"]],
            "jours_train": int(train.sum()), "jours_valid": int(valid.sum())}


def evaluer_oos(net: np.ndarray, jours: np.ndarray, coupes: Mapping[str, int],
                protocole: Protocole | None = None) -> dict[str, Any]:
    """Le regard UNIQUE sur l'OOS, pour l'elu seulement. Preuve si moyenne > 0 et p unilateral <= 5 %."""
    protocole = protocole or Protocole()
    x = net[(jours > coupes["fin_valid"]) & np.isfinite(net)] * 1e4
    e = resumer(x, protocole)
    e["prouve"] = bool(e.get("n_jours", 0) >= 30 and e.get("moyenne_bps", -1.0) > 0
                       and e.get("p_un_cote", 1.0) <= GARDE_FOUS["p_oos_max"])
    return e


# --------------------------------------------------------------------------- vague 3 : PREDICTIBILITE (rang IC)
#
# Un portefeuille de 10 positions est trop bruite pour prouver quoi que ce soit en 3 ans (seuil : Sharpe ~2 annualise).
# La question « ce signal PREDIT-il les rendements ? » se pose bien plus finement sur TOUS les coins eligibles : chaque
# jour, correlation de rang (Spearman) entre le score et le rendement qui suit l'execution. C'est le test de
# Fama-MacBeth ; il ne dit pas qu'une strategie gagne apres couts, il dit si l'information existe.

HORIZONS_IC = (1, 7)


def generer_cellules_ic(protocole: Protocole | None = None) -> list[dict[str, Any]]:
    protocole = protocole or Protocole()
    cellules = []
    for nom in SIGNAUX:
        for h in HORIZONS_IC:
            brut = json.dumps({"ic": nom, "h": h, "p": protocole.empreinte()}, sort_keys=True)
            cellules.append({"id": hashlib.sha256(brut.encode()).hexdigest()[:16], "signal": nom, "horizon": int(h)})
    return cellules


def ic_journalier(panel: Panel, eligible: np.ndarray, score: np.ndarray, *, horizon: int, decalage: int = 1,
                  min_coins: int = 20) -> np.ndarray:
    """IC de rang du jour t : score connu a la cloture t contre rendement de la cloture t + decalage a la cloture
    t + decalage + horizon. La valeur du jour t n'est CONNUE qu'a t + decalage + horizon (elle lit ce futur-la)."""
    n = panel.close.shape[0]
    ic = np.full(n, np.nan)
    fin = n - decalage - horizon
    for t in range(max(fin, 0)):
        suite = panel.close[t + decalage + horizon] / panel.close[t + decalage] - 1.0
        ok = eligible[t] & np.isfinite(score[t]) & np.isfinite(suite)
        if int(ok.sum()) >= min_coins and float(np.ptp(score[t, ok])) > 0.0 and float(np.ptp(suite[ok])) > 0.0:
            ic[t] = float(np.corrcoef(rankdata(score[t, ok]), rankdata(suite[ok]))[0, 1])
    return ic


def _t_ic(x: np.ndarray, horizon: int, protocole: Protocole) -> tuple[float, float, float]:
    """(moyenne, t, p bilateral) par bootstrap par blocs ; bloc = 2 x horizon + 1 jours au moins (cibles chevauchantes)."""
    if x.size < 60:
        return float("nan"), float("nan"), float("nan")
    boot = moyennes_bootstrap(x, bloc=max(protocole.bloc_bootstrap_jours, 2 * horizon + 1), tirages=protocole.tirages,
                              graine=protocole.graine)
    ecart = float(boot.std(ddof=1))
    moyenne = float(x.mean())
    p = 2.0 * min(float((boot <= 0).mean()), float((boot >= 0).mean()))
    return moyenne, (moyenne / ecart if ecart > 0 else float("nan")), min(1.0, max(p, 1.0 / protocole.tirages))


def placebo_ic_max(panel: Panel, eligible: np.ndarray, scores: Mapping[str, np.ndarray], cellules: list[dict[str, Any]],
                   coupes: Mapping[str, int], protocole: Protocole | None = None, *, tirages: int = 200) -> np.ndarray:
    """Distribution nulle du plus grand |t| parmi toutes les cellules, par permutation des coins du score."""
    protocole = protocole or Protocole()
    rng = np.random.default_rng(protocole.graine + 1)
    sel = (panel.jours >= coupes["debut"]) & (panel.jours <= coupes["fin_valid"])
    maxima = np.full(int(tirages), np.nan)
    leger = Protocole(tirages=300, graine=protocole.graine, bloc_bootstrap_jours=protocole.bloc_bootstrap_jours)
    for b in range(int(tirages)):
        perm = rng.permutation(len(panel.coins))
        meilleur = 0.0
        for c in cellules:
            ic = ic_journalier(panel, eligible, scores[c["signal"]][:, perm], horizon=c["horizon"],
                               decalage=protocole.decalage_execution_jours)
            _m, tt, _p = _t_ic(ic[sel & np.isfinite(ic)], c["horizon"], leger)
            if math.isfinite(tt):
                meilleur = max(meilleur, abs(tt))
        maxima[b] = meilleur
    return maxima


def juger_ic(ics: Mapping[str, np.ndarray], cellules: list[dict[str, Any]], jours: np.ndarray, coupes: Mapping[str, int],
             protocole: Protocole | None = None, *, placebo: np.ndarray | None = None) -> dict[str, Any]:
    """PREDICTIF si : |t| au-dessus de 95 % des maxima placebo, Benjamini-Hochberg, et MEME SIGNE en TRAIN et VALIDATION."""
    protocole = protocole or Protocole()
    train = (jours >= coupes["debut"]) & (jours <= coupes["fin_train"])
    valid = (jours > coupes["fin_train"]) & (jours <= coupes["fin_valid"])
    resultats, pvaleurs = [], {}
    for c in cellules:
        x = ics[c["id"]]
        xt, xv, xs = x[train & np.isfinite(x)], x[valid & np.isfinite(x)], x[(train | valid) & np.isfinite(x)]
        moyenne, tt, p = _t_ic(xs, c["horizon"], protocole)
        r = {**c, "n_jours": int(xs.size), "ic_moyen": moyenne, "t": tt, "p_bilateral": p,
             "ic_train": float(xt.mean()) if xt.size else float("nan"),
             "ic_valid": float(xv.mean()) if xv.size else float("nan")}
        r["p_max_placebo"] = (float((1 + int((placebo >= abs(tt)).sum())) / (1 + placebo.size))
                              if placebo is not None and placebo.size and math.isfinite(tt) else None)
        if math.isfinite(p):
            pvaleurs[c["id"]] = p
        resultats.append(r)
    retenus = benjamini_hochberg(pvaleurs, GARDE_FOUS["q_fdr"]) if pvaleurs else set()
    for r in resultats:
        meme_signe = (math.isfinite(r["ic_train"]) and math.isfinite(r["ic_valid"])
                      and r["ic_train"] * r["ic_valid"] > 0)
        r["bh"], r["meme_signe"] = r["id"] in retenus, bool(meme_signe)
        r["predictif"] = bool(r["bh"] and meme_signe and r["p_max_placebo"] is not None
                              and r["p_max_placebo"] <= GARDE_FOUS["p_placebo_max"])
    return {"schema": SCHEMA, "resultats": resultats, "n_essais": len(cellules),
            "predictifs": [r["id"] for r in resultats if r["predictif"]]}


__all__ = ["FAMILLE", "GARDE_FOUS", "JOUR_MS", "Panel", "Protocole", "SCHEMA", "SIGNAUX", "beta_marche", "borner", "construire_panel",
           "HORIZONS_IC", "decouper", "evaluer_oos", "funding_par_jour", "generer_cellules", "generer_cellules_ic",
           "ic_journalier", "juger_ic", "placebo_ic_max", "juger", "panier", "placebo_max", "placebo_panier",
           "sharpe_de_selection", "simuler_poids", "cibles_tendance", "essais_effectifs", "sharpe_max_attendu", "rendements", "resumer", "signaux", "simuler", "univers"]
