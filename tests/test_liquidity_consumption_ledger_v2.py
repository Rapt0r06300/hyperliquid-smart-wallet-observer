from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from hl_observer.paper_trading.canonical_execution import (
    CausalMarketSnapshot,
    PaperExecutionIntent,
    execute_paper_intent,
)
from hl_observer.paper_trading.execution_truth import ExecutionTruth
from hl_observer.paper_trading.exec_model import ExecModelConfig
from hl_observer.paper_trading.liquidity_consumption import (
    LiquidityConsumptionLedger,
)


NOW_MS = 1_800_000_000_000


def _truth(
    *,
    snapshot_id: str = "book:one",
    source: str = "hyperliquid",
    coin: str = "HYPE",
) -> ExecutionTruth:
    return ExecutionTruth.from_levels(
        coin=coin,
        bids=((99.0, 1.0),),
        asks=((100.0, 1.0),),
        received_ts_ms=NOW_MS,
        exchange_ts_ms=NOW_MS - 1,
        source=source,
        snapshot_id=snapshot_id,
        data_origin="RECORDED_REAL",
    )


def _intent(
    name: str,
    *,
    coin: str = "HYPE",
    side: str = "LONG",
    action: str = "OPEN",
    notional: float = 60.0,
) -> PaperExecutionIntent:
    return PaperExecutionIntent(
        strategy_id=name,
        coin=coin,
        position_side=side,
        action=action,
        target_notional_usdc=notional,
        confidence=0.95,
        created_at_ms=NOW_MS,
    )


def _execute(
    intent: PaperExecutionIntent,
    truth: ExecutionTruth,
    ledger: LiquidityConsumptionLedger,
    **execution_options,
):
    return execute_paper_intent(
        intent,
        CausalMarketSnapshot.from_truth(truth, decision_ts_ms=NOW_MS),
        liquidity_ledger=ledger,
        **execution_options,
    )


def test_two_plans_cannot_overfill_the_same_visible_ask() -> None:
    ledger = LiquidityConsumptionLedger()
    truth = _truth()

    first = _execute(_intent("first"), truth, ledger)
    second = _execute(_intent("second"), truth, ledger)
    exhausted = _execute(_intent("third"), truth, ledger)

    assert first.execution.filled_notional_usdc == 60.0
    assert second.execution.filled_notional_usdc == 40.0
    assert second.execution.partial is True
    assert exhausted.execution.filled_notional_usdc == 0.0
    assert exhausted.execution.reason == "LIQUIDITY_ALREADY_CONSUMED"
    assert (
        first.execution.filled_quantity
        + second.execution.filled_quantity
        + exhausted.execution.filled_quantity
        == 1.0
    )
    assert ledger.consumed_quantity(
        venue="hyperliquid",
        snapshot_id=truth.snapshot_id,
        coin="HYPE",
        execution_side="BUY",
        price=100.0,
    ) == 1.0


def test_concurrent_valid_plans_share_depth_without_overconsumption() -> None:
    ledger = LiquidityConsumptionLedger()
    truth = _truth()

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(
            executor.map(
                lambda name: _execute(_intent(name), truth, ledger),
                ("concurrent-one", "concurrent-two"),
            )
        )

    assert sum(outcome.execution.filled_quantity for outcome in outcomes) == pytest.approx(1.0)
    assert sorted(outcome.execution.filled_notional_usdc for outcome in outcomes) == [40.0, 60.0]
    assert ledger.consumed_quantity(
        venue="hyperliquid",
        snapshot_id=truth.snapshot_id,
        coin="HYPE",
        execution_side="BUY",
        price=100.0,
    ) == 1.0


def test_same_plan_retry_is_idempotent() -> None:
    ledger = LiquidityConsumptionLedger()
    truth = _truth()
    intent = _intent("retry")

    first = _execute(intent, truth, ledger)
    retry = _execute(intent, truth, ledger)

    assert retry.execution == first.execution
    assert retry.liquidity_reservation is not None
    assert retry.liquidity_reservation.replayed is True
    assert len(ledger.snapshot()) == 1
    assert ledger.snapshot()[0].consumed_quantity == 0.6


def test_same_plan_with_changed_execution_cost_contract_is_rejected() -> None:
    ledger = LiquidityConsumptionLedger()
    truth = _truth()
    intent = _intent("same-plan-cost-change")
    first = _execute(intent, truth, ledger, config=ExecModelConfig(taker_fee_bps=5.0))

    with pytest.raises(RuntimeError, match="execution contract changed"):
        _execute(intent, truth, ledger, config=ExecModelConfig(taker_fee_bps=10.0))

    assert first.execution.fee_bps == 5.0
    assert len(ledger.snapshot()) == 1
    assert ledger.snapshot()[0].consumed_quantity == first.execution.filled_quantity


@pytest.mark.parametrize(
    "changed_options",
    [
        {"min_fill_ratio": 0.5},
        {"latency_sec": 1.0},
        {"adverse_selection_bps": 2.0},
    ],
)
def test_same_plan_with_changed_fill_or_latency_contract_is_rejected(changed_options) -> None:
    ledger = LiquidityConsumptionLedger()
    truth = _truth()
    intent = _intent("same-plan-model-change")
    _execute(intent, truth, ledger)

    with pytest.raises(RuntimeError, match="execution contract changed"):
        _execute(intent, truth, ledger, **changed_options)

    assert len(ledger.snapshot()) == 1


def test_new_snapshot_and_other_venue_have_independent_liquidity() -> None:
    ledger = LiquidityConsumptionLedger()
    first = _execute(_intent("first"), _truth(), ledger)
    new_snapshot = _execute(
        _intent("new-snapshot"),
        _truth(snapshot_id="book:two"),
        ledger,
    )
    other_venue = _execute(
        _intent("other-venue"),
        _truth(source="recorded-replay"),
        ledger,
    )

    assert first.execution.filled_notional_usdc == 60.0
    assert new_snapshot.execution.filled_notional_usdc == 60.0
    assert other_venue.execution.filled_notional_usdc == 60.0


def test_buy_and_sell_consumption_are_independent() -> None:
    ledger = LiquidityConsumptionLedger()
    truth = _truth()

    buy = _execute(_intent("buy"), truth, ledger)
    sell = _execute(
        _intent("sell", side="LONG", action="CLOSE"),
        truth,
        ledger,
    )

    assert buy.plan.execution_side == "BUY"
    assert sell.plan.execution_side == "SELL"
    assert buy.execution.filled_quantity == 0.6
    assert abs(sell.execution.filled_quantity - (60.0 / 99.0)) < 1e-12
    assert {row.execution_side for row in ledger.snapshot()} == {"BUY", "SELL"}


def test_case_distinct_instruments_have_independent_book_consumption():
    ledger = LiquidityConsumptionLedger()
    lower = _execute(
        _intent("lower", coin="kPEPE"),
        _truth(snapshot_id="same-book", coin="kPEPE"),
        ledger,
    )
    upper = _execute(
        _intent("upper", coin="KPEPE"),
        _truth(snapshot_id="same-book", coin="KPEPE"),
        ledger,
    )

    assert lower.execution.filled_notional_usdc == 60.0
    assert upper.execution.filled_notional_usdc == 60.0
    assert {row.coin for row in ledger.snapshot()} == {"kPEPE", "KPEPE"}


def test_rejected_multi_level_reservation_is_atomic_and_retryable() -> None:
    ledger = LiquidityConsumptionLedger()
    truth = ExecutionTruth.from_levels(
        coin="HYPE",
        bids=((99.0, 1.0),),
        asks=((100.0, 0.5), (101.0, 1.0)),
        received_ts_ms=NOW_MS,
        exchange_ts_ms=NOW_MS - 1,
        source="hyperliquid",
        snapshot_id="book:atomic",
        data_origin="RECORDED_REAL",
    )

    invalid_result = SimpleNamespace(
        level_fills=(
            SimpleNamespace(price=100.0, filled_quantity=0.5),
            SimpleNamespace(price=101.0, filled_quantity=1.01),
        )
    )
    with pytest.raises(RuntimeError, match="over-consumption"):
        ledger.execute_once(
            plan_id="invalid-plan",
            truth=truth,
            execution_side="BUY",
            execute=lambda _residual: invalid_result,
        )

    assert ledger.snapshot() == ()
    assert ledger.consumed_quantity(
        venue="hyperliquid",
        snapshot_id="book:atomic",
        coin="HYPE",
        execution_side="BUY",
        price=100.0,
    ) == 0.0

    valid_result = SimpleNamespace(
        level_fills=(
            SimpleNamespace(price=100.0, filled_quantity=0.5),
            SimpleNamespace(price=101.0, filled_quantity=1.0),
        )
    )
    outcome = ledger.execute_once(
        plan_id="retry-plan",
        truth=truth,
        execution_side="BUY",
        execute=lambda _residual: valid_result,
    )
    assert outcome.reservation.consumed_quantity == 1.5


def test_unresolved_duplicate_price_levels_are_refused_before_execution() -> None:
    ledger = LiquidityConsumptionLedger()
    truth = ExecutionTruth.from_levels(
        coin="HYPE",
        bids=((99.0, 1.0),),
        asks=((100.0, 1.0), (100.0, 1.0)),
        received_ts_ms=NOW_MS,
        exchange_ts_ms=NOW_MS - 1,
        source="hyperliquid",
        snapshot_id="book:duplicate-price",
        data_origin="RECORDED_REAL",
    )
    with pytest.raises(RuntimeError, match="unresolved duplicate price levels"):
        ledger.execute_once(
            plan_id="duplicate-plan",
            truth=truth,
            execution_side="BUY",
            execute=lambda _residual: pytest.fail("ambiguous depth must not execute"),
        )

    assert ledger.snapshot() == ()
