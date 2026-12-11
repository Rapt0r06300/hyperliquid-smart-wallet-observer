from __future__ import annotations

import pytest

from hl_observer.paper_trading.paper_engine import (
    PaperEngine,
    PaperEngineConfig,
    PaperPosition,
)


def _engine_with_two_positions() -> PaperEngine:
    engine = PaperEngine(
        config=PaperEngineConfig(
            max_position_usdt=100.0,
            max_total_margin_usdt=100.0,
        )
    )
    engine.restore_position(
        PaperPosition(
            position_id="restore:btc:1",
            coin="BTC",
            side="LONG",
            quantity=0.5,
            entry_price=100.0,
            notional_usdt=50.0,
            opened_at_ms=1_700_000_000_000,
            source_delta_id="delta:btc:1",
            leader_wallet="0x" + "d" * 40,
        )
    )
    engine.restore_position(
        PaperPosition(
            position_id="restore:eth:1",
            coin="ETH",
            side="SHORT",
            quantity=0.5,
            entry_price=100.0,
            notional_usdt=50.0,
            opened_at_ms=1_700_000_000_000,
            source_delta_id="delta:eth:1",
            leader_wallet="0x" + "d" * 40,
        )
    )
    return engine


def test_mark_to_market_requires_an_explicit_observation_timestamp() -> None:
    engine = PaperEngine()

    with pytest.raises(TypeError):
        engine.mark_to_market({})


def test_mark_to_market_rejects_nonpositive_or_boolean_timestamps() -> None:
    engine = PaperEngine()

    for timestamp in (0, -1, True):
        with pytest.raises(ValueError, match="explicit positive causal timestamp"):
            engine.mark_to_market({}, timestamp_ms=timestamp)


def test_missing_mark_retains_last_indicative_value_but_invalidates_strict_pnl() -> None:
    engine = _engine_with_two_positions()
    first_ts = 1_700_000_000_010
    _, first_unrealized, _ = engine.mark_to_market(
        {"BTC": 80.0, "ETH": 120.0}, timestamp_ms=first_ts
    )
    assert first_unrealized == pytest.approx(-20.0)

    equity, unrealized, _ = engine.mark_to_market({"BTC": 90.0}, timestamp_ms=first_ts + 1_000)
    snapshot = engine.ledger.snapshot()

    assert equity == pytest.approx(85.0)
    assert unrealized == pytest.approx(-15.0)
    assert snapshot["economic_evidence"]["mark_evidence_complete"] is False
    assert snapshot["strict_pnl_allowed"] is False
    btc = snapshot["positions"]["restore:btc:1"]
    eth = snapshot["positions"]["restore:eth:1"]
    assert btc["last_mark_price"] == 90.0
    assert btc["mark_age_ms"] == 0
    assert eth["last_mark_price"] == 120.0
    assert eth["mark_age_ms"] == 1_000
    assert eth["mark_status"] == "LAST_INDICATIVE_ONLY"


def test_mark_to_market_rejects_old_or_conflicting_marks_and_is_idempotent() -> None:
    engine = _engine_with_two_positions()
    timestamp = 1_700_000_000_200
    first = engine.mark_to_market({"BTC": 120.0, "ETH": 80.0}, timestamp_ms=timestamp)
    mark_event_count = sum(
        event.event_type.value == "PaperEquityUpdated" for event in engine.ledger.events
    )
    high_water = engine.ledger.high_water_equity_usdc

    duplicate = engine.mark_to_market(
        {"BTC": 120.0, "ETH": 80.0}, timestamp_ms=timestamp
    )
    assert duplicate == first
    assert sum(
        event.event_type.value == "PaperEquityUpdated" for event in engine.ledger.events
    ) == mark_event_count

    with pytest.raises(ValueError, match="MARK_TIMESTAMP_OUT_OF_ORDER"):
        engine.mark_to_market({"BTC": 200.0, "ETH": 80.0}, timestamp_ms=timestamp - 150)
    with pytest.raises(ValueError, match="MARK_TIMESTAMP_CONFLICT"):
        engine.mark_to_market({"BTC": 200.0, "ETH": 80.0}, timestamp_ms=timestamp)

    assert engine.ledger.high_water_equity_usdc == high_water
    assert engine.ledger.snapshot()["positions"]["restore:btc:1"]["last_mark_price"] == 120.0
