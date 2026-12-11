"""Microstructure de marché — algorithmes PURS, testés (avec données synthétiques). Exécution du
backlog : order_flow_imbalance (IDEA-11), kyle_lambda (IDEA-14), vpin (IDEA-13),
lee_ready_sign (IDEA-19), slippage_from_depth (IDEA-55). Ces fonctions n'ont besoin de données L2/
tick que pour TOURNER en prod ; elles sont construites et vérifiées ici. Aucun ordre.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True, slots=True)
class OrderFlowImbalanceReceipt:
    status: str
    value: float | None
    reason: str


def order_flow_imbalance_receipt(bid_p, bid_s, ask_p, ask_s) -> OrderFlowImbalanceReceipt:
    """Return measured OFI or a reasoned unknown; malformed snapshots never become zero pressure."""
    vectors = (bid_p, bid_s, ask_p, ask_s)
    try:
        lengths = tuple(len(values) for values in vectors)
    except TypeError:
        return OrderFlowImbalanceReceipt("INCONNU", None, "INVALID_VECTOR")
    if len(set(lengths)) != 1:
        return OrderFlowImbalanceReceipt("INCONNU", None, "LENGTH_MISMATCH")
    if lengths[0] < 2:
        return OrderFlowImbalanceReceipt("INCONNU", None, "INSUFFICIENT_SNAPSHOTS")

    snapshots: list[tuple[float, float, float, float]] = []
    for i in range(lengths[0]):
        raw = tuple(values[i] for values in vectors)
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in raw):
            return OrderFlowImbalanceReceipt("INCONNU", None, "INVALID_VALUE_TYPE")
        try:
            values = tuple(float(value) for value in raw)
        except OverflowError:
            return OrderFlowImbalanceReceipt("INCONNU", None, "NON_FINITE_VALUE")
        if not all(math.isfinite(value) for value in values):
            return OrderFlowImbalanceReceipt("INCONNU", None, "NON_FINITE_VALUE")
        bid_price, bid_size, ask_price, ask_size = values
        if bid_price <= 0.0 or ask_price <= 0.0:
            return OrderFlowImbalanceReceipt("INCONNU", None, "INVALID_PRICE")
        if bid_size <= 0.0 or ask_size <= 0.0:
            return OrderFlowImbalanceReceipt("INCONNU", None, "INVALID_SIZE")
        if bid_price > ask_price:
            return OrderFlowImbalanceReceipt("INCONNU", None, "CROSSED_BOOK")
        snapshots.append(values)

    ofi = 0.0
    for previous, current in zip(snapshots, snapshots[1:]):
        bid_p0, bid_s0, ask_p0, ask_s0 = previous
        bid_p1, bid_s1, ask_p1, ask_s1 = current
        if bid_p1 > bid_p0:
            ofi += bid_s1
        elif bid_p1 == bid_p0:
            ofi += bid_s1 - bid_s0
        else:
            ofi -= bid_s0
        if ask_p1 > ask_p0:
            ofi += ask_s0
        elif ask_p1 == ask_p0:
            ofi -= ask_s1 - ask_s0
        else:
            ofi -= ask_s1
    if not math.isfinite(ofi):
        return OrderFlowImbalanceReceipt("INCONNU", None, "NON_FINITE_RESULT")
    return OrderFlowImbalanceReceipt("OK", ofi, "")


def order_flow_imbalance(bid_p, bid_s, ask_p, ask_s) -> float:
    """Scalar compatibility API; invalid or incomplete inputs raise instead of returning a fake zero."""
    result = order_flow_imbalance_receipt(bid_p, bid_s, ask_p, ask_s)
    if result.status != "OK" or result.value is None:
        raise ValueError(f"OFI indisponible: {result.reason}")
    return result.value


def kyle_lambda(price_changes, signed_volumes) -> float:
    """Lambda de Kyle : impact-prix par unité de volume signé (pente OLS Δprix ~ volume)."""
    n = min(len(price_changes), len(signed_volumes))
    if n < 2:
        return 0.0
    mx = sum(signed_volumes[:n]) / n
    my = sum(price_changes[:n]) / n
    num = sum((signed_volumes[i] - mx) * (price_changes[i] - my) for i in range(n))
    den = sum((signed_volumes[i] - mx) ** 2 for i in range(n))
    return num / den if den > 0 else 0.0


def vpin(buy_volumes, sell_volumes) -> float:
    """VPIN : toxicité moyenne du flux = moyenne de |achat-vente|/(achat+vente) par bucket."""
    n = min(len(buy_volumes), len(sell_volumes))
    vals = []
    for i in range(n):
        tot = buy_volumes[i] + sell_volumes[i]
        if tot > 0:
            vals.append(abs(buy_volumes[i] - sell_volumes[i]) / tot)
    return sum(vals) / len(vals) if vals else 0.0


def lee_ready_sign(trade_price, mid, *, prev_trade=None) -> int:
    """Sens d'un trade (Lee-Ready) : +1 acheteur agressif, -1 vendeur, tick-rule si au mid."""
    if trade_price > mid:
        return 1
    if trade_price < mid:
        return -1
    if prev_trade is not None:
        if trade_price > prev_trade:
            return 1
        if trade_price < prev_trade:
            return -1
    return 0


def slippage_from_depth(order_size, levels, *, side: str = "BUY") -> float:
    """Slippage (bps) en 'walkant' le carnet. `levels` : [(prix, taille)] du meilleur au pire."""
    if not levels or float(order_size) <= 0:
        return 0.0
    best = float(levels[0][0])
    remaining = float(order_size)
    cost = filled = 0.0
    for price, size in levels:
        take = min(remaining, float(size))
        cost += take * float(price)
        filled += take
        remaining -= take
        if remaining <= 1e-12:
            break
    if filled <= 0 or best <= 0:
        return 0.0
    avg = cost / filled
    slip = (avg - best) / best if str(side).upper() == "BUY" else (best - avg) / best
    return slip * 10000.0
