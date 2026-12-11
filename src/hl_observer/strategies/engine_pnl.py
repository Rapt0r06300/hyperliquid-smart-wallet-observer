"""DEUX MOTEURS, DEUX PnL — attribution séparée depuis le ledger (2026-07-11).

POURQUOI CE MODULE EXISTE (pistes 12 à 20 du brief).

`strategy_mode.py` étiquette chaque décision. Mais tant que le PnL reste **un seul chiffre**, les
deux moteurs restent confondus dans la seule mesure qui compte. Or ils n'ont RIEN en commun :

  * le GRINDER fait beaucoup d'opérations à petit objectif : il meurt des **frais**. Un coût de
    13 bps sur un objectif de 30 bps mange 43 % de la cible avant même de savoir si on a raison.
  * le SNIPER fait peu d'opérations sur un signal rare : il meurt de la **fraîcheur**. Un signal
    vieux de 60 s n'a plus d'edge, quels que soient les frais.

Additionner leurs PnL, c'est mélanger deux maladies et n'en soigner aucune. Pire : un moteur qui
gagne peut **masquer** un moteur qui saigne. C'est exactement ce qui s'est passé — sauf qu'ici le
Grinder ne tradait pas du tout, ce que personne n'avait vu.

CE QUE CE MODULE FAIT — et rien de plus :
  * il relit le ledger et rend, PAR MOTEUR : PnL net, PnL brut, frais, funding, nombre de trades,
    winrate, profit factor, courbe d'équité.
  * il attribue à `UNKNOWN_LEGACY` tout ce qu'il ne sait pas classer. **Jamais de devinette.**
  * il ne juge pas, il ne décide pas, il n'ouvre rien. Fonction PURE, sans I/O, sans réseau.

RÈGLE DURE : un moteur sans trade rend un bilan VIDE et HONNÊTE (zéro trade, PnL 0), jamais une
absence silencieuse. « Le Grinder n'apparaît pas dans le rapport » et « le Grinder n'a rien fait »
doivent être deux affirmations impossibles à confondre.

Aucun ordre réel. Lecture seule.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from hl_observer.strategies.strategy_mode import (
    GRINDER,
    SNIPER,
    UNKNOWN_LEGACY,
    classify_event,
)

TOUS_LES_MOTEURS = (GRINDER, SNIPER, UNKNOWN_LEGACY)

# Le funding-arb n'ecrit pas des OPEN/CLOSE mais des FUNDING_ARB_*. Un rapport qui ne
# connait que OPEN/CLOSE est AVEUGLE au Grinder -- l'erreur a deja ete commise une fois.
_ACTIONS_PNL = ("CLOSE", "REDUCE", "FUNDING_ARB_CLOSE", "FUNDING_ARB_ACCRUAL")
_ACTIONS_FERMETURE = ("CLOSE", "FUNDING_ARB_CLOSE")
_CHAMPS_IDENTITE_ECONOMIQUE = (
    "paper_action_type", "matched_position_key", "wallet_address", "coin", "leader_side",
    "strategy_mode", "estimated_net_pnl_usdc", "gross_pnl_usdc", "fee_cost_usdc",
    "funding_cost_usdc", "timestamp_ms", "ts_ms", "observed_at_ms", "closed_at_ms",
    "qty", "quantity", "closed_qty", "reduced_qty", "position_size_before",
    "position_size_after", "remaining_qty",
)


def _cle_position(event: Mapping[str, Any]) -> str:
    """Identifiant de la position portee par un evenement (entree comme sortie)."""
    cle = str(event.get("matched_position_key") or "").strip()
    if cle:
        return cle
    wallet = str(event.get("wallet_address") or "").strip()
    coin = str(event.get("coin") or "").strip()
    side = str(event.get("leader_side") or "").strip()
    return f"{wallet}|{coin}|{side}" if (wallet and coin and side) else ""


def _f(value: Any, defaut: float = 0.0) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return defaut
    return x if math.isfinite(x) else defaut


def _finite_net(value: Any) -> float | None:
    """An absent/invalid realized net is unknown, never a zero-dollar trade."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _event_id(event: Mapping[str, Any]) -> str:
    for field_name in ("delta_key", "event_id", "trade_id"):
        value = event.get(field_name)
        if value is not None and not isinstance(value, bool):
            identifier = str(value).strip()
            if identifier:
                return identifier
    return ""


def _economic_signature(event: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """Stable signature of the fields that change attribution or realized economics."""
    return tuple(
        (name, repr(event[name]))
        for name in _CHAMPS_IDENTITE_ECONOMIQUE
        if name in event
    )


def _mark_unmeasurable(bilan: "BilanMoteur", reason: str) -> None:
    bilan.mesurable = False
    if reason not in bilan.motifs_non_mesurables:
        bilan.motifs_non_mesurables.append(reason)


@dataclass(slots=True)
class BilanMoteur:
    """Le bilan d'UN moteur. Vide et honnête si le moteur n'a rien fait."""

    moteur: str
    trades: int = 0
    gagnants: int = 0
    perdants: int = 0
    pnl_net_usdc: float = 0.0
    pnl_brut_usdc: float = 0.0
    frais_usdc: float = 0.0
    funding_usdc: float = 0.0
    reductions: int = 0
    positions_fermees: int = 0
    evenements_mesurables: int = 0
    evenements_incomplets: int = 0
    mesurable: bool = True
    motifs_non_mesurables: list[str] = field(default_factory=list)
    gains_usdc: float = 0.0            # somme des trades gagnants (pour le profit factor)
    pertes_usdc: float = 0.0           # somme |trades perdants|
    courbe_equity: list[float] = field(default_factory=list)

    @property
    def winrate(self) -> float | None:
        """None si aucun trade : on ne rend pas « 0 % » là où il n'y a RIEN à mesurer."""
        return (self.gagnants / self.trades) if self.trades else None

    @property
    def profit_factor(self) -> float | None:
        """Le juge de paix (cf. CLAUDE.md : juger au profit factor, pas au winrate brut).

        None = non mesurable (aucune perte, ou aucun trade). Un PF « infini » sur 1 trade
        gagnant serait un mensonge statistique : on rend None.
        """
        if not self.trades or self.pertes_usdc <= 0.0:
            return None
        return self.gains_usdc / self.pertes_usdc

    @property
    def frais_en_part_du_brut(self) -> float | None:
        """Le diagnostic du GRINDER : quelle fraction du brut les frais dévorent-ils ?

        > 1 signifie que les frais mangent tout le mouvement : la stratégie ne peut pas gagner,
        quelle que soit la qualité du signal.
        """
        if abs(self.pnl_brut_usdc) < 1e-9:
            return None
        return self.frais_usdc / abs(self.pnl_brut_usdc)

    def as_dict(self) -> dict[str, Any]:
        return {
            "moteur": self.moteur,
            "trades": self.trades,
            "gagnants": self.gagnants,
            "perdants": self.perdants,
            "pnl_net_usdc": round(self.pnl_net_usdc, 6) if self.mesurable else None,
            "pnl_net_connu_partiel_usdc": round(self.pnl_net_usdc, 6),
            "pnl_brut_usdc": round(self.pnl_brut_usdc, 6),
            "frais_usdc": round(self.frais_usdc, 6),
            "funding_usdc": round(self.funding_usdc, 6),
            "reductions": self.reductions,
            "positions_fermees": self.positions_fermees,
            "evenements_mesurables": self.evenements_mesurables,
            "evenements_incomplets": self.evenements_incomplets,
            "mesurable": self.mesurable,
            "motifs_non_mesurables": list(self.motifs_non_mesurables),
            "winrate": (round(self.winrate, 4) if self.winrate is not None else None),
            "profit_factor": (round(self.profit_factor, 4)
                              if self.profit_factor is not None else None),
            "frais_en_part_du_brut": (round(self.frais_en_part_du_brut, 4)
                                      if self.frais_en_part_du_brut is not None else None),
            "courbe_equity": [round(x, 6) for x in self.courbe_equity],
        }


def attribuer_pnl_par_moteur(
    ledger_events: Iterable[Mapping[str, Any]] | None,
) -> dict[str, BilanMoteur]:
    """Rend UN bilan par moteur. Les trois moteurs sont TOUJOURS présents, même à zéro.

    Un moteur absent du rapport et un moteur qui n'a rien fait ne doivent jamais se confondre :
    c'est précisément la confusion qui a laissé le Grinder éteint sans que personne le voie.
    """
    bilans: dict[str, BilanMoteur] = {m: BilanMoteur(moteur=m) for m in TOUS_LES_MOTEURS}
    if not ledger_events:
        return bilans

    events = [e for e in ledger_events if isinstance(e, Mapping)]

    cumul: dict[str, float] = {m: 0.0 for m in TOUS_LES_MOTEURS}
    moteur_position_ouverte: dict[str, str] = {}
    identites_pnl: dict[str, tuple[tuple[tuple[str, str], ...], str]] = {}

    for event in events:
        action = str(event.get("paper_action_type") or "").upper()
        cle = _cle_position(event)
        if action in {"OPEN", "INCREASE"}:
            if cle and cle not in moteur_position_ouverte:
                moteur_position_ouverte[cle] = classify_event(event)
            continue
        if action not in _ACTIONS_PNL:
            continue

        # 1) un mode DEJA POSE fait foi (live, apres le correctif "strategy_mode a la source") ;
        # 2) sinon, on herite du moteur de l'ENTREE de cette position (ledger historique) ;
        # 3) sinon seulement : UNKNOWN_LEGACY.
        pose = str(event.get("strategy_mode") or "").upper()
        if pose in bilans:
            moteur = pose
        else:
            moteur = moteur_position_ouverte.get(cle, "")
            if moteur not in bilans:
                moteur = classify_event(event)
        if moteur not in bilans:
            moteur = UNKNOWN_LEGACY
        b = bilans[moteur]

        event_id = _event_id(event)
        signature = _economic_signature(event)
        if not event_id:
            _mark_unmeasurable(b, "ECONOMIC_EVENT_ID_MISSING")
            b.evenements_incomplets += 1
        else:
            precedent = identites_pnl.get(event_id)
            if precedent is not None:
                signature_precedente, moteur_precedent = precedent
                if signature_precedente == signature:
                    continue                    # exact replay: account once
                _mark_unmeasurable(bilans[moteur_precedent], "ECONOMIC_EVENT_ID_CONFLICT")
                _mark_unmeasurable(b, "ECONOMIC_EVENT_ID_CONFLICT")
                bilans[moteur_precedent].evenements_incomplets += 1
                if moteur != moteur_precedent:
                    b.evenements_incomplets += 1
                continue                     # conflicting event cannot rewrite lifecycle or PnL
            identites_pnl[event_id] = (signature, moteur)

        net = _finite_net(event.get("estimated_net_pnl_usdc"))
        if net is None:
            _mark_unmeasurable(b, "REALIZED_NET_PNL_MISSING_OR_INVALID")
            b.evenements_incomplets += 1
            if action in _ACTIONS_FERMETURE and cle:
                moteur_position_ouverte.pop(cle, None)
            continue
        brut = _f(event.get("gross_pnl_usdc"), net)
        # frais de SORTIE uniquement : le cout d'ENTREE est deja dans le prix d'entree
        # (fill_price_includes_spread_slippage_fee_latency). Le compter ici serait le doubler.
        frais = _f(event.get("fee_cost_usdc"))
        funding = _f(event.get("funding_cost_usdc"))

        b.trades += 1
        b.evenements_mesurables += 1
        if action == "REDUCE":
            b.reductions += 1
        if action in _ACTIONS_FERMETURE:
            b.positions_fermees += 1
        b.pnl_net_usdc += net
        b.pnl_brut_usdc += brut
        b.frais_usdc += frais
        b.funding_usdc += funding
        if net > 0:
            b.gagnants += 1
            b.gains_usdc += net
        elif net < 0:
            b.perdants += 1
            b.pertes_usdc += -net

        cumul[moteur] += net
        b.courbe_equity.append(cumul[moteur])
        if action in _ACTIONS_FERMETURE and cle:
            moteur_position_ouverte.pop(cle, None)

    return bilans


def rapport_par_moteur(ledger_events: Iterable[Mapping[str, Any]] | None) -> dict[str, Any]:
    """Rapport sérialisable, prêt pour le dashboard, l'audit ou un export."""
    bilans = attribuer_pnl_par_moteur(ledger_events)
    total_mesurable = all(b.mesurable for b in bilans.values())
    total_net = sum(b.pnl_net_usdc for b in bilans.values()) if total_mesurable else None
    return {
        "moteurs": {m: b.as_dict() for m, b in bilans.items()},
        "pnl_net_total_usdc": round(total_net, 6) if total_net is not None else None,
        "pnl_net_total_connu_partiel_usdc": round(sum(b.pnl_net_usdc for b in bilans.values()), 6),
        "pnl_net_total_mesurable": total_mesurable,
        "trades_total": sum(b.trades for b in bilans.values()),
        # Un moteur a zero trade n'est PAS un moteur sans probleme : c'est un moteur ETEINT,
        # ou dont un verrou est mort. On le dit, au lieu de le laisser passer en silence.
        "moteurs_inactifs": sorted(m for m, b in bilans.items()
                                   if b.trades == 0 and m != UNKNOWN_LEGACY),
        "paper_only": True,
        "real_execution": False,
    }


__all__ = [
    "TOUS_LES_MOTEURS",
    "BilanMoteur",
    "attribuer_pnl_par_moteur",
    "rapport_par_moteur",
]
