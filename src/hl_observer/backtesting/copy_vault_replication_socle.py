"""Socle de la réplication lente PAPER : réglages, compte, cibles finançables, somme exacte, bilan.

10/12/2026 : extrait tel quel de ``copy_vault_replication_paper`` (le fichier dépassait 800 lignes) ;
tous ces noms restent importables depuis ce module-là (ré-export). Résultat exploratoire, aucun ordre.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from hl_observer.backtesting.copy_vault_protocol import PAPER_EQUITY_USD
from hl_observer.fees.hyperliquid_fees import MIN_ORDER_VALUE_USD, TAKER_PERP_BPS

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
    # 10/12/2026 -- conformité x1 PAR CONSTRUCTION (pré-enregistrée le 10/12 à 11:22, AVANCEMENT_OBJECTIF.md).
    # Viser EXACTEMENT 100 % du plafond faisait franchir x1 au moindre mouvement favorable entre deux réalignements
    # (89 leaders sur 178). ``marge_plafond`` : la cible est (1 - marge) du plafond. ``seuil_garde`` (None = pas de
    # garde) : entre deux réalignements, dès que l'exposition brute dépasse cette part de l'exposition permise à un
    # instant de prix observé, un ordre réduit chaque ligne vers la cible ; il est servi à l'instant observé SUIVANT
    # (jamais au prix qui l'a déclenché, souvent un sommet d'une minute), en preneur ; une réduction sous l'ordre
    # minimal ferme la ligne. Le contrôle x1 n'est pas affaibli. Par défaut : comportement inchangé.
    marge_plafond: float = 0.0
    seuil_garde: float | None = None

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


def _somme_comme_python(termes: Sequence[np.ndarray]) -> np.ndarray:
    """Pour chaque position i : EXACTEMENT ``sum(float(t[i]) for t in termes)`` de Python, au bit et au signe près.

    10/12/2026 -- mesuré sur vraies données : une addition pas à pas différait d'un ulp (102.46914 contre
    102.46914000000001) car ``sum()`` de Python (3.12+) additionne les flottants avec une compensation de Neumaier
    (CPython ``builtin_sum_impl``) : premier terme ajouté à l'entier 0, puis ``t = f + x`` et ``c += (f - t) + x`` si
    ``|f| >= |x|`` sinon ``(x - t) + f`` ; à la fin ``f + c`` si ``c`` est non nul et fini."""
    f = 0.0 + np.asarray(termes[0], dtype=np.float64)
    c = np.zeros_like(f)
    with np.errstate(invalid="ignore", over="ignore"):
        for terme in termes[1:]:
            x = np.asarray(terme, dtype=np.float64)
            total = f + x
            c = c + np.where(np.abs(f) >= np.abs(x), (f - total) + x, (x - total) + f)
            f = total
        return np.where((c != 0.0) & np.isfinite(c), f + c, f)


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
        "orders_guard": int(n["ordres_garde"]),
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
