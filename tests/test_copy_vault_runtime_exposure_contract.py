from __future__ import annotations

import pytest

from hl_observer.copy_wallet.copy_conflict_resolver import LeaderVote
from hl_observer.paper_trading.execution_truth import ExecutionTruth
from hl_observer.paper_trading.fusion_paper_engine_adapter import (
    run_copy_votes_through_paper_engine,
)


def _install_recorded_book(monkeypatch: pytest.MonkeyPatch) -> None:
    mid = 100.0
    truth = ExecutionTruth.from_levels(
        coin="HYPE",
        bids=((mid * 0.99995, 100.0),),
        asks=((mid * 1.00005, 100.0),),
        received_ts_ms=1_000,
        exchange_ts_ms=1_000,
        source="TEST_RECORDED_L2",
        data_origin="RECORDED_REAL",
    )
    monkeypatch.setattr(
        "hl_observer.paper_trading.fusion_paper_engine_adapter._live_execution_inputs",
        lambda coin, *, observed_at_ms: (truth.spread_bps, 1.0, truth),
    )


@pytest.mark.parametrize("starting_cash", [100.0, 40.0])
def test_copy_engine_cannot_expand_position_with_environment(
    monkeypatch: pytest.MonkeyPatch, starting_cash: float
) -> None:
    monkeypatch.setenv("HYPERSMART_REQUIRE_EMPIRICAL_EDGE", "0")
    monkeypatch.setenv("HYPERSMART_MAX_POSITION_USDT", "1000")
    monkeypatch.setenv("HYPERSMART_MAX_TOTAL_EXPOSURE_USDT", "1000")
    _install_recorded_book(monkeypatch)

    result = run_copy_votes_through_paper_engine(
        (
            LeaderVote(wallet="0x1", coin="HYPE", side="LONG", score=2.0),
            LeaderVote(wallet="0x2", coin="HYPE", side="LONG", score=1.0),
        ),
        market_price=100.0,
        observed_at_ms=1_000,
        starting_cash_usdt=starting_cash,
    )

    assert result.accepted_count == 1
    assert result.decisions[0].trade is not None
    assert result.decisions[0].position is not None
    contract_cap = min(50.0, starting_cash)
    assert result.decisions[0].trade.notional_usdt <= contract_cap
    assert result.decisions[0].position.notional_usdt <= contract_cap


@pytest.mark.parametrize("invalid_limit", ["0", "-1", "nan", "inf", "invalid"])
def test_copy_engine_fails_closed_on_invalid_environment_limit(
    monkeypatch: pytest.MonkeyPatch, invalid_limit: str
) -> None:
    monkeypatch.setenv("HYPERSMART_MAX_POSITION_USDT", invalid_limit)
    _install_recorded_book(monkeypatch)

    result = run_copy_votes_through_paper_engine(
        (
            LeaderVote(wallet="0x1", coin="HYPE", side="LONG", score=2.0),
            LeaderVote(wallet="0x2", coin="HYPE", side="LONG", score=1.0),
        ),
        market_price=100.0,
        observed_at_ms=1_000,
        starting_cash_usdt=100.0,
    )

    assert result.accepted_count == 0
    assert result.decisions == ()
    assert result.refusal_reasons == ("PAPER_EXPOSURE_CONFIG_VIOLATION",)

