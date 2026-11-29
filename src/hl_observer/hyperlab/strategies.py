"""Générateurs HyperLab soumis au périmètre économique canonique."""
from __future__ import annotations

from collections.abc import Mapping

from hl_observer.strategies.active_scope import active_strategy_families, require_active_strategy

from .moteur_paper_unique import PaperIntent

FAMILLES_ACTIVES = tuple(sorted(active_strategy_families()))


def microprice(best_bid: float, bid_sz: float, best_ask: float, ask_sz: float) -> float | None:
    tot = (bid_sz or 0) + (ask_sz or 0)
    if tot <= 0:
        return None
    return (best_bid * ask_sz + best_ask * bid_sz) / tot


def ofi(prev: Mapping, cur: Mapping) -> float:
    """Order Flow Imbalance (Cont) depuis L1 : variation nette de pression bid - ask."""
    d = 0.0
    if cur["bid"] > prev["bid"]:
        d += cur["bid_sz"]
    elif cur["bid"] < prev["bid"]:
        d -= prev["bid_sz"]
    else:
        d += cur["bid_sz"] - prev["bid_sz"]
    if cur["ask"] < prev["ask"]:
        d -= cur["ask_sz"]
    elif cur["ask"] > prev["ask"]:
        d += prev["ask_sz"]
    else:
        d -= cur["ask_sz"] - prev["ask_sz"]
    return d


class CopyVault:
    def generer_intents(self, action: Mapping, *, notionnel_usd: float, ts: float) -> list:
        """action = {venue, symbole, side, prix_ref, poids?}. Miroir de l'action du leader (AUD-075)."""
        require_active_strategy("copy_vault")
        if action.get("side") not in ("buy", "sell"):
            return []
        n = notionnel_usd * float(action.get("poids", 1.0))
        return [PaperIntent("copy_vault", action["venue"], action["symbole"], action["side"],
                            n, action["prix_ref"], ts)]


class LeadLag:
    def generer_intents(self, l1_prev: Mapping, l1_cur: Mapping, *, venue: str, symbole: str,
                        notionnel_usd: float, ts: float, seuil: float = 0.0) -> list:
        require_active_strategy("lead_lag")
        of = ofi(l1_prev, l1_cur)
        mp = microprice(l1_cur["bid"], l1_cur["bid_sz"], l1_cur["ask"], l1_cur["ask_sz"])
        if mp is None or abs(of) <= seuil:
            return []
        side = "buy" if of > 0 else "sell"
        return [PaperIntent("lead_lag", venue, symbole, side, notionnel_usd, mp, ts)]


class CrossVenue:
    def generer_intents(self, mid_a: float | None, mid_b: float | None, *, venue_a: str,
                        venue_b: str, symbole: str, notionnel_usd: float, ts: float,
                        seuil_bps: float = 5.0) -> list:
        """2 jambes au MEME instant : long la venue la moins chere, short la plus chere (AUD-070)."""
        require_active_strategy("cross_venue_dislocation")
        if mid_a is None or mid_b is None:
            return []
        mid = (mid_a + mid_b) / 2.0
        if mid <= 0:
            return []
        ecart_bps = (mid_a - mid_b) / mid * 1e4
        if abs(ecart_bps) < seuil_bps:
            return []
        if mid_a < mid_b:
            return [PaperIntent("cross_venue", venue_a, symbole, "buy", notionnel_usd, mid_a, ts),
                    PaperIntent("cross_venue", venue_b, symbole, "sell", notionnel_usd, mid_b, ts)]
        return [PaperIntent("cross_venue", venue_b, symbole, "buy", notionnel_usd, mid_b, ts),
                PaperIntent("cross_venue", venue_a, symbole, "sell", notionnel_usd, mid_a, ts)]
