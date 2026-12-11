from __future__ import annotations

import pytest

from hl_observer.contrat_paper import PAPER_EQUITY_USD, PAPER_LEVERAGE
from hl_observer.paper_trading.execution_truth import ExecutionTruth
from hl_observer.paper_trading.paper_engine import PaperEngine, PaperEngineConfig, PaperPosition
from hl_observer.position_lifecycle.reconstructor import LifecycleAction
from hl_observer.signals.leader_delta import LeaderDelta
from hl_observer.simulation.paper_ledger import PaperLedger
from hl_observer.ui.state import UiState
from hl_observer.ui.status_routes import _paper_ledger_projection_from_status_state


WALLET = "0x" + "d" * 40


def test_default_paper_balance_and_leverage_follow_the_economic_contract() -> None:
    config = PaperEngineConfig()
    assert config.starting_cash_usdt == PAPER_EQUITY_USD == 100.0
    assert config.leverage == PAPER_LEVERAGE == 1.0
    assert config.max_total_exposure_usdt == 100.0


def _delta(action: LifecycleAction, previous: float, current: float, ts: int) -> LeaderDelta:
    return LeaderDelta(
        delta_id=f"ld:ledger:{action.value}:{previous}:{current}:{ts}",
        wallet=WALLET,
        coin="HYPE",
        action=action,
        previous_size=previous,
        current_size=current,
        delta_size=current - previous,
        observed_at_ms=ts + 100,
        leader_event_time_ms=ts,
        source="unit_test",
        confidence=0.95,
        evidence_ref=f"fill:{ts}",
    )


def _apply(
    engine: PaperEngine,
    delta: LeaderDelta,
    price: float,
    *,
    observed_at_ms: int | None = None,
    execution_truth: ExecutionTruth | None = None,
):
    observed = delta.observed_at_ms if observed_at_ms is None else observed_at_ms
    return engine.apply_delta(
        delta,
        market_price=price,
        observed_at_ms=observed,
        edge_remaining_bps=90.0,
        spread_bps=1.0,
        estimated_slippage_bps=1.0,
        top_depth_usdt=1_000_000.0,
        wallet_score=95.0,
        signal_score=90.0,
        marks={"HYPE": price},
        execution_truth=execution_truth or ExecutionTruth.from_levels(
            coin="HYPE",
            bids=((price - 0.01, 10_000.0),),
            asks=((price + 0.01, 10_000.0),),
            received_ts_ms=observed - 1,
            exchange_ts_ms=observed - 2,
            source="recorded_hyperliquid_l2_fixture",
            data_origin="RECORDED_REAL",
        ),
    )


def _restorable_position(
    *,
    position_id: str = "restore:btc:1",
    quantity: float = 0.5,
    price: float = 100.0,
    notional: float = 50.0,
    margin: float = 0.0,
    leverage: float = 1.0,
    legs: tuple[float, ...] = (),
) -> PaperPosition:
    return PaperPosition(
        position_id=position_id,
        coin="BTC",
        side="LONG",
        quantity=quantity,
        entry_price=price,
        notional_usdt=notional,
        opened_at_ms=1_700_000_000_000,
        source_delta_id="delta:restore:1",
        leader_wallet=WALLET,
        margin_locked_usdt=margin,
        leverage_effective=leverage,
        leg_notional_usdt=legs,
    )


def test_restore_position_publishes_only_after_ledger_acceptance() -> None:
    engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0))

    with pytest.raises(ValueError, match="FILL_NOTIONAL_MISMATCH"):
        engine.restore_position(_restorable_position(notional=3.0))

    assert engine.positions == ()
    assert engine.ledger.positions == {}
    assert engine.ledger.reconciliation().ok

    valid = _restorable_position()
    engine.restore_position(valid)
    count_after_first_restore = len(engine.ledger.events)
    engine.restore_position(valid)

    assert len(engine.positions) == 1
    assert len(engine.ledger.positions) == 1
    assert len(engine.ledger.events) == count_after_first_restore
    assert engine.ledger.reconciliation().ok


@pytest.mark.parametrize(
    ("position", "config", "reason"),
    [
        (_restorable_position(leverage=2.0), PaperEngineConfig(max_position_usdt=100.0), "RESTORE_LEVERAGE_SESSION_MISMATCH"),
        (_restorable_position(margin=25.0), PaperEngineConfig(max_position_usdt=100.0), "RESTORE_MARGIN_MISMATCH"),
        (_restorable_position(legs=(3.0,)), PaperEngineConfig(max_position_usdt=100.0), "RESTORE_LEG_NOTIONAL_MISMATCH"),
        (_restorable_position(), PaperEngineConfig(max_position_usdt=40.0), "RESTORE_POSITION_MARGIN_CAP"),
    ],
)
def test_restore_position_rejects_incompatible_session_economics(position, config, reason) -> None:
    engine = PaperEngine(config=config)

    with pytest.raises(ValueError, match=reason):
        engine.restore_position(position)

    assert engine.positions == ()
    assert engine.ledger.positions == {}


def test_restore_reconciles_declared_position_with_an_existing_ledger_position() -> None:
    ledger = PaperLedger(starting_balance_usdc=100.0)
    ledger.open_position(
        coin="BTC", side="LONG", notional_usdc=50.0, quantity=0.5,
        fill_price=100.0, timestamp_ms=1_700_000_000_000, fee_bps=0.0,
        position_id="restore:btc:1", refs={"restore": "RECORDED_PAPER_POSITION"},
    )
    engine = PaperEngine(
        config=PaperEngineConfig(max_position_usdt=100.0), ledger=ledger
    )
    engine.restore_position(_restorable_position())

    assert len(engine.positions) == 1
    assert len(ledger.positions) == 1
    assert ledger.reconciliation().ok


def test_new_entry_is_refused_when_an_existing_position_lacks_a_current_mark() -> None:
    engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0))
    engine.restore_position(
        _restorable_position(
            position_id="restore:btc:stale", quantity=0.4, notional=40.0
        )
    )

    attempted = _apply(
        engine,
        _delta(LifecycleAction.OPEN_LONG, 0.0, 1.0, 1_700_000_000_500),
        100.0,
    )

    assert not attempted.accepted
    assert "CURRENT_MARK_REQUIRED_BEFORE_OPEN" in attempted.reason_codes
    assert len(engine.positions) == 1
    assert len(engine.ledger.positions) == 1
    assert engine.liquidity_ledger._outcomes == {}


def test_close_timestamp_before_open_is_refused_without_consuming_execution() -> None:
    engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0))
    opened = _apply(engine, _delta(LifecycleAction.OPEN_LONG, 0.0, 1.0, 1_700_000_000_000), 100.0)
    assert opened.accepted and opened.position is not None
    position_id = opened.position.position_id
    prior_quantity = engine.positions[0].quantity

    rejected = _apply(
        engine,
        _delta(LifecycleAction.CLOSE_LONG, 1.0, 0.0, 1_700_000_000_100),
        100.0,
        observed_at_ms=opened.position.opened_at_ms - 1,
    )

    assert not rejected.accepted
    assert "EXIT_BEFORE_POSITION_OPEN" in rejected.reason_codes
    assert engine._positions[position_id].quantity == prior_quantity
    assert engine.ledger.positions[position_id].quantity == prior_quantity
    assert rejected.trade is not None and rejected.trade.action == "NO_TRADE"


def test_close_at_open_timestamp_and_after_it_remain_causally_ordered() -> None:
    for offset in (0, 1):
        engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0))
        opened = _apply(engine, _delta(LifecycleAction.OPEN_LONG, 0.0, 1.0, 1_700_000_001_000), 100.0)
        assert opened.accepted and opened.position is not None
        closed = _apply(
            engine,
            _delta(LifecycleAction.CLOSE_LONG, 1.0, 0.0, 1_700_000_001_100),
            100.0,
            observed_at_ms=opened.position.opened_at_ms + offset,
        )
        assert closed.accepted
        assert closed.trade is not None and closed.trade.action == "CLOSE"


def test_partial_execution_of_close_reports_open_remainder() -> None:
    engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0))
    opened = _apply(engine, _delta(LifecycleAction.OPEN_LONG, 0.0, 1.0, 1_700_000_002_000), 100.0)
    assert opened.accepted and opened.position is not None
    close_ts = opened.position.opened_at_ms + 1_000
    shallow_book = ExecutionTruth.from_levels(
        coin="HYPE",
        bids=((99.99, 0.2),),
        asks=((100.01, 0.2),),
        received_ts_ms=close_ts - 1,
        exchange_ts_ms=close_ts - 2,
        source="recorded_hyperliquid_l2_fixture",
        data_origin="RECORDED_REAL",
    )

    closed = _apply(
        engine,
        _delta(LifecycleAction.CLOSE_LONG, 1.0, 0.0, close_ts - 100),
        100.0,
        observed_at_ms=close_ts,
        execution_truth=shallow_book,
    )

    assert closed.accepted
    assert closed.trade is not None
    assert closed.trade.action == "REDUCE"
    assert closed.trade.requested_action == "CLOSE"
    assert closed.trade.execution_status == "PARTIAL"
    assert closed.trade.remaining_quantity > 0
    assert closed.position is not None
    assert closed.position.quantity == pytest.approx(closed.trade.remaining_quantity)
    assert closed.ledger_snapshot is not None
    assert closed.ledger_snapshot["reconciliation"]["ok"] is True


@pytest.mark.parametrize("previous,current", [(1.0, 1.0), (1.0, 1.2), (1.0, -0.5), (0.0, 0.5), (1.0, 0.0)])
def test_reduce_rejects_non_reducing_or_ambiguous_leader_deltas(previous, current) -> None:
    engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0))
    opened = _apply(engine, _delta(LifecycleAction.OPEN_LONG, 0.0, 1.0, 1_700_000_003_000), 100.0)
    assert opened.accepted and opened.position is not None
    quantity_before = engine.positions[0].quantity

    reduced = _apply(
        engine,
        _delta(LifecycleAction.REDUCE, previous, current, 1_700_000_004_000),
        100.0,
    )

    assert not reduced.accepted
    assert "REDUCE_DELTA_CONTRADICTORY" in reduced.reason_codes
    assert engine.positions[0].quantity == quantity_before
    assert engine.ledger.positions[opened.position.position_id].quantity == quantity_before


def test_reduce_accepts_only_a_same_side_strict_size_decrease() -> None:
    engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0))
    opened = _apply(engine, _delta(LifecycleAction.OPEN_LONG, 0.0, 1.0, 1_700_000_005_000), 100.0)
    assert opened.accepted

    reduced = _apply(
        engine,
        _delta(LifecycleAction.REDUCE, 1.0, 0.5, 1_700_000_006_000),
        100.0,
    )

    assert reduced.accepted
    assert reduced.trade is not None and reduced.trade.action == "REDUCE"


def test_paper_engine_writes_canonical_ledger_for_open_and_close() -> None:
    engine = PaperEngine(config=PaperEngineConfig(max_position_usdt=100.0, default_top_depth_usdt=1_000_000.0))

    opened = _apply(engine, _delta(LifecycleAction.OPEN_LONG, 0.0, 1.0, 1_700_000_000_000), 100.0)

    assert opened.accepted
    assert opened.ledger_snapshot is not None
    assert opened.ledger_snapshot["reconciliation"]["ok"] is True
    position_id = opened.position.position_id
    assert position_id in opened.ledger_snapshot["positions"]
    assert any(event.refs.get("embedded_cost_model") for event in engine.ledger.events)

    closed = _apply(engine, _delta(LifecycleAction.CLOSE_LONG, 1.0, 0.0, 1_700_000_010_000), 102.0)

    assert closed.accepted
    assert closed.trade is not None
    assert closed.trade.action == "CLOSE"
    assert closed.ledger_snapshot is not None
    assert closed.ledger_snapshot["positions"] == {}
    assert closed.ledger_snapshot["reconciliation"]["ok"] is True
    assert abs(float(closed.ledger_snapshot["realized_pnl_usdc"]) - closed.realized_pnl_usdt) < 1e-8


def test_status_paper_ledger_projection_reconciles_and_flags_large_jumps() -> None:
    state = UiState()
    state.simulation_ledger_events = [
        {"paper_action_type": "OPEN", "observed_at_ms": 1},
        {"paper_action_type": "CLOSE", "observed_at_ms": 2},
    ]
    state.simulation_equity_history = [
        {"timestamp_ms": 1, "current_equity_usdt": 1000.0, "source": "SESSION_START"},
        {"timestamp_ms": 2, "current_equity_usdt": 1001.1, "source": "FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID"},
    ]
    state.simulation_entry_costs_paid_usdc = 0.25
    marked = {
        "realized_pnl_usdc": 0.4,
        "unrealized_pnl_usdc": 0.7,
        "current_equity_usdt": 1001.1,
        "positions": [{"coin": "HYPE"}],
        # 30/11/2026 : depuis le 28/11, la projection ne rapproche que si la valeur est declaree COMPLETE (toutes les
        # positions marquees) ; sinon elle refuse de conclure (verifie ci-dessous).
        "equity_complete": True,
    }

    incomplet = _paper_ledger_projection_from_status_state(
        state=state, starting_equity_usdt=1000.0, marked={k: v for k, v in marked.items() if k != "equity_complete"}, current_ms=3,
    )
    assert not (isinstance(incomplet.get("reconciliation"), dict) and incomplet["reconciliation"].get("ok") is True)

    projection = _paper_ledger_projection_from_status_state(
        state=state,
        starting_equity_usdt=1000.0,
        marked=marked,
        current_ms=3,
    )

    assert projection["reconciliation"]["ok"] is True
    assert projection["event_count"] == 2
    assert projection["event_counts"]["OPEN"] == 1
    assert projection["legacy_costs_reported_usdc"] == 0.25
    assert projection["spike_diagnostics"]["spike_count"] == 1
    assert projection["spike_diagnostics"]["interpretation"] == "CHECK_LEDGER_EVENTS_AROUND_SPIKES"
