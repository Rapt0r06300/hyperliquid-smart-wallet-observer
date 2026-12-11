from __future__ import annotations

import math
from copy import copy
from dataclasses import replace
from typing import Any

from hl_observer.instrument_identity import preserve_native_instrument_symbol
from hl_observer.simulation.accounting_truth import first_not_none
from hl_observer.simulation.ledger_integrity import GENESIS_HASH, seal_event
from hl_observer.simulation.paper_event import PaperEvent, PaperEventType
from hl_observer.simulation.paper_ledger_numeric import _finite_positive


class PaperLedgerMarkMixin:
    """Point-in-time valuation and mark evidence shared by PaperLedger."""

    def mark_to_market(
        self: Any,
        marks: dict[str, float],
        *,
        timestamp_ms: int,
        liquidatable_marks: dict[str, float] | None = None,
    ) -> PaperEvent:
        if (
            not isinstance(timestamp_ms, int)
            or isinstance(timestamp_ms, bool)
            or timestamp_ms <= 0
        ):
            raise ValueError("MARK_TIMESTAMP_INVALID")
        previous_mark_ts = self.last_mark_timestamp_ms
        if previous_mark_ts is not None and timestamp_ms < previous_mark_ts:
            raise ValueError("MARK_TIMESTAMP_OUT_OF_ORDER")
        active_mark_keys = {position.coin for position in self.positions.values()}
        active_liquidatable_keys = {
            key
            for position in self.positions.values()
            for key in (
                position.position_id,
                f"{position.coin}:{position.side}",
                position.coin,
            )
        }
        clean_marks: dict[str, float] = {}
        invalid_mark_keys: list[str] = []
        for raw_key, raw_value in marks.items():
            key = str(raw_key)
            if _finite_positive(raw_value):
                clean_marks[key] = float(raw_value)
            elif key in active_mark_keys:
                invalid_mark_keys.append(key)

        clean_liquidatable_marks: dict[str, float] = {}
        invalid_liquidatable_keys: list[str] = []
        for raw_key, raw_value in (liquidatable_marks or {}).items():
            key = str(raw_key)
            if _finite_positive(raw_value):
                clean_liquidatable_marks[key] = float(raw_value)
            elif key in active_liquidatable_keys:
                invalid_liquidatable_keys.append(key)

        if invalid_mark_keys or invalid_liquidatable_keys:
            return self.no_trade(
                coin=None,
                reason="MARK_INPUT_NON_FINITE",
                timestamp_ms=timestamp_ms,
                refs={
                    "invalid_mark_keys": sorted(set(invalid_mark_keys)),
                    "invalid_liquidatable_mark_keys": sorted(
                        set(invalid_liquidatable_keys)
                    ),
                },
            )

        same_timestamp = previous_mark_ts == timestamp_ms
        if same_timestamp:
            if any(
                key in self._last_mark_inputs
                and self._last_mark_inputs[key] != value
                for key, value in clean_marks.items()
            ) or any(
                key in self._last_liquidatable_mark_inputs
                and self._last_liquidatable_mark_inputs[key] != value
                for key, value in clean_liquidatable_marks.items()
            ):
                raise ValueError("MARK_TIMESTAMP_CONFLICT")
            if (
                clean_marks == self._last_mark_inputs
                and clean_liquidatable_marks
                == self._last_liquidatable_mark_inputs
                and self._last_mark_state_fingerprint
                == self._mark_state_fingerprint()
                and self._last_mark_event is not None
            ):
                return self._last_mark_event

        effective_marks = (
            {**self._last_mark_inputs, **clean_marks}
            if same_timestamp
            else clean_marks
        )
        effective_liquidatable_marks = (
            {
                **self._last_liquidatable_mark_inputs,
                **clean_liquidatable_marks,
            }
            if same_timestamp
            else clean_liquidatable_marks
        )

        candidate_positions: dict[str, LedgerPosition] = {}
        unrealized_values: list[float] = []
        missing_mark_ids: list[str] = []
        missing_liquidatable_mark_ids: list[str] = []
        for key, pos in self.positions.items():
            if timestamp_ms < pos.opened_at_ms:
                raise ValueError("MARK_BEFORE_POSITION_OPEN")
            supplied_mark = effective_marks.get(pos.coin)
            if supplied_mark is not None:
                mark_price = supplied_mark
            else:
                # Continuity diagnostics may carry the last observed mark, but
                # the proof interval is no longer eligible for strict PnL.
                missing_mark_ids.append(pos.position_id)
                mark_price = pos.last_mark_price
            has_liquidatable_mark = any(
                mark_key in effective_liquidatable_marks
                for mark_key in (
                    pos.position_id,
                    f"{pos.coin}:{pos.side}",
                    pos.coin,
                )
            )
            if not has_liquidatable_mark:
                missing_liquidatable_mark_ids.append(pos.position_id)
            candidate = replace(
                pos,
                last_mark_price=mark_price,
                last_mark_timestamp_ms=(
                    timestamp_ms if supplied_mark is not None else pos.last_mark_timestamp_ms
                ),
                last_liquidatable_price=_position_mark(
                    pos,
                    effective_liquidatable_marks,
                ),
                last_liquidatable_timestamp_ms=(
                    timestamp_ms
                    if has_liquidatable_mark
                    else pos.last_liquidatable_timestamp_ms
                ),
            )
            unrealized = candidate.unrealized()
            liquidatable_unrealized = candidate.liquidatable_unrealized()
            if not math.isfinite(unrealized) or (
                liquidatable_unrealized is not None
                and not math.isfinite(liquidatable_unrealized)
            ):
                return self.no_trade(
                    coin=None,
                    reason="MARK_ACCOUNTING_NON_FINITE",
                    timestamp_ms=timestamp_ms,
                    refs={"mark_input_status": "REJECTED_NON_FINITE_PNL"},
                )
            candidate_positions[key] = candidate
            unrealized_values.append(unrealized)

        try:
            total = math.fsum(unrealized_values)
        except OverflowError:
            total = math.inf
        unrealized_total = total
        cash = float(first_not_none(self.cash_balance_usdc, 0.0))
        try:
            equity = math.fsum((cash, unrealized_total))
        except OverflowError:
            equity = math.inf
        high_water = first_not_none(self.high_water_equity_usdc, equity)
        candidate_high_water = max(float(high_water), equity)
        drawdown = max(0.0, candidate_high_water - equity)
        if not all(
            math.isfinite(value)
            for value in (total, unrealized_total, equity, candidate_high_water, drawdown)
        ):
            return self.no_trade(
                coin=None,
                reason="MARK_ACCOUNTING_NON_FINITE",
                timestamp_ms=timestamp_ms,
                refs={"mark_input_status": "REJECTED_NON_FINITE_EQUITY"},
            )
        drawdown_total = drawdown
        candidate_tracker = copy(self.capital_tracker)
        try:
            candidate_tracker.observe(
                collateral_cash_usd=cash,
                positions=tuple(
                    position.capital_input()
                    for position in candidate_positions.values()
                ),
                realized_pnl_usd=cash - self.starting_balance_usdc,
                turnover_usd=self.turnover_usdc,
            )
        except (OverflowError, ValueError):
            return self.no_trade(
                coin=None,
                reason="MARK_ACCOUNTING_NON_FINITE",
                timestamp_ms=timestamp_ms,
                refs={"mark_input_status": "REJECTED_CAPITAL_SNAPSHOT"},
            )

        sorted_missing_ids = sorted(missing_mark_ids)
        event = PaperEvent.create(
            PaperEventType.EQUITY_UPDATED,
            timestamp_ms=timestamp_ms,
            unrealized_pnl_usdc=unrealized_total,
            equity_usdc=equity,
            drawdown_usdc=drawdown_total,
            refs={
                "marks": effective_marks,
                "liquidatable_marks": effective_liquidatable_marks,
                "mark_evidence_complete": not missing_mark_ids,
                "missing_mark_position_ids": sorted_missing_ids,
                "diagnostic_last_mark_fallback_used": bool(missing_mark_ids),
                "missing_liquidatable_mark_position_ids": sorted(
                    missing_liquidatable_mark_ids
                ),
            },
        )
        previous_hash = self.events[-1].event_hash if self.events else GENESIS_HASH
        try:
            seal_event(
                event.to_dict(),
                event_seq=len(self.events) + 1,
                session_id=self.session_id,
                prev_hash=str(previous_hash),
            )
        except (TypeError, ValueError, OverflowError):
            return self.no_trade(
                coin=None,
                reason="MARK_EVENT_INVALID",
                timestamp_ms=timestamp_ms,
                refs={"mark_input_status": "REJECTED_UNSERIALIZABLE_EVENT"},
            )

        # Publish the fully validated state only after both the capital
        # observation and canonical event serialization have succeeded.
        for key, candidate in candidate_positions.items():
            current = self.positions[key]
            current.last_mark_price = candidate.last_mark_price
            current.last_mark_timestamp_ms = candidate.last_mark_timestamp_ms
            current.last_liquidatable_price = candidate.last_liquidatable_price
            current.last_liquidatable_timestamp_ms = (
                candidate.last_liquidatable_timestamp_ms
            )
        self.last_missing_mark_position_ids = tuple(sorted_missing_ids)
        self.current_mark_evidence_complete = not missing_mark_ids
        if missing_mark_ids:
            self.mark_evidence_complete = False
            self.mark_evidence_gap_count += len(missing_mark_ids)
        self.liquidatable_mark_evidence_complete = (
            not missing_liquidatable_mark_ids
        )
        if missing_liquidatable_mark_ids:
            self.liquidatable_mark_gap_count += len(
                missing_liquidatable_mark_ids
            )
        self.unrealized_pnl_usdc = unrealized_total
        self.high_water_equity_usdc = candidate_high_water
        self.drawdown_usdc = drawdown_total
        self.capital_tracker = candidate_tracker
        appended = self._append(event)
        self.last_mark_timestamp_ms = timestamp_ms
        self._last_mark_inputs = effective_marks
        self._last_liquidatable_mark_inputs = effective_liquidatable_marks
        self._last_mark_event = appended
        self._last_mark_state_fingerprint = self._mark_state_fingerprint()
        return appended

    def _mark_state_fingerprint(self: Any) -> tuple[object, ...]:
        return (
            self._cash_balance_exact,
            self._realized_pnl_exact,
            self._fees_paid_exact,
            self._funding_net_exact,
            self._turnover_exact,
            tuple(
                (
                    key,
                    position.coin,
                    position.side,
                    position.quantity,
                    position.average_entry_price,
                    position.last_mark_price,
                    position.last_mark_timestamp_ms,
                    position.last_liquidatable_price,
                    position.last_liquidatable_timestamp_ms,
                    position.leverage_effective,
                    position.leg_notional_usd,
                    position.leg_direction,
                )
                for key, position in sorted(self.positions.items())
            ),
            self.unrealized_pnl_usdc,
            self.high_water_equity_usdc,
            self.mark_evidence_complete,
            self.mark_evidence_gap_count,
            self.current_mark_evidence_complete,
            self.liquidatable_mark_evidence_complete,
            self.liquidatable_mark_gap_count,
        )


def _position_mark(
    position: Any,
    marks: dict[str, float],
) -> float | None:
    for key in (
        position.position_id,
        f"{position.coin}:{position.side}",
        position.coin,
    ):
        value = marks.get(key)
        if _finite_positive(value):
            return float(value)
    return None


__all__ = ["PaperLedgerMarkMixin"]
