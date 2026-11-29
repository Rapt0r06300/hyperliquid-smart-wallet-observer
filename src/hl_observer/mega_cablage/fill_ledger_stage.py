"""[CABLAGE étage F] FILL → LEDGER → PnL : le candidat autorisé est exécuté en paper et comptabilisé au VRAI
ledger d'événements. On compose :
  - simulation.orderbook_execution_simulator.simulate_orderbook_execution : fill contre le carnet (slippage,
    partial/missed, fill_ratio) — un carnet trop mince → MISSED_FILL honnête, jamais un fill fabriqué ;
  - simulation.paper_ledger.PaperLedger : open/increase/reduce/close + mark-to-market, PnL réconcilié
    (equity = start + realized + unrealized − fees + funding).
Le slippage est dans le prix de fill ; les frais sont chargés par le ledger (fee_bps) — pas de double comptage.
Les flips (net opposé qui dépasse la position) sont réduits jusqu'à zéro et le résidu est SIGNALÉ, pas exécuté
en aveugle (le vrai flip-as-two-operations est une pépite dédiée). 0 réseau, 0 ordre réel.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from hl_observer.backtesting.copy_vault_protocol import PAPER_L2_FRESHNESS_MS
from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD
from hl_observer.simulation.orderbook_execution_simulator import simulate_orderbook_execution
from hl_observer.simulation.paper_ledger import PaperLedger
from hl_observer.strategies.active_scope import require_active_strategy


def normaliser_observation_mark(observation: Any, *, decision_ts_ms: int) -> dict[str, Any] | None:
    """Validate a point-in-time mark without assigning timestamps to an un-timestamped price."""
    if not isinstance(observation, Mapping):
        return None
    price = observation.get("price")
    exchange_ts_ms = observation.get("exchange_ts_ms")
    received_ts_ms = observation.get("received_ts_ms")
    source = observation.get("source")
    data_origin = observation.get("data_origin")
    if (isinstance(price, bool) or not isinstance(price, (int, float))
            or not math.isfinite(price) or price <= 0):
        return None
    if (type(exchange_ts_ms) is not int or exchange_ts_ms <= 0
            or type(received_ts_ms) is not int or received_ts_ms <= 0
            or type(decision_ts_ms) is not int or decision_ts_ms <= 0):
        return None
    if not isinstance(source, str) or not source.strip():
        return None
    if not isinstance(data_origin, str) or not data_origin.strip():
        return None
    if exchange_ts_ms > received_ts_ms or received_ts_ms > decision_ts_ms:
        return None
    if decision_ts_ms - received_ts_ms > PAPER_L2_FRESHNESS_MS:
        return None
    return {
        "price": float(price),
        "exchange_ts_ms": exchange_ts_ms,
        "received_ts_ms": received_ts_ms,
        "decision_ts_ms": decision_ts_ms,
        "source": source.strip(),
        "data_origin": data_origin.strip(),
    }


class ExecuteurPaper:
    """Détient un PaperLedger et applique un candidat netté au chemin réel fill→ledger. Suit le côté ouvert par
    coin pour router chaque net vers open/increase/reduce/close. mark-to-market et PnL réconcilié exposés."""

    def __init__(self, *, starting_balance_usdc: float = PAPER_EQUITY_USD, fee_bps: float = 4.5,
                 min_fill_ratio: float = 0.85) -> None:
        require_active_strategy("copy_vault")
        try:
            capital = float(starting_balance_usdc)
            fee = float(fee_bps)
            fill_ratio = float(min_fill_ratio)
        except (TypeError, ValueError) as exc:
            raise ValueError("capital, frais et ratio de fill doivent être numériques") from exc
        if capital != PAPER_EQUITY_USD:
            raise ValueError(f"capital PAPER contractuel: {PAPER_EQUITY_USD:.2f} USD exactement")
        if not math.isfinite(fee) or fee < 0:
            raise ValueError("fee_bps doit être fini et non négatif")
        if not math.isfinite(fill_ratio) or not 0 < fill_ratio <= 1:
            raise ValueError("min_fill_ratio doit être fini dans ]0, 1]")
        self.ledger = PaperLedger(starting_balance_usdc=capital)
        self.fee_bps = fee
        self.min_fill_ratio = fill_ratio
        self._side: dict[str, Any] = {}
        self.execution_costs_complete = True
        self.unmeasured_execution_costs: set[str] = set()
        self.mark_observation_provenance_complete = True
        self.unverified_mark_rejections: set[str] = set()

    def exposition_brute_usdc(self) -> float | None:
        """Open gross exposure at each position's last observed mark; unknown stays unknown."""
        notionals = []
        for position in self.ledger.positions.values():
            value = abs(float(position.quantity) * float(position.last_mark_price))
            if not math.isfinite(value):
                return None
            notionals.append(value)
        return sum(notionals)

    def exposition_coin_usdc(self, coin: str) -> float | None:
        positions = [position for position in self.ledger.positions.values()
                     if position.coin == str(coin).upper()]
        notionals = [abs(float(position.quantity) * float(position.last_mark_price))
                     for position in positions]
        if any(not math.isfinite(value) for value in notionals):
            return None
        return sum(notionals)

    def capital_disponible_usdc(self, *, current_marked_coins: set[str] | None = None) -> float:
        gross = self.exposition_brute_usdc()
        equity = float(self.ledger.equity_usdc)
        positions = tuple(self.ledger.positions.values())
        marked = {str(coin).upper() for coin in current_marked_coins or ()}
        if positions and current_marked_coins is not None and any(
            position.coin not in marked for position in positions
        ):
            return 0.0
        if (gross is None or not math.isfinite(equity)
                or (positions and current_marked_coins is None and not self.ledger.mark_evidence_complete)):
            return 0.0
        return max(0.0, min(PAPER_EQUITY_USD - gross, equity - gross))

    def cash_disponible_usdc(self) -> float:
        cash = self.ledger.cash_balance_usdc
        if cash is None or not math.isfinite(float(cash)):
            return 0.0
        return max(0.0, float(cash))

    def executer(self, candidat: dict[str, Any], *, book: dict[str, Any], mid: float,
                 ts_ms: int, current_marks: Mapping[str, float] | None = None,
                 current_marked_coins: set[str] | None = None,
                 current_mark_observations: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
        require_active_strategy("copy_vault")
        if (isinstance(ts_ms, bool) or not isinstance(ts_ms, int) or ts_ms <= 0
                or not isinstance(candidat, Mapping) or not isinstance(book, Mapping)):
            raise ValueError("EXECUTION_INPUT_INVALID")
        coin = str(candidat.get("coin", "")).upper()
        cote = str(candidat.get("cote", "")).upper()
        try:
            notional = float(candidat.get("notional"))
            mark_mid = float(mid)
        except (TypeError, ValueError):
            ev = self.ledger.no_trade(coin=coin or None, reason="FILL_INVALID", timestamp_ms=ts_ms)
            return {"execute": False, "raison": "FILL_INVALID", "event": ev}
        if (not coin or cote not in {"BUY", "SELL"} or not math.isfinite(mark_mid) or mark_mid <= 0
                or not math.isfinite(notional) or notional <= 0):
            ev = self.ledger.no_trade(coin=coin or None, reason="FILL_INVALID", timestamp_ms=ts_ms)
            return {"execute": False, "raison": "FILL_INVALID", "event": ev}
        verified_mark_observations: dict[str, dict[str, Any]] = {}
        if current_marks is not None:
            supplied_observations = current_mark_observations or {}
            for raw_coin, price in current_marks.items():
                normalized_coin = str(raw_coin).upper()
                evidence = supplied_observations.get(raw_coin, supplied_observations.get(normalized_coin))
                if not isinstance(evidence, Mapping):
                    self.unverified_mark_rejections.add(normalized_coin or "UNKNOWN")
                    continue
                candidate_observation = {**evidence, "price": price}
                validated = normaliser_observation_mark(candidate_observation, decision_ts_ms=ts_ms)
                if validated is None:
                    self.unverified_mark_rejections.add(normalized_coin or "UNKNOWN")
                    continue
                verified_mark_observations[normalized_coin] = validated
            if len(verified_mark_observations) != len(current_marks):
                if self.ledger.positions:
                    self.mark_observation_provenance_complete = False
            current_marked_coins = set(verified_mark_observations)
        else:
            current_marked_coins = None
        if not 0 < notional <= MAX_GROSS_EXPOSURE_USD:
            ev = self.ledger.no_trade(coin=coin, reason="NOTIONAL_DEPASSE_LIMITE",
                                      timestamp_ms=ts_ms)
            return {"execute": False, "raison": "NOTIONAL_DEPASSE_LIMITE", "event": ev}
        current_side = self._side.get(coin)
        wanted_side = "LONG" if cote == "BUY" else "SHORT"
        is_reduction = current_side is not None and current_side != wanted_side
        reversal_remainder = 0.0
        if is_reduction:
            position = self.ledger.positions.get(f"{coin}:{current_side}")
            if position is None or (current_marked_coins is not None
                                    and coin not in {str(x).upper() for x in current_marked_coins}):
                ev = self.ledger.no_trade(coin=coin, reason="REDUCTION_MARK_UNAVAILABLE",
                                          timestamp_ms=ts_ms)
                return {"execute": False, "raison": "REDUCTION_MARK_UNAVAILABLE", "event": ev}
            reducible = abs(float(position.quantity) * float(mid))
            if not math.isfinite(reducible) or reducible <= 0:
                ev = self.ledger.no_trade(coin=coin, reason="REDUCTION_EXPOSURE_UNAVAILABLE",
                                          timestamp_ms=ts_ms)
                return {"execute": False, "raison": "REDUCTION_EXPOSURE_UNAVAILABLE", "event": ev}
            reversal_remainder = max(0.0, notional - reducible)
            notional = min(notional, reducible)
        else:
            available = self.capital_disponible_usdc(current_marked_coins=current_marked_coins)
            fee_reserve = notional * self.fee_bps / 10_000.0
            if notional + fee_reserve > available + 1e-9:
                ev = self.ledger.no_trade(coin=coin, reason="CAPITAL_PAPER_INSUFFISANT",
                                          timestamp_ms=ts_ms)
                return {"execute": False, "raison": "CAPITAL_PAPER_INSUFFISANT", "event": ev,
                        "capital_disponible": available, "reserve_frais": fee_reserve}
        if current_marks is not None:
            marked = set(verified_mark_observations)
            if any(position.coin not in marked for position in self.ledger.positions.values()):
                ev = self.ledger.no_trade(coin=coin, reason="PORTFOLIO_MARK_UNAVAILABLE",
                                          timestamp_ms=ts_ms)
                return {"execute": False, "raison": "PORTFOLIO_MARK_UNAVAILABLE", "event": ev}
        else:
            current_marks = None
        book_ts_ms = book.get("received_ts_ms", book.get("timestamp_ms"))
        if book_ts_ms is not None:
            try:
                numeric_book_ts = float(book_ts_ms)
            except (TypeError, ValueError):
                numeric_book_ts = math.nan
            if not math.isfinite(numeric_book_ts) or numeric_book_ts <= 0:
                ev = self.ledger.no_trade(coin=coin, reason="BOOK_TIMESTAMP_INVALID", timestamp_ms=ts_ms)
                return {"execute": False, "raison": "BOOK_TIMESTAMP_INVALID", "event": ev}
            if numeric_book_ts > ts_ms:
                ev = self.ledger.no_trade(coin=coin, reason="BOOK_TIMESTAMP_FUTURE", timestamp_ms=ts_ms)
                return {"execute": False, "raison": "BOOK_TIMESTAMP_FUTURE", "event": ev}
        book_age_ms = (
            max(0, int(ts_ms) - int(numeric_book_ts))
            if book_ts_ms is not None
            else None
        )
        fill = simulate_orderbook_execution(
            side="BUY" if cote == "BUY" else "SELL", notional_usdc=notional, mid_price=mark_mid,
            asks=tuple(book.get("asks", ())), bids=tuple(book.get("bids", ())),
            fee_bps=self.fee_bps,
            min_fill_ratio=self.min_fill_ratio,
            latency_ms=int(candidat.get("latency_ms", 0)),
            book_age_ms=book_age_ms,
            max_book_age_ms=candidat.get("max_book_age_ms"),
            latency_cost_bps=candidat.get("latency_cost_bps"),
            adverse_selection_bps=candidat.get("adverse_selection_bps"),
            residual_impact_bps=candidat.get("residual_impact_bps"),
        )
        if not fill.replay_safe:
            self.execution_costs_complete = False
            self.unmeasured_execution_costs.update(fill.unmeasured_costs)
            if book_age_ms is None or candidat.get("max_book_age_ms") is None:
                self.unmeasured_execution_costs.add("book_freshness")
        if fill.missed or fill.average_fill_price is None or fill.filled_notional_usdc <= 0:
            ev = self.ledger.no_trade(coin=coin, reason=fill.reason, timestamp_ms=ts_ms)
            return {"execute": False, "raison": fill.reason, "fill": fill, "event": ev,
                    "fill_ratio": fill.fill_ratio}
        fill_price = float(
            fill.economic_fill_price
            if fill.replay_safe and fill.economic_fill_price is not None
            else fill.average_fill_price
        )
        filled = float(fill.filled_notional_usdc)
        cur = self._side.get(coin)
        want = wanted_side
        residu_flip = 0.0
        if cur is None or cur == want:
            gross_before = self.exposition_brute_usdc()
            current_equity = float(self.ledger.equity_usdc)
            fee_estimate = filled * self.fee_bps / 10_000.0
            qty_at_mid = filled / fill_price
            immediate_unrealized = ((mark_mid - fill_price) * qty_at_mid
                                    if want == "LONG" else (fill_price - mark_mid) * qty_at_mid)
            resulting_gross = (gross_before + qty_at_mid * mark_mid
                               if gross_before is not None else math.inf)
            resulting_equity = current_equity + immediate_unrealized - fee_estimate
            if (not math.isfinite(resulting_gross) or not math.isfinite(resulting_equity)
                    or resulting_gross > min(MAX_GROSS_EXPOSURE_USD, resulting_equity) + 1e-9
                    or self.cash_disponible_usdc() + 1e-9 < fee_estimate):
                ev = self.ledger.no_trade(coin=coin, reason="CAPITAL_PAPER_INSUFFISANT",
                                          timestamp_ms=ts_ms)
                return {"execute": False, "raison": "CAPITAL_PAPER_INSUFFISANT", "fill": fill,
                        "event": ev, "exposition_apres": resulting_gross,
                        "equity_apres_couts": resulting_equity}
            # A position in this perpetual-market replay may cross a funding
            # settlement. Until the replay supplies verified coverage for the
            # whole holding interval, zero funding is an unknown, not a fact.
            self.ledger.funding_evidence_complete = False
            ev = self.ledger.open_position(coin=coin, side=want, notional_usdc=filled,
                                           fill_price=fill_price, timestamp_ms=ts_ms, fee_bps=self.fee_bps)
            self._side[coin] = want
            action = "OPEN" if cur is None else "INCREASE"
            if current_marks is not None:
                self.marquer(
                    {key: value["price"] for key, value in verified_mark_observations.items()},
                    ts_ms=ts_ms,
                    observations=verified_mark_observations,
                )
        else:
            pos = self.ledger.positions.get(f"{coin}:{cur}")
            qty_demandee = filled / fill_price
            qty_pos = float(pos.quantity) if pos is not None else 0.0
            qty_reduce = min(qty_demandee, qty_pos)
            residu_flip = round(max(reversal_remainder, max(0.0, qty_demandee - qty_pos) * fill_price), 8)
            ev = self.ledger.reduce_or_close(coin=coin, side=cur, quantity=qty_reduce,
                                             fill_price=fill_price, timestamp_ms=ts_ms, fee_bps=self.fee_bps)
            action = "REDUCE_OR_CLOSE"
            if f"{coin}:{cur}" not in self.ledger.positions:
                self._side[coin] = None
        return {"execute": True, "action": action, "fill": fill, "event": ev,
                "fill_price": fill_price, "filled_notional": filled, "residu_flip_non_execute": residu_flip}

    def marquer(self, marks: dict[str, float], *, ts_ms: int,
                observations: Mapping[str, Mapping[str, Any]] | None = None) -> Any:
        verified_marks: dict[str, float] = {}
        supplied = observations or {}
        for raw_coin, price in marks.items():
            coin = str(raw_coin).upper()
            evidence = supplied.get(raw_coin, supplied.get(coin))
            if not isinstance(evidence, Mapping):
                self.unverified_mark_rejections.add(coin or "UNKNOWN")
                continue
            validated = normaliser_observation_mark({**evidence, "price": price}, decision_ts_ms=ts_ms)
            if validated is None:
                self.unverified_mark_rejections.add(coin or "UNKNOWN")
                continue
            verified_marks[coin] = validated["price"]
        if (self.ledger.positions and
                (set(verified_marks) != {position.coin for position in self.ledger.positions.values()})):
            self.mark_observation_provenance_complete = False
        return self.ledger.mark_to_market(verified_marks, timestamp_ms=ts_ms)

    def pnl(self) -> dict[str, Any]:
        rec = self.ledger.reconciliation()
        snapshot = self.ledger.snapshot()
        strict_pnl_allowed = bool(snapshot.get("strict_pnl_allowed"))
        economic_pnl_eligible = (
            strict_pnl_allowed and self.execution_costs_complete
            and self.mark_observation_provenance_complete
        )
        evidence = snapshot.get("economic_evidence") or {}
        economic_blockers = []
        if not evidence.get("mark_evidence_complete", False):
            economic_blockers.append("MARK_COVERAGE_INCOMPLETE")
        if not evidence.get("funding_evidence_complete", False):
            economic_blockers.append("FUNDING_COVERAGE_UNVERIFIED")
        if not self.mark_observation_provenance_complete:
            economic_blockers.append("MARK_PROVENANCE_UNVERIFIED")
        if self.unverified_mark_rejections:
            economic_blockers.append("MARK_OBSERVATION_REJECTED")
        if not self.execution_costs_complete:
            economic_blockers.extend(sorted(self.unmeasured_execution_costs))
        return {"equity": self.ledger.equity_usdc, "realized": self.ledger.realized_pnl_usdc,
                "unrealized": self.ledger.unrealized_pnl_usdc, "fees": self.ledger.fees_paid_usdc,
                "drawdown": self.ledger.drawdown_usdc, "reconcilie": bool(rec.ok),
                "economic_pnl_eligible": economic_pnl_eligible,
                "economic_status": "MEASURABLE" if economic_pnl_eligible else "UNMEASURABLE",
                "economic_evidence": evidence,
                "mark_observation_provenance_complete": self.mark_observation_provenance_complete,
                "economic_blockers": sorted(set(economic_blockers)),
                "unmeasured_execution_costs": sorted(self.unmeasured_execution_costs)}


__all__ = ["ExecuteurPaper"]
