from __future__ import annotations

from hl_observer.simulation.funding_payment_tracker import compute_funding_payment_usdc
from hl_observer.simulation.paper_event import PaperEventType
from hl_observer.simulation.paper_ledger import PaperLedger


def test_paper_ledger_open_mark_close_reconciles():
    ledger = PaperLedger(starting_balance_usdc=1000.0)

    opened = ledger.open_position(
        coin="HYPE",
        side="LONG",
        notional_usdc=100.0,
        fill_price=10.0,
        timestamp_ms=1,
        fee_bps=5.0,
    )
    assert opened.event_type == PaperEventType.POSITION_OPENED
    assert ledger.fees_paid_usdc == 0.05
    assert opened.refs["position_id"] == "HYPE:LONG"
    assert opened.refs["fee_accounting"] == "SEPARATE_EVENT"
    assert opened.refs["fee_event_id"] == ledger.events[0].event_id

    ledger.mark_to_market({"HYPE": 11.0}, timestamp_ms=2)
    assert ledger.unrealized_pnl_usdc == 10.0
    assert ledger.equity_usdc == 1009.95

    closed = ledger.reduce_or_close(
        coin="HYPE",
        side="LONG",
        quantity=10.0,
        fill_price=11.0,
        timestamp_ms=3,
        fee_bps=5.0,
    )
    assert closed.event_type == PaperEventType.POSITION_CLOSED
    assert ledger.realized_pnl_usdc == 10.0
    assert ledger.fees_paid_usdc == 0.105
    assert closed.refs["position_id"] == "HYPE:LONG"
    assert closed.refs["fee_event_id"] == ledger.events[-3].event_id
    assert ledger.reconciliation().ok


def test_paper_ledger_ne_fusionne_pas_les_positions_case_sensitive():
    ledger = PaperLedger(starting_balance_usdc=500.0)
    ledger.open_position(
        coin="kPEPE", side="LONG", notional_usdc=100.0, fill_price=1.0,
        timestamp_ms=1, fee_bps=0.0,
    )
    ledger.mark_to_market({"kPEPE": 1.0}, timestamp_ms=1)
    ledger.open_position(
        coin="KPEPE", side="LONG", notional_usdc=100.0, fill_price=1.0,
        timestamp_ms=1, fee_bps=0.0,
    )

    assert set(ledger.positions) == {"kPEPE:LONG", "KPEPE:LONG"}
    assert {position.coin for position in ledger.positions.values()} == {"kPEPE", "KPEPE"}

    closed = ledger.reduce_or_close(
        coin="kPEPE", side="LONG", quantity=100.0, fill_price=1.0,
        timestamp_ms=2, fee_bps=0.0,
    )

    assert closed.event_type == PaperEventType.POSITION_CLOSED
    assert set(ledger.positions) == {"KPEPE:LONG"}


def test_paper_ledger_short_funding_and_no_trade():
    ledger = PaperLedger(starting_balance_usdc=1000.0)
    ledger.open_position(coin="BTC", side="SHORT", notional_usdc=200.0, fill_price=100.0, timestamp_ms=1)
    amount = compute_funding_payment_usdc(side="SHORT", notional_usdc=200.0, funding_rate=0.0001)
    ledger.apply_funding(coin="BTC", side="SHORT", amount_usdc=amount, timestamp_ms=2)
    ledger.mark_to_market({"BTC": 90.0}, timestamp_ms=3)

    assert amount > 0
    assert ledger.funding_net_usdc == amount
    assert ledger.unrealized_pnl_usdc == 20.0
    event = ledger.reduce_or_close(coin="ETH", side="LONG", quantity=1, fill_price=10, timestamp_ms=4)
    assert event.event_type == PaperEventType.NO_TRADE
    assert event.reason == "NO_MATCHING_PAPER_POSITION_FOR_CLOSE"



def test_open_position_rejects_quantity_notional_mismatch_without_economic_mutation():
    ledger = PaperLedger(starting_balance_usdc=1000.0)
    event = ledger.open_position(
        coin="BTC",
        side="LONG",
        notional_usdc=100.0,
        quantity=2.0,
        fill_price=100.0,
        timestamp_ms=1,
    )
    assert event.event_type == PaperEventType.NO_TRADE
    assert event.reason == "FILL_NOTIONAL_MISMATCH"
    assert ledger.positions == {}
    assert ledger.fees_paid_usdc == 0.0
    assert ledger.turnover_usdc == 0.0


def test_paper_ledger_refuses_reopening_above_capital_remaining_after_realized_loss():
    ledger = PaperLedger(starting_balance_usdc=100.0)
    opened = ledger.open_position(
        coin="BTC", side="LONG", notional_usdc=100.0, fill_price=100.0,
        timestamp_ms=1, fee_bps=0.0,
    )
    closed = ledger.reduce_or_close(
        coin="BTC", side="LONG", quantity=1.0, fill_price=50.0,
        timestamp_ms=2, fee_bps=0.0,
    )

    assert opened.event_type == PaperEventType.POSITION_OPENED
    assert closed.event_type == PaperEventType.POSITION_CLOSED
    assert ledger.cash_balance_usdc == 50.0
    rejected = ledger.open_position(
        coin="ETH", side="LONG", notional_usdc=100.0, fill_price=100.0,
        timestamp_ms=3, fee_bps=0.0,
    )

    assert rejected.event_type == PaperEventType.NO_TRADE
    assert rejected.reason == "CAPITAL_AVAILABLE_EXCEEDED"
    assert ledger.positions == {}
    assert ledger.capital_snapshot().gross_exposure_usd == 0.0
    assert ledger.capital_snapshot().free_cash_usd == 50.0


def test_paper_ledger_refuses_simultaneous_positions_above_account_equity():
    ledger = PaperLedger(starting_balance_usdc=100.0)
    first = ledger.open_position(
        coin="BTC", side="LONG", notional_usdc=60.0, fill_price=100.0,
        timestamp_ms=1, fee_bps=0.0,
    )
    ledger.mark_to_market({"BTC": 100.0}, timestamp_ms=2)
    second = ledger.open_position(
        coin="ETH", side="LONG", notional_usdc=50.0, fill_price=100.0,
        timestamp_ms=2, fee_bps=0.0,
    )

    assert first.event_type == PaperEventType.POSITION_OPENED
    assert second.event_type == PaperEventType.NO_TRADE
    assert second.reason == "CAPITAL_AVAILABLE_EXCEEDED"
    assert ledger.capital_snapshot().gross_exposure_usd == 60.0
    assert ledger.capital_snapshot().free_cash_usd == 40.0


def test_paper_ledger_refuses_new_risk_above_marked_equity_after_unrealized_loss():
    ledger = PaperLedger(starting_balance_usdc=100.0)
    ledger.open_position(
        coin="BTC", side="LONG", notional_usdc=50.0, fill_price=100.0,
        timestamp_ms=1, fee_bps=0.0,
    )
    ledger.mark_to_market({"BTC": 80.0}, timestamp_ms=2)
    ledger.mark_to_market({"BTC": 80.0}, timestamp_ms=3)

    rejected = ledger.open_position(
        coin="ETH", side="LONG", notional_usdc=50.0, fill_price=100.0,
        timestamp_ms=3, fee_bps=0.0,
    )

    assert rejected.event_type == PaperEventType.NO_TRADE
    assert rejected.reason == "CAPITAL_AVAILABLE_EXCEEDED"
    assert ledger.capital_snapshot().gross_exposure_usd == 50.0
    assert ledger.equity_usdc == 90.0


def test_missing_current_mark_cannot_authorize_new_exposure_from_entry_price():
    ledger = PaperLedger(starting_balance_usdc=100.0)
    ledger.open_position(
        coin="BTC", side="LONG", notional_usdc=50.0, quantity=0.5,
        fill_price=100.0, timestamp_ms=1, fee_bps=0.0,
    )
    ledger.mark_to_market({"BTC": 80.0}, timestamp_ms=2)
    ledger.mark_to_market({}, timestamp_ms=3)

    rejected = ledger.open_position(
        coin="ETH", side="LONG", notional_usdc=10.0, fill_price=10.0,
        timestamp_ms=3, fee_bps=0.0,
    )

    assert ledger.equity_usdc == 90.0
    assert rejected.event_type == PaperEventType.NO_TRADE
    assert rejected.reason == "CURRENT_MARK_REQUIRED_BEFORE_OPEN"
    assert set(ledger.positions) == {"BTC:LONG"}


def test_partial_close_keeps_indicative_mark_separate_from_executable_fill():
    ledger = PaperLedger(starting_balance_usdc=100.0)
    ledger.open_position(
        coin="BTC", side="LONG", notional_usdc=50.0, quantity=0.5,
        fill_price=100.0, timestamp_ms=1, fee_bps=0.0,
    )
    ledger.mark_to_market({"BTC": 100.0}, timestamp_ms=2)

    reduced = ledger.reduce_or_close(
        coin="BTC", side="LONG", quantity=0.25, fill_price=90.0,
        indicative_mark_price=95.0, timestamp_ms=3, fee_bps=0.0,
    )

    position = ledger.positions["BTC:LONG"]
    assert reduced.event_type == PaperEventType.POSITION_REDUCED
    assert reduced.price == 90.0
    assert position.last_mark_price == 95.0
    assert position.last_mark_timestamp_ms == 3


def test_missing_current_mark_is_diagnostic_only_and_blocks_strict_pnl():
    ledger = PaperLedger(starting_balance_usdc=1000.0)
    ledger.open_position(
        coin="BTC",
        side="LONG",
        notional_usdc=100.0,
        fill_price=100.0,
        timestamp_ms=1,
    )
    ledger.mark_to_market({}, timestamp_ms=2)
    snapshot = ledger.snapshot()
    assert snapshot["economic_evidence"]["mark_evidence_complete"] is False
    assert snapshot["economic_evidence"]["mark_evidence_gap_count"] == 1
    assert snapshot["strict_pnl_allowed"] is False
    assert ledger.unrealized_pnl_usdc == 0.0


def test_identified_funding_settlement_is_exactly_once():
    ledger = PaperLedger(starting_balance_usdc=1000.0)
    first = ledger.apply_funding(
        coin="BTC",
        side="LONG",
        amount_usdc=1.25,
        timestamp_ms=10,
        refs={"funding_settlement_id": "BTC:10"},
    )
    duplicate = ledger.apply_funding(
        coin="BTC",
        side="LONG",
        amount_usdc=1.25,
        timestamp_ms=11,
        refs={"funding_settlement_id": "BTC:10"},
    )
    assert first.event_type == PaperEventType.FUNDING_RECEIVED
    assert duplicate.event_type == PaperEventType.NO_TRADE
    assert duplicate.reason == "DUPLICATE_FUNDING_SETTLEMENT"
    assert ledger.funding_net_usdc == 1.25
    assert ledger.cash_balance_usdc == 1001.25
    snapshot = ledger.snapshot()
    assert snapshot["economic_evidence"]["funding_evidence_complete"] is True
    assert snapshot["economic_evidence"]["identified_funding_settlement_count"] == 1


def test_unidentified_funding_remains_visible_but_cannot_certify_pnl():
    ledger = PaperLedger(starting_balance_usdc=1000.0)
    ledger.apply_funding(
        coin="BTC",
        side="SHORT",
        amount_usdc=0.5,
        timestamp_ms=10,
    )
    assert ledger.funding_net_usdc == 0.5
    snapshot = ledger.snapshot()
    assert snapshot["economic_evidence"]["funding_evidence_complete"] is False
    assert snapshot["strict_pnl_allowed"] is False
