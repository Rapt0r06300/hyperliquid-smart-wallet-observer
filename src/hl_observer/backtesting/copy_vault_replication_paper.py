"""Réplication PAPER du portefeuille d'un leader sous les contraintes RÉELLES d'un petit compte.

La copie des fills est réfutée ; la seule formulation encore ouverte est de tenir, lentement, le
portefeuille observé d'un leader. Les études précédentes la mesuraient en points de base par unité
d'exposition. Ce simulateur répond à la question concrète : qu'aurait fait un compte PAPER de
100 USD, capital du contrat courant, avec ce qu'une plateforme impose réellement ?

* ordre minimal de la plateforme (10 USD) : une ligne du portefeuille du leader qui pèse moins ne
  peut PAS être reproduite — c'est une erreur de suivi, pas un détail ;
* frais taker et demi-écart payés à chaque ordre, depuis la source unique des frais ;
* funding payé ou reçu sur la position tenue, quand il est observé (jamais supposé nul) ;
* délai entre l'observation du portefeuille et l'ordre ; portefeuille trop ancien = cible inconnue,
  on ne touche à rien ; prix périmé = valorisation inconnue, la journée n'est pas comptée ;
* exposition brute plafonnée au capital (aucun levier) ; bande de non-transaction pour ne pas
  payer des frais sur du bruit.

Le compte est un compte de marge : les liquidités portent le capital et tout le PnL réalisé, une
position ne vaut que son PnL latent. La fonction est pure et déterministe. Elle sert au
laboratoire ; le moteur PAPER devra appeler la MÊME fonction le jour où une politique de
réplication sera gelée et certifiée (parité par construction). ``decomposer_les_pertes`` rejoue la
trajectoire en ajoutant les frictions une à une : on sait ce que coûtent, séparément, le délai,
les frais, le funding et l'ordre minimal.

Résultat EXPLORATOIRE : aucune rentabilité n'est prouvée par une simulation.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any

import numpy as np

from hl_observer.backtesting.copy_vault_protocol import PAPER_EQUITY_USD
from hl_observer.fees.hyperliquid_fees import MIN_ORDER_VALUE_USD, TAKER_PERP_BPS
from hl_observer.market.execution_constraints import MAX_DECIMALS_PERP, arrondir_taille

DAY_MS = 86_400_000
H_REPLICATION_PAPER = "copy_vault_slow_replication_paper"
# Compatibilité des consommateurs qui importent encore l'ancien identifiant.
H_REPLICATION_350 = "copy_vault_slow_replication_350usd"
Portefeuille = Sequence[tuple[int, float | None, Mapping[str, float]]]


@dataclass(frozen=True, slots=True)
class ReplicationConfig:
    capital_usd: float = PAPER_EQUITY_USD
    leverage_cap: float = 1.0               # exposition brute <= capital : aucun levier
    rebalance_ms: int = 3_600_000           # un réalignement par heure
    reaction_ms: int = 60_000               # délai entre l'observation du portefeuille et l'ordre
    max_snapshot_age_ms: int = 900_000      # portefeuille plus ancien : cible inconnue
    band_fraction: float = 0.02             # écart toléré avant d'agir (part de la valeur du compte)
    min_order_usd: float = MIN_ORDER_VALUE_USD
    taker_fee_bps: float = TAKER_PERP_BPS
    apply_spread: bool = True
    apply_funding: bool = True
    # Une journée ne compte que si le portefeuille du leader était CONNU pendant cette part de ses
    # pas : sinon la réplique ne fait que tenir un portefeuille périmé, ce qui ne mesure pas la stratégie.
    min_target_known_fraction: float = 0.9

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class _Compte:
    """Compte de marge PAPER : liquidités + positions à prix moyen d'entrée."""

    liquidites: float
    positions: dict[str, float] = field(default_factory=dict)       # coin -> quantité signée
    entree: dict[str, float] = field(default_factory=dict)          # coin -> prix moyen d'entrée

    def valeur(self, prix: Mapping[str, float]) -> float:
        return self.liquidites + sum(q * (prix[c] - self.entree[c]) for c, q in self.positions.items())

    def notionnel(self, prix: Mapping[str, float]) -> float:
        return sum(abs(q) * prix[c] for c, q in self.positions.items())

    def traiter(self, coin: str, quantite: float, px: float) -> None:
        """Applique un ordre exécuté à ``px`` ; le PnL de la partie fermée rejoint les liquidités."""
        avant = self.positions.get(coin, 0.0)
        apres = avant + quantite
        if avant == 0.0 or (avant > 0) == (quantite > 0):                      # ouverture ou renfort
            self.entree[coin] = (abs(avant) * self.entree.get(coin, px) + abs(quantite) * px) / abs(apres)
        else:                                                                  # réduction, fermeture, retournement
            ferme = min(abs(quantite), abs(avant))
            self.liquidites += ferme * (px - self.entree[coin]) * (1.0 if avant > 0 else -1.0)
            if apres != 0.0 and (apres > 0) != (avant > 0):
                self.entree[coin] = px
        if abs(apres) < 1e-15:
            self.positions.pop(coin, None)
            self.entree.pop(coin, None)
        else:
            self.positions[coin] = apres


def _cible(portfolio: Portefeuille, instants: np.ndarray, t: int, config: ReplicationConfig,
           ) -> tuple[float, Mapping[str, float]] | None:
    """Dernier portefeuille OBSERVÉ avant ``t - réaction`` (jamais après), s'il est assez récent."""
    index = int(np.searchsorted(instants, t - config.reaction_ms, side="right")) - 1
    if index < 0:
        return None
    ts, nav, positions = portfolio[index]
    if t - ts > config.max_snapshot_age_ms or nav is None or not nav > 0:
        return None
    return float(nav), positions


def _cible_financable_apres_couts(
    *,
    cible_signee_usd: float,
    actuel_signe_usd: float,
    exposition_autres_usd: float,
    equity_usd: float,
    capital_usd: float,
    levier: float,
    cout_bps: float,
) -> float:
    """Borne un ajout ou un retournement pour que le notionnel reste couvert après ses coûts.

    Le compte de marge ne débite pas le notionnel à l'entrée, mais les frais et l'écart diminuent
    immédiatement son equity. Comparer seulement l'exposition à l'equity AVANT ces coûts autorise
    donc un léger levier implicite. La recherche binaire résout le notionnel maximal admissible.
    """
    if cible_signee_usd == 0.0:
        return 0.0
    if (
        not np.isfinite(cout_bps)
        or cout_bps < 0.0
        or not np.isfinite(equity_usd)
        or not np.isfinite(capital_usd)
        or not np.isfinite(levier)
        or equity_usd <= 0.0
        or capital_usd <= 0.0
        or levier <= 0.0
        or levier > 1.0
    ):
        return 0.0

    signe = 1.0 if cible_signee_usd > 0.0 else -1.0
    taux_cout = cout_bps / 10_000.0
    borne_initiale = min(
        abs(cible_signee_usd),
        max(0.0, levier * min(capital_usd, equity_usd) - exposition_autres_usd),
    )

    def admissible(magnitude_usd: float) -> bool:
        cout_usd = abs(signe * magnitude_usd - actuel_signe_usd) * taux_cout
        equity_apres_couts = equity_usd - cout_usd
        if equity_apres_couts <= 0.0:
            return False
        exposition_max = levier * min(capital_usd, equity_apres_couts)
        exposition_cible = exposition_autres_usd + magnitude_usd
        return exposition_cible <= exposition_max

    if admissible(borne_initiale):
        return signe * borne_initiale
    if not admissible(0.0):
        return 0.0

    basse, haute = 0.0, borne_initiale
    for _ in range(64):
        milieu = (basse + haute) / 2.0
        if admissible(milieu):
            basse = milieu
        else:
            haute = milieu
    # Une marge flottante minuscule garde l'invariant strict même après sérialisation/arrondi.
    return signe * max(0.0, basse - max(1e-12, basse * 1e-12))


#: Prix du pas lus a l'indice deja calcule pour la grille (voir ``run_replication``) ; False = ancienne voie.
INDICES_DE_GRILLE = True


def run_replication(
    portfolio: Portefeuille, panel: Any, half_spread_bps: Mapping[str, float],
    config: ReplicationConfig | None = None, *, funding_rates: Mapping[str, np.ndarray] | None = None,
    debut_grille_ms: int | None = None,
    sz_decimals_by_coin: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Rejoue la réplication d'UN leader avec tout le capital.

    ``portfolio`` : ``(ts_ms, valeur_du_compte, {coin: taille})`` triés, portefeuilles COMPLETS.
    ``panel`` : série de prix causale (``ts``, ``column(coin)``, ``at(t, colonne)`` -> NaN si périmé).
    ``funding_rates`` : taux horaire par coin, aligné sur ``panel.ts`` (NaN = inconnu).
    ``sz_decimals_by_coin`` : précision de quantité certifiée par actif. Absente ou invalide,
    toute opportunité d'ordre concernée invalide la mesure économique au lieu de simuler une taille.
    ``debut_grille_ms`` : début imposé de la grille, pour comparer plusieurs réglages sur EXACTEMENT
    les mêmes instants (sinon un délai différent décale la fenêtre et fausse la comparaison).
    """
    config = config or ReplicationConfig()
    funding_rates = funding_rates or {}
    vide = {"status": "UNMEASURABLE", "complete_days": 0, "net_usd_per_day": None, "config": config.as_dict()}
    if not np.isfinite(config.taker_fee_bps) or config.taker_fee_bps < 0.0:
        return {**vide, "reason": "hypothèse de frais invalide"}
    if not np.isfinite(config.leverage_cap) or not 0.0 <= config.leverage_cap <= 1.0:
        return {**vide, "reason": "levier hors contrat x1"}
    if not np.isfinite(config.capital_usd) or config.capital_usd <= 0.0:
        return {**vide, "reason": "capital invalide"}
    if not portfolio or len(getattr(panel, "ts", ())) < 2:
        return {**vide, "reason": "portefeuille ou prix absents"}
    instants = np.array([int(p[0]) for p in portfolio], dtype=np.int64)
    debut = max(int(instants[0]) + config.reaction_ms, int(panel.ts[0]), int(debut_grille_ms or 0))
    fin = min(int(instants[-1]) + config.max_snapshot_age_ms, int(panel.ts[-1]))
    premier = -(-debut // config.rebalance_ms) * config.rebalance_ms
    grille = [int(t) for t in np.arange(premier, fin + 1, config.rebalance_ms, dtype=np.int64)]
    if len(grille) < 2:
        return {**vide, "reason": "fenêtre commune portefeuilles / prix trop courte"}
    grille_np = np.asarray(grille, dtype=np.int64)
    funding_indices = np.searchsorted(panel.ts, grille_np, side="right") - 1
    cible_indices = np.searchsorted(instants, grille_np - config.reaction_ms, side="right") - 1

    colonnes_prix: dict[str, int | None] = {}
    at_one = getattr(panel, "at_one", None)
    at = getattr(panel, "at", None)
    # 25/11/2026 -- L'INDICE DU PAS EST DEJA CONNU. Profil : 1,26 M appels a ``at_one`` = la moitie du temps de la
    # replication ; chacun refaisait ``searchsorted`` pour l'instant du pas, toujours ``grille[k]``, dont l'indice est
    # ``funding_indices[k]``. Meme indice, meme controle de fraicheur (``t - ts[i] > stale_ms`` -> NaN), meme
    # ``float(px[i, colonne])`` : valeurs identiques. L'ancienne voie reste derriere ``INDICES_DE_GRILLE``.
    par_pas = None
    if INDICES_DE_GRILLE and callable(at_one) and hasattr(panel, "px") and hasattr(panel, "stale_ms"):
        bornes = np.clip(funding_indices, 0, len(panel.ts) - 1)
        par_pas = (funding_indices.tolist(),
                   ((funding_indices >= 0) & ((grille_np - panel.ts[bornes]) <= int(panel.stale_ms))).tolist())

    def prix_a(coin: str, t: int, k: int | None = None) -> float:
        if coin not in colonnes_prix:
            colonnes_prix[coin] = panel.column(coin)
        colonne = colonnes_prix[coin]
        if colonne is None:
            return float("nan")
        if par_pas is not None and k is not None:
            if not par_pas[1][k]:
                return float("nan")
            px = float(panel.px[par_pas[0][k], colonne])
            if np.isfinite(px) and px > 0.0:
                return px
            # Une ligne globale peut ne pas contenir de mark pour cet actif. Dans ce cas,
            # demande au panel son dernier prix propre encore frais, comme la voie de référence.
            if callable(at_one):
                return float(at_one(t, colonne))
            if callable(at):
                return float(at(np.asarray([t], dtype=np.int64), colonne)[0])
            return float("nan")
        if callable(at_one):
            return float(at_one(t, colonne))
        if callable(at):
            return float(at(np.asarray([t], dtype=np.int64), colonne)[0])
        return float("nan")

    compte = _Compte(float(config.capital_usd))
    prix: dict[str, float] = {}                     # dernier prix SÛR de chaque coin détenu
    cumul = {"frais": 0.0, "ecart": 0.0, "funding": 0.0, "volume": 0.0}
    n = {"ordres": 0, "refus_min": 0, "refus_min_usd": 0.0, "cible_inconnue": 0,
         "funding_inconnu": 0.0, "funding_connu": 0.0,
         "refus_precision": 0, "refus_precision_usd": 0.0,
         "precision_inconnue": 0, "precision_inconnue_usd": 0.0,
         "exposition_cap_depassee": False, "exposition_mark_inconnue": False,
         "equity_nonpositive": False, "exposition_cap_premier_ts_ms": None,
         "exposition_cap_premier_gross_usd": None, "exposition_cap_premiere_equity_usd": None}
    non_negociables: dict[str, str] = {}
    # 17/11 : notionnel traité PAR COIN. Aucun calcul de PnL n'en dépend ; il sert à confronter la
    # réplication à la capacité mesurée du marché (une minute médiane n'échange que 1,51 fois
    # l'ordre paper sur le coin médian), que le coût « frais + demi-écart » ne voit pas.
    volume_par_coin: dict[str, float] = {}
    points: list[tuple[int, float, bool]] = []      # (instant, valeur du compte, valorisation sûre)
    cible_connue: dict[int, bool] = {}
    expositions: list[float] = []
    exposition_max_usd = 0.0
    exposition_max_ratio = 0.0
    exposition_max_apres_cible_usd = 0.0
    exposition_marquee_max_avant_reequilibrage = 0.0

    def enregistrer_exposition(
        prix_etat: Mapping[str, float] | None = None, *, apres_traitement_cible: bool = False,
        instant_ms: int | None = None,
    ) -> None:
        nonlocal exposition_max_usd, exposition_max_ratio
        nonlocal exposition_max_apres_cible_usd
        prix_etat = prix if prix_etat is None else prix_etat
        gross = compte.notionnel(prix_etat)
        equity = compte.valeur(prix_etat)
        if equity > 0.0:
            ratio = gross / equity
            exposition_max_ratio = max(exposition_max_ratio, ratio)
        else:
            n["equity_nonpositive"] = True
        exposition_max_usd = max(exposition_max_usd, gross)
        if apres_traitement_cible:
            exposition_max_apres_cible_usd = max(exposition_max_apres_cible_usd, gross)
        exposition_autorisee = max(0.0, min(config.capital_usd, equity)) * config.leverage_cap
        tolerance = max(1e-9, config.capital_usd * 1e-10)
        if gross > exposition_autorisee + tolerance:
            if not n["exposition_cap_depassee"]:
                n["exposition_cap_premier_ts_ms"] = int(instant_ms) if instant_ms is not None else None
                n["exposition_cap_premier_gross_usd"] = gross
                n["exposition_cap_premiere_equity_usd"] = equity
            n["exposition_cap_depassee"] = True

    def examiner_prix_entre_reequilibrages(debut_ms: int, fin_ms: int) -> None:
        """Observe chaque timestamp de prix entre deux décisions, sans modifier le compte."""
        if not compte.positions:
            return
        timestamps = np.asarray(panel.ts, dtype=np.int64)
        debut = int(np.searchsorted(timestamps, debut_ms, side="right"))
        fin = int(np.searchsorted(timestamps, fin_ms, side="left"))
        for instant in timestamps[debut:fin]:
            prix_evenement = dict(prix)
            valide = True
            for coin in compte.positions:
                px = prix_a(coin, int(instant))
                if not np.isfinite(px) or px <= 0.0:
                    valide = False
                    n["exposition_mark_inconnue"] = True
                    break
                prix_evenement[coin] = px
            if not valide:
                continue
            exposition_marquee = compte.notionnel(prix_evenement)
            enregistrer_exposition(prix_evenement, instant_ms=int(instant))
            mettre_a_jour_exposition_marquee(exposition_marquee)

    def mettre_a_jour_exposition_marquee(gross: float) -> None:
        nonlocal exposition_marquee_max_avant_reequilibrage
        exposition_marquee_max_avant_reequilibrage = max(
            exposition_marquee_max_avant_reequilibrage, gross
        )
    heures = config.rebalance_ms / 3_600_000.0

    # 25/11/2026 -- ``x != x`` au lieu de ``np.isnan(x)`` : x est ici toujours un ``float`` Python, et les deux ne
    # sont vrais QUE pour NaN (IEEE 754). Meme reponse, sans l'appel de ufunc (~2 M par etude de replication).
    for k, t in enumerate(grille):
        if k > 0:
            examiner_prix_entre_reequilibrages(int(grille[k - 1]), int(t))
        sur = True
        for coin, quantite in compte.positions.items():
            px = prix_a(coin, t, k)
            if k > 0 and config.apply_funding:
                serie = funding_rates.get(coin)
                funding_index = int(funding_indices[k - 1])
                try:
                    taux = (
                        float(serie[funding_index])
                        if serie is not None and 0 <= funding_index < len(serie)
                        else float("nan")
                    )
                except (IndexError, TypeError, ValueError, OverflowError):
                    taux = float("nan")
                notionnel = abs(quantite) * prix[coin]
                if not np.isfinite(taux):
                    n["funding_inconnu"] += notionnel * heures          # jamais supposé nul : compté à part
                    if notionnel > 0.0:
                        sur = False                                     # coût manquant = pas de PnL net mesuré
                else:
                    cout = quantite * prix[coin] * taux * heures         # un long paie un taux positif
                    compte.liquidites -= cout
                    cumul["funding"] += cout
                    n["funding_connu"] += notionnel * heures
            if px != px:
                sur = False                                              # prix périmé : valorisation inconnue
            else:
                prix[coin] = px
        valeur = compte.valeur(prix)
        points.append((t, valeur, sur))
        exposition_courante = compte.notionnel(prix)
        ratio_courant = exposition_courante / valeur if valeur > 0 else float("inf")
        expositions.append(ratio_courant if np.isfinite(ratio_courant) else 0.0)
        mettre_a_jour_exposition_marquee(exposition_courante)
        enregistrer_exposition(instant_ms=int(t))
        cible_index = int(cible_indices[k])
        cible = None
        if cible_index >= 0:
            cible_ts, cible_nav, cible_tailles = portfolio[cible_index]
            if t - int(cible_ts) <= config.max_snapshot_age_ms and cible_nav is not None and cible_nav > 0:
                cible = (float(cible_nav), cible_tailles)
        cible_connue[t] = cible is not None
        if cible is None:
            n["cible_inconnue"] += 1
            continue
        if not sur or valeur <= 0:
            continue
        nav, tailles = cible
        poids: dict[str, float] = {}
        for coin, taille in tailles.items():
            px = prix_a(coin, t, k)
            if px != px:
                non_negociables[coin] = "PRIX_INCONNU"
            elif config.apply_spread and coin not in half_spread_bps:
                non_negociables[coin] = "ECART_INCONNU"                  # coût non mesurable : pas d'ordre
            else:
                poids[coin] = float(taille) * px / nav
                prix[coin] = px
        brut = sum(abs(w) for w in poids.values())
        budget_exposition = min(config.capital_usd, valeur) * config.leverage_cap
        echelle = (
            min(1.0, config.leverage_cap / brut, budget_exposition / (brut * valeur))
            if brut > 0 and valeur > 0
            else 0.0
        )
        bande = config.band_fraction * valeur
        for coin in sorted(set(poids) | set(compte.positions)):
            if coin not in poids and coin in tailles:
                continue                                                 # coin non négociable : on ne force rien
            px = prix.get(coin, float("nan"))
            if px != px:
                continue
            actuel = compte.positions.get(coin, 0.0) * px
            voulu = poids.get(coin, 0.0) * echelle * valeur
            ecart = voulu - actuel
            changement_de_sens = actuel != 0.0 and voulu != 0.0 and (actuel > 0.0) != (voulu > 0.0)
            augmente_exposition = abs(voulu) > abs(actuel)
            if ecart != 0.0 and (changement_de_sens or augmente_exposition):
                demi_ecart_bps = float(half_spread_bps.get(coin, 0.0)) if config.apply_spread else 0.0
                if not np.isfinite(demi_ecart_bps) or demi_ecart_bps < 0.0:
                    non_negociables[coin] = "ECART_INVALIDE"
                    continue
                gross_avant = compte.notionnel(prix)
                equity_avant = compte.valeur(prix)
                voulu = _cible_financable_apres_couts(
                    cible_signee_usd=voulu,
                    actuel_signe_usd=actuel,
                    exposition_autres_usd=max(0.0, gross_avant - abs(actuel)),
                    equity_usd=equity_avant,
                    capital_usd=config.capital_usd,
                    levier=config.leverage_cap,
                    cout_bps=config.taker_fee_bps + demi_ecart_bps,
                )
                ecart = voulu - actuel
            if ecart == 0.0:
                continue
            fermeture_totale = voulu == 0.0 and actuel != 0.0            # toujours permise par la plateforme
            sz_decimals = (sz_decimals_by_coin.get(coin)
                           if isinstance(sz_decimals_by_coin, Mapping) else None)
            if type(sz_decimals) is not int or not 0 <= sz_decimals <= MAX_DECIMALS_PERP:
                non_negociables[coin] = "SZ_DECIMALS_INCONNU"
                n["precision_inconnue"] += 1
                n["precision_inconnue_usd"] += abs(ecart)
                continue
            ecart_demande = ecart
            try:
                # Arrondir la TAILLE CIBLE et recalculer l'ordre depuis la position courante.
                # Arrondir seulement l'écart est incorrect lors d'une réduction : le résidu peut
                # laisser une exposition supérieure à la cible (et au plafond x1).
                taille_cible = arrondir_taille(abs(voulu / px), sz_decimals=sz_decimals)
            except (ArithmeticError, TypeError, ValueError, OverflowError):
                non_negociables[coin] = "SZ_DECIMALS_INVALIDE"
                n["precision_inconnue"] += 1
                n["precision_inconnue_usd"] += abs(ecart)
                continue
            taille_cible_signee = float(np.copysign(taille_cible, voulu)) if voulu != 0.0 else 0.0
            quantite_signee = taille_cible_signee - compte.positions.get(coin, 0.0)
            if quantite_signee == 0.0 and taille_cible == 0.0 and voulu != 0.0:
                n["refus_precision"] += 1
                n["refus_precision_usd"] += abs(ecart_demande)
            if quantite_signee == 0.0:
                continue
            ecart = quantite_signee * px
            fermeture_totale = taille_cible == 0.0 and compte.positions.get(coin, 0.0) != 0.0
            if not fermeture_totale and abs(ecart) < max(config.min_order_usd, bande):
                if abs(ecart_demande) >= bande and abs(ecart_demande) > 0.0:
                    n["refus_min"] += 1                                  # taille arrondie sous le minimum
                    n["refus_min_usd"] += abs(ecart_demande)
                continue
            demi_ecart = float(half_spread_bps.get(coin, 0.0)) if config.apply_spread else 0.0
            frais, cout_ecart = abs(ecart) * config.taker_fee_bps / 1e4, abs(ecart) * demi_ecart / 1e4
            compte.traiter(coin, quantite_signee, px)
            compte.liquidites -= frais + cout_ecart
            cumul["frais"] += frais
            cumul["ecart"] += cout_ecart
            cumul["volume"] += abs(ecart)
            volume_par_coin[coin] = volume_par_coin.get(coin, 0.0) + abs(ecart)
            n["ordres"] += 1
        enregistrer_exposition(apres_traitement_cible=True, instant_ms=int(t))
    # Les points de grille restent pré-ordre pour que les frontières journalières
    # n'attribuent pas une entrée du lendemain à la veille. L'equity terminale vient,
    # elle, du compte après le dernier ordre et ses coûts.
    bilan = _bilan(
        points, expositions, cumul, n, non_negociables, config, cible_connue,
        equity_finale=compte.valeur(prix),
    )
    bilan["volume_usd_par_coin"] = {c: round(v, 4) for c, v in sorted(volume_par_coin.items())}
    bilan["max_gross_exposure_usd"] = exposition_max_usd
    bilan["max_gross_exposure_ratio"] = None if n["equity_nonpositive"] else exposition_max_ratio
    bilan["max_post_rebalance_gross_exposure_usd"] = exposition_max_apres_cible_usd
    bilan["max_marked_gross_exposure_before_rebalance_usd"] = exposition_marquee_max_avant_reequilibrage
    return bilan


def _bilan(points: list[tuple[int, float, bool]], expositions: list[float], cumul: Mapping[str, float],
           n: Mapping[str, Any], non_negociables: Mapping[str, str], config: ReplicationConfig,
           cible_connue: Mapping[int, bool], *, equity_finale: float | None = None) -> dict[str, Any]:
    par_instant = {t: (valeur, sur) for t, valeur, sur in points}
    pas_par_jour = DAY_MS // config.rebalance_ms
    quotidiens: list[float] = []
    jours_comptes: list[int] = []
    jours_sans_cible = 0
    for jour in sorted({t // DAY_MS for t in par_instant}):
        bornes = [jour * DAY_MS + i * config.rebalance_ms for i in range(pas_par_jour + 1)]
        # journée COMPLÈTE : chaque pas présent et valorisé sûrement, ouverture du lendemain comprise
        if not all(t in par_instant and par_instant[t][1] for t in bornes):
            continue
        connus = sum(1 for t in bornes[:-1] if cible_connue.get(t))
        if connus < config.min_target_known_fraction * pas_par_jour:
            jours_sans_cible += 1                     # journée valorisée mais leader non observé : écartée
            continue
        quotidiens.append(par_instant[bornes[-1]][0] - par_instant[bornes[0]][0])
        jours_comptes.append(int(jour))
    serie = np.array([valeur for _, valeur, _ in points], dtype=float)
    duree_jours = max(1e-9, (points[-1][0] - points[0][0]) / DAY_MS)
    funding_total = n["funding_connu"] + n["funding_inconnu"]
    funding_inconnu = float(n["funding_inconnu"]) > 0.0
    precision_inconnue = int(n["precision_inconnue"]) > 0
    exposition_cap_depassee = bool(n["exposition_cap_depassee"])
    exposition_mark_inconnue = bool(n["exposition_mark_inconnue"])
    equity_nonpositive = bool(n["equity_nonpositive"])
    reasons = []
    if precision_inconnue:
        reasons.append("ORDER_SIZE_PRECISION_UNKNOWN")
    if funding_inconnu:
        reasons.append("FUNDING_UNKNOWN")
    if exposition_cap_depassee:
        reasons.append("GROSS_EXPOSURE_CAP_BREACH")
    if exposition_mark_inconnue:
        reasons.append("MARK_PRICE_UNKNOWN_BETWEEN_REBALANCES")
    if equity_nonpositive:
        reasons.append("EQUITY_NON_POSITIVE")
    mesurable = not reasons
    valeur_partielle = float(serie[-1] if equity_finale is None else equity_finale)
    net_partiel = valeur_partielle - config.capital_usd
    return {
        "status": ("UNMEASURABLE_EXPOSURE_CAP" if exposition_cap_depassee
                   else "UNMEASURABLE_EXPOSURE_MARK" if exposition_mark_inconnue
                   else "UNMEASURABLE_EQUITY_NON_POSITIVE" if equity_nonpositive
                   else "UNMEASURABLE_ORDER_SIZE" if precision_inconnue
                   else "UNMEASURABLE_FUNDING" if funding_inconnu else "OK"),
        "reason_codes": reasons,
        "config": config.as_dict(),
        "complete_days": len(quotidiens),
        "daily_net_usd": [round(x, 6) for x in quotidiens] if mesurable else [None] * len(quotidiens),
        "days_utc": jours_comptes,
        "net_usd_per_day": float(np.mean(quotidiens)) if quotidiens and mesurable else None,
        "final_equity_usd": valeur_partielle if mesurable else None,
        "net_total_usd": net_partiel if mesurable else None,
        "partial_equity_excluding_unmeasured_funding_usd": valeur_partielle if funding_inconnu and not precision_inconnue else None,
        "partial_net_excluding_unmeasured_funding_usd": net_partiel if funding_inconnu and not precision_inconnue else None,
        "simulated_equity_before_unknown_order_size_usd": valeur_partielle if precision_inconnue else None,
        "simulated_net_before_unknown_order_size_usd": net_partiel if precision_inconnue else None,
        "exposure_cap_first_observed_at_ms": n["exposition_cap_premier_ts_ms"],
        "observed_gross_at_first_exposure_cap_breach_usd": n["exposition_cap_premier_gross_usd"],
        "observed_equity_at_first_exposure_cap_breach_usd": n["exposition_cap_premiere_equity_usd"],
        "simulated_net_at_first_exposure_cap_breach_usd": (
            float(n["exposition_cap_premiere_equity_usd"]) - config.capital_usd
            if exposition_cap_depassee and n["exposition_cap_premiere_equity_usd"] is not None else None
        ),
        "simulated_equity_before_unknown_exposure_mark_usd": valeur_partielle if exposition_mark_inconnue else None,
        "simulated_net_before_unknown_exposure_mark_usd": net_partiel if exposition_mark_inconnue else None,
        "simulated_equity_before_nonpositive_equity_usd": valeur_partielle if equity_nonpositive else None,
        "simulated_net_before_nonpositive_equity_usd": net_partiel if equity_nonpositive else None,
        "max_drawdown_usd": float((np.maximum.accumulate(serie) - serie).max()),
        "fees_usd": float(cumul["frais"]), "spread_cost_usd": float(cumul["ecart"]),
        "funding_usd": float(cumul["funding"]),
        "turnover_per_day": float(cumul["volume"] / config.capital_usd / duree_jours),
        "orders": int(n["ordres"]),
        "orders_refused_by_venue_minimum": int(n["refus_min"]),
        "orders_refused_by_venue_minimum_usd": float(n["refus_min_usd"]),
        "orders_refused_by_size_precision": int(n["refus_precision"]),
        "orders_refused_by_size_precision_usd": float(n["refus_precision_usd"]),
        "orders_with_unknown_size_precision": int(n["precision_inconnue"]),
        "notional_with_unknown_size_precision_usd": float(n["precision_inconnue_usd"]),
        "days_excluded_leader_unobserved": jours_sans_cible,
        "steps": len(points), "steps_target_unknown": int(n["cible_inconnue"]),
        "steps_valuation_unknown": int(sum(1 for _, _, sur in points if not sur)),
        "mean_gross_exposure": float(np.mean(expositions)) if expositions else 0.0,
        "funding_coverage": float(n["funding_connu"] / funding_total) if funding_total > 0 else None,
        "untradable_coins": dict(sorted(non_negociables.items())),
    }


def decomposer_les_pertes(
    portfolio: Portefeuille, panel: Any, half_spread_bps: Mapping[str, float],
    config: ReplicationConfig | None = None, *, funding_rates: Mapping[str, np.ndarray] | None = None,
    sz_decimals_by_coin: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Même trajectoire, frictions ajoutées une à une : ce que coûte chacune, en USD par jour."""
    config = config or ReplicationConfig()
    ideal = replace(config, reaction_ms=0, taker_fee_bps=0.0, apply_spread=False, apply_funding=False,
                    min_order_usd=0.0, band_fraction=0.0)
    delai = replace(ideal, reaction_ms=config.reaction_ms)
    frais = replace(delai, taker_fee_bps=config.taker_fee_bps, apply_spread=config.apply_spread)
    funding = replace(frais, apply_funding=config.apply_funding)
    etapes = [("sans_friction", ideal), ("avec_delai", delai), ("avec_frais_et_ecart", frais),
              ("avec_funding", funding), ("complet_ordre_minimal_et_bande", config)]
    # mêmes instants pour toutes les variantes : la grille part du réglage complet (délai compris)
    debut_commun = (int(portfolio[0][0]) + config.reaction_ms) if portfolio else None
    resultats = {nom: run_replication(portfolio, panel, half_spread_bps, cfg, funding_rates=funding_rates,
                                      debut_grille_ms=debut_commun,
                                      sz_decimals_by_coin=sz_decimals_by_coin)
                 for nom, cfg in etapes}
    nets = {nom: resultat.get("net_usd_per_day") for nom, resultat in resultats.items()}
    couts: dict[str, float | None] = {}
    for (precedent, _), (nom, _) in zip(etapes, etapes[1:], strict=False):
        connu = nets[precedent] is not None and nets[nom] is not None
        couts[nom] = float(nets[precedent] - nets[nom]) if connu else None
    return {"net_usd_per_day": nets, "cost_usd_per_day": couts, "full": resultats[etapes[-1][0]]}


#: un état de compte est réécrit sur changement, sinon toutes les 5 min : au-delà de deux battements
#: sans nouvelles d'un dex, son portefeuille n'est plus supposé inchangé
FRAICHEUR_ETAT_DEX_MS = 660_000


def portefeuilles_depuis_instantanes(snapshots: Any) -> tuple[dict[str, list], dict[str, int]]:
    """``{compte: [(ts, valeur, {coin: taille}), ...]}`` depuis des instantanés certifiés.

    Un compte a un état PAR DEX (le dex principal et chaque dex HIP-3) : son portefeuille entier est
    leur réunion. À chaque instant observé, l'état le plus récent de chaque dex est repris s'il est
    encore frais ; un dex déjà observé mais devenu muet rend le portefeuille INCOMPLET, donc inconnu
    (jamais complété par un état périmé). Tant qu'un dex n'a encore jamais été observé pour un compte,
    seul le dex principal est connu : c'est le régime des instantanés d'avant le suivi multi-dex.
    """
    etats: dict[str, dict[str, dict[int, tuple[float | None, dict[str, float]]]]] = {}
    rejets: dict[str, int] = {}
    for snap in snapshots:
        compte, ts, positions = str(snap.get("vault") or "").lower(), snap.get("ts_ms"), snap.get("positions")
        if not compte or type(ts) is not int or ts <= 0 or not isinstance(positions, list):
            rejets["instantane_invalide"] = rejets.get("instantane_invalide", 0) + 1
            continue
        tailles: dict[str, float] = {}
        try:
            for position in positions:
                taille = float(position["szi"])
                if not np.isfinite(taille) or not position.get("coin"):
                    raise ValueError
                tailles[str(position["coin"])] = taille
        except (KeyError, TypeError, ValueError):
            rejets["position_illisible"] = rejets.get("position_illisible", 0) + 1
            continue
        nav = snap.get("nav_usd")
        nav = float(nav) if isinstance(nav, (int, float)) and not isinstance(nav, bool) and np.isfinite(nav) else None
        etats.setdefault(compte, {}).setdefault(str(snap.get("dex") or ""), {}).setdefault(ts, (nav, tailles))
    sortie: dict[str, list] = {}
    for compte in sorted(etats):
        principal = etats[compte].get("")
        if not principal:
            rejets["compte_sans_dex_principal"] = rejets.get("compte_sans_dex_principal", 0) + 1
            continue
        series = {dex: np.array(sorted(etat), dtype=np.int64) for dex, etat in etats[compte].items()}
        instants = sorted({int(t) for serie in series.values() for t in serie})
        portefeuille: list[tuple[int, float | None, dict[str, float]]] = []
        for t in instants:
            valeur: float | None = 0.0
            total: dict[str, float] = {}
            complet = True
            for dex, serie in series.items():
                index = int(np.searchsorted(serie, t, side="right")) - 1
                if index < 0:
                    if dex == "":
                        complet = False                      # dex principal pas encore observé : rien à répliquer
                        break
                    continue                                  # dex jamais encore observé : régime dex principal seul
                dernier = int(serie[index])
                if t - dernier > FRAICHEUR_ETAT_DEX_MS:
                    complet = False
                    rejets["portefeuille_incomplet_dex_muet"] = rejets.get("portefeuille_incomplet_dex_muet", 0) + 1
                    break
                nav, tailles = etats[compte][dex][dernier]
                valeur = None if valeur is None or nav is None else valeur + nav
                for coin, taille in tailles.items():
                    total[coin] = total.get(coin, 0.0) + taille
            if complet:
                portefeuille.append((t, valeur, total))
        if portefeuille:
            sortie[compte] = portefeuille
    return sortie, rejets


def instantanes_complets(snapshots: Any) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Instantanés de portefeuille ENTIER (dex réunis), au format des instantanés de vault.

    Le premier instantané où un dex HIP-3 d'un compte entre dans le suivi porte ``perimetre_change`` :
    ses positions existaient déjà ; les lire comme des ouvertures fabriquerait un faux signal."""
    lignes = list(snapshots)
    premiere_vue: dict[str, dict[str, int]] = {}
    for snap in lignes:
        compte, ts, dex = str(snap.get("vault") or "").lower(), snap.get("ts_ms"), str(snap.get("dex") or "")
        if compte and dex and type(ts) is int and ts > 0:
            connus = premiere_vue.setdefault(compte, {})
            connus[dex] = min(ts, connus.get(dex, ts))
    portefeuilles, rejets = portefeuilles_depuis_instantanes(lignes)
    sortie: list[dict[str, Any]] = []
    for compte, serie in portefeuilles.items():
        en_attente = sorted(premiere_vue.get(compte, {}).values())   # instants où un dex entre dans le suivi
        for rang, (ts, nav, tailles) in enumerate(serie):
            change = rang > 0 and any(entree <= ts for entree in en_attente)
            en_attente = [entree for entree in en_attente if entree > ts]   # ces dex sont désormais dans le périmètre
            sortie.append({"vault": compte, "ts_ms": ts, "nav_usd": nav, "perimetre_change": bool(change),
                           "positions": [{"coin": coin, "szi": taille} for coin, taille in sorted(tailles.items())]})
    return sortie, rejets


def synthese_replication(par_leader: Mapping[str, Mapping[str, Any]], config: ReplicationConfig | None = None, *,
                         min_days: int = 20, bootstrap_samples: int = 2_000, seed: int = 20_261_111) -> dict[str, Any]:
    """Résultat d'ensemble : le capital PAPER canonique confié à UN leader, moyenne sur les leaders.

    L'incertitude est tirée par JOURNÉE (toutes les répliques d'un même jour bougent ensemble : les
    compter comme indépendantes gonflerait la précision). Règles fixées avant la mesure : moins de
    ``min_days`` journées distinctes -> MORE_DATA ; intervalle entièrement négatif -> REJECTED ;
    entièrement positif ET funding couvert à 95 % -> PROMISING ; sinon MORE_DATA.
    """
    config = config or ReplicationConfig()
    par_jour: dict[int, list[float]] = {}
    for resultat in par_leader.values():
        complet = resultat["full"]
        if complet.get("status") != "OK":
            continue
        for jour, net in zip(complet.get("days_utc") or (), complet.get("daily_net_usd") or (), strict=True):
            par_jour.setdefault(int(jour), []).append(float(net))
    base = {"hypothesis": H_REPLICATION_PAPER, "economically_proven": False, "leaders": len(par_leader),
            "leaders_measured": sum(1 for r in par_leader.values()
                                    if r["full"].get("status") == "OK" and r["full"].get("complete_days")),
            "distinct_days": len(par_jour), "leader_days": sum(len(v) for v in par_jour.values())}
    if not par_jour:
        return {**base, "status": "MORE_DATA", "reason": "aucune journée complète mesurable",
                "net_usd_per_day": None, "interval_95": None}
    moyennes = np.array([np.mean(v) for _, v in sorted(par_jour.items())], dtype=float)
    rng = np.random.default_rng(seed)
    tirages = moyennes[rng.integers(0, moyennes.size, size=(bootstrap_samples, moyennes.size))].mean(axis=1)
    bas, haut = (float(np.quantile(tirages, 0.025)), float(np.quantile(tirages, 0.975))) if moyennes.size > 1 \
        else (float("nan"), float("nan"))
    couvertures = [r["full"]["funding_coverage"] for r in par_leader.values() if r["full"].get("funding_coverage") is not None]
    couverture = float(np.mean(couvertures)) if couvertures else None
    couts: dict[str, float] = {}
    for nom in ("avec_delai", "avec_frais_et_ecart", "avec_funding", "complet_ordre_minimal_et_bande"):
        valeurs = [r["cost_usd_per_day"][nom] for r in par_leader.values() if r["cost_usd_per_day"].get(nom) is not None]
        if valeurs:
            couts[nom] = float(np.mean(valeurs))
    net = float(moyennes.mean())
    corps = {**base, "net_usd_per_day": net, "interval_95": (bas, haut), "funding_coverage": couverture,
             "net_bps_per_day_on_capital": net / config.capital_usd * 1e4, "mean_cost_usd_per_day": couts,
             "share_positive_days": float((moyennes > 0).mean())}
    if len(par_jour) < min_days:
        return {**corps, "status": "MORE_DATA",
                "reason": f"{len(par_jour)} journée(s) distincte(s) mesurée(s) ; il en faut au moins {min_days}"}
    if haut <= 0:
        return {**corps, "status": "REJECTED", "reason": "résultat net négatif après coûts sur toute la plage de confiance"}
    if bas > 0 and couverture is not None and couverture >= 0.95:
        return {**corps, "status": "PROMISING",
                "reason": "net positif après frais, écart, funding et ordre minimal ; à confirmer hors échantillon"}
    return {**corps, "status": "MORE_DATA",
            "reason": "intervalle à cheval sur zéro, ou funding insuffisamment couvert pour conclure"}


__all__ = ["FRAICHEUR_ETAT_DEX_MS", "H_REPLICATION_350", "H_REPLICATION_PAPER", "ReplicationConfig", "decomposer_les_pertes",
           "instantanes_complets", "portefeuilles_depuis_instantanes",
           "run_replication", "synthese_replication"]
