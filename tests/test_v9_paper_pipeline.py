from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.copying.v9_paper_pipeline import (
    V9PipelineConfig,
    run_v9_paper_session,
)

NOW = 1_000_000_000


def _fill(**kw):
    base = dict(
        wallet="0xLEADER", coin="BTC", side="LONG", action_type="OPEN_LONG",
        price=100.0, size=1.0, notional_usdc=5000.0, fill_ts_ms=NOW - 2_000,
        leader_edge_bps=40.0, liquidity_score=0.8, leader_score=85, consensus_wallets=2,
        mark_price=100.0,
    )
    base.update(kw)
    return base


def test_clean_long_opens_then_closes_with_positive_pnl():
    fills = [
        _fill(action_type="OPEN_LONG", mark_price=100.0, fill_ts_ms=NOW - 5_000),
        _fill(action_type="CLOSE_LONG", mark_price=110.0, fill_ts_ms=NOW - 1_000),  # +10%
    ]
    r = run_v9_paper_session(fills, now_ms=NOW)
    assert r.entries_opened == 1 and r.exits_closed == 1
    assert r.realized_pnl_usdt > 4.0            # 50 notional * 10% = ~5 (moins frais)
    assert r.equity_usdt > r.starting_equity_usdt
    assert r.supply_report.bottleneck == "OK"
    assert all(d["execution"] == "forbidden" for d in r.decisions)


def test_clean_short_profits_when_price_drops():
    fills = [
        _fill(side="SHORT", action_type="OPEN_SHORT", mark_price=100.0, fill_ts_ms=NOW - 5_000),
        _fill(side="SHORT", action_type="CLOSE_SHORT", mark_price=90.0, fill_ts_ms=NOW - 1_000),  # -10% => short gagne
    ]
    r = run_v9_paper_session(fills, now_ms=NOW)
    assert r.entries_opened == 1 and r.exits_closed == 1 and r.realized_pnl_usdt > 4.0


def test_add_increases_position_without_resetting_entry():
    fills = [
        _fill(action_type="OPEN_LONG", mark_price=100.0, fill_ts_ms=NOW - 5_000),
        _fill(action_type="ADD", price=110.0, mark_price=110.0, fill_ts_ms=NOW - 1_000),
    ]
    r = run_v9_paper_session(fills, now_ms=NOW)
    assert r.entries_opened == 2
    pos = next(iter(r.open_positions.values()))
    assert pos.notional_usdt <= 100.0
    added_notional = pos.notional_usdt - 50.0
    expected_average = (50.0 * 100.0 + added_notional * 110.0) / pos.notional_usdt
    assert abs(pos.entry_price - expected_average) < 1e-8
    assert any(d["status"] == "PAPER_INCREASE" for d in r.decisions)


def test_reduce_partially_closes_and_keeps_remaining_position():
    fills = [
        _fill(action_type="OPEN_LONG", mark_price=100.0, fill_ts_ms=NOW - 5_000),
        _fill(action_type="REDUCE", mark_price=110.0, fill_ts_ms=NOW - 1_000, reduce_fraction=0.4),
    ]
    r = run_v9_paper_session(fills, now_ms=NOW)
    assert r.entries_opened == 1
    assert r.exits_closed == 0
    assert r.reduces_applied == 1
    assert r.realized_pnl_usdt > 1.0
    pos = next(iter(r.open_positions.values()))
    assert pos.notional_usdt == 30.0
    reduce_decision = [d for d in r.decisions if d["status"] == "PAPER_REDUCE"][0]
    assert reduce_decision["remaining_notional_usdt"] == 30.0


def test_decisions_are_readonly_evidence_chained():
    r = run_v9_paper_session([_fill(action_type="OPEN_LONG", mark_price=100.0)], now_ms=NOW)
    assert r.decisions
    row = r.decisions[0]
    assert row["simulation_only"] is True
    assert row["read_only"] is True
    assert row["external_action"] is False
    assert row["execution"] == "forbidden"
    assert row["venue_endpoint"] is None
    assert row["secret_material_used"] is False
    assert row["paper_ref"].startswith("paper_entry:")
    assert row["evidence_hash"].startswith("ev:")


def test_noise_is_skipped_no_entry():
    fills = [
        _fill(coin="XYZ:TSLA"),                                   # exotique
        _fill(action_type="OPEN_LONG", fill_ts_ms=NOW - 5 * 3_600_000),  # backfill 5h
        _fill(action_type="REDUCE", side="LONG"),                 # sortie sans position
        _fill(),                                                   # ok
        _fill(),                                                   # doublon exact -> skip
    ]
    r = run_v9_paper_session(fills, now_ms=NOW)
    assert r.entries_opened == 1                                   # seul le fill propre unique ouvre
    # le bruit n'a pas créé de décisions loggées
    assert r.supply_report.skipped >= 3


def test_price_missing_is_no_trade():
    fills = [_fill(mark_price=None)]
    r = run_v9_paper_session(fills, now_ms=NOW, mark_price={})  # aucun prix
    assert r.entries_opened == 0
    assert any(d["reason"] == "PRICE_MISSING" for d in r.decisions)


def test_low_edge_is_refused():
    fills = [_fill(leader_edge_bps=1.0)]  # edge net négatif après coûts
    r = run_v9_paper_session(fills, now_ms=NOW)
    assert r.entries_opened == 0
    assert any(d["reason"] == "EDGE_REMAINING_TOO_LOW" for d in r.decisions)


def test_exposure_cap_blocks_after_max():
    # 6 entrées propres sur coins distincts, cap total 100 / 50 par position -> max 2 ouvertes
    fills = [
        _fill(coin=c, action_type="OPEN_LONG", fill_ts_ms=NOW - 3_000)
        for c in ["BTC", "ETH", "SOL", "HYPE", "AVAX", "ARB"]
    ]
    r = run_v9_paper_session(fills, now_ms=NOW)
    assert r.entries_opened == 2
    assert any(d.get("reason") == "POSITION_SIZE_BELOW_MINIMUM" for d in r.decisions)


def test_empty_session_is_no_data():
    r = run_v9_paper_session([], now_ms=NOW)
    assert r.entries_opened == 0
    assert r.equity_usdt == r.starting_equity_usdt == PAPER_EQUITY_USD
    assert r.supply_report.bottleneck == "NO_DATA"


def test_v9_refuses_non_contract_leverage_override(monkeypatch):
    monkeypatch.setenv("HYPERSMART_SIMULATION_LEVERAGE", "3")

    result = run_v9_paper_session([_fill()], now_ms=NOW)

    assert result.entries_opened == 0
    assert any(
        decision.get("reason") == "PAPER_LEVERAGE_CONTRACT_VIOLATION"
        for decision in result.decisions
    )


def test_v9_refuses_non_contract_starting_capital():
    result = run_v9_paper_session(
        [_fill()],
        now_ms=NOW,
        config=V9PipelineConfig(starting_equity_usdt=350.0),
    )

    assert result.entries_opened == 0
    assert any(
        decision.get("reason") == "PAPER_CAPITAL_CONTRACT_VIOLATION"
        for decision in result.decisions
    )


def test_v9_refuses_starting_capital_below_contract():
    result = run_v9_paper_session(
        [_fill()],
        now_ms=NOW,
        config=V9PipelineConfig(starting_equity_usdt=PAPER_EQUITY_USD - 1.0),
    )

    assert result.entries_opened == 0
    assert any(
        decision.get("reason") == "PAPER_CAPITAL_CONTRACT_VIOLATION"
        for decision in result.decisions
    )


def test_v9_fails_closed_on_invalid_cost_assumptions():
    invalid_costs = (
        {"fee_bps": float("nan")},
        {"spread_bps": -1.0},
        {"slippage_bps": float("inf")},
        {"single_wallet_penalty_bps": -1.0},
    )

    for overrides in invalid_costs:
        result = run_v9_paper_session(
            [_fill()],
            now_ms=NOW,
            config=V9PipelineConfig(**overrides),
        )

        assert result.entries_opened == 0
        assert any(
            decision.get("reason") == "PAPER_COST_MODEL_UNAVAILABLE"
            for decision in result.decisions
        )


def test_v9_net_equity_and_closed_trade_include_round_trip_execution_costs():
    config = V9PipelineConfig(
        fee_bps=2.0,
        spread_bps=4.0,
        slippage_bps=3.0,
        single_wallet_penalty_bps=0.0,
        min_edge_bps=0.0,
    )
    open_fill = _fill(action_type="OPEN_LONG", price=100.0, mark_price=100.0)
    close_fill = _fill(
        action_type="CLOSE_LONG",
        price=100.0,
        mark_price=100.0,
        fill_ts_ms=NOW - 1_000,
    )

    open_result = run_v9_paper_session([open_fill], now_ms=NOW, config=config)
    closed_result = run_v9_paper_session([open_fill, close_fill], now_ms=NOW, config=config)

    # Per execution: 2 bps fee + 2 bps half-spread + 3 bps slippage.
    # A 50 USD position costs 0.035 USD to enter and again to exit.
    assert abs(open_result.realized_pnl_usdt - (-0.035)) < 1e-8
    assert abs(open_result.unrealized_pnl_usdt - (-0.035)) < 1e-8
    assert abs(open_result.equity_usdt - 99.93) < 1e-8
    assert closed_result.exits_closed == 1
    assert abs(closed_result.realized_pnl_usdt - (-0.07)) < 1e-8


def test_v9_keeps_gross_exposure_within_equity_after_losses_and_entry_costs():
    fills = [
        _fill(coin="BTC", action_type="OPEN_LONG", price=100.0, mark_price=100.0),
        _fill(coin="BTC", action_type="CLOSE_LONG", price=50.0, mark_price=50.0,
              fill_ts_ms=NOW - 1_500),
        _fill(coin="ETH", action_type="OPEN_LONG", price=100.0, mark_price=100.0,
              fill_ts_ms=NOW - 1_000),
        _fill(coin="SOL", action_type="OPEN_LONG", price=100.0, mark_price=100.0,
              fill_ts_ms=NOW - 500),
    ]

    result = run_v9_paper_session(fills, now_ms=NOW)

    gross_open = sum(position.notional_usdt for position in result.open_positions.values())
    assert result.realized_pnl_usdt < 0.0
    assert result.equity_usdt < PAPER_EQUITY_USD
    assert gross_open <= result.equity_usdt + 1e-8


def test_v9_keeps_case_distinct_instruments_in_separate_positions():
    fills = [
        _fill(coin="kPEPE", action_type="OPEN_LONG", fill_ts_ms=NOW - 2_000),
        _fill(coin="KPEPE", action_type="OPEN_LONG", fill_ts_ms=NOW - 1_000),
    ]

    result = run_v9_paper_session(fills, now_ms=NOW)

    assert result.entries_opened == 2
    assert {position.coin for position in result.open_positions.values()} == {"kPEPE", "KPEPE"}


def test_v9_rejects_missing_or_non_finite_measurements_without_fabricating_trade():
    result = run_v9_paper_session(
        [_fill(price="NaN"), _fill(size=None)],
        now_ms=NOW,
    )

    assert result.entries_opened == 0
    assert result.supply_report.skip_reasons["INVALID_FILL_MEASUREMENT"] == 2
    assert all(decision["reason"] == "INVALID_FILL_MEASUREMENT" for decision in result.decisions)


def test_v9_rejects_fractional_timestamp_and_consensus_without_truncation():
    result = run_v9_paper_session(
        [_fill(fill_ts_ms="1000000000.5"), _fill(consensus_wallets="2.5")],
        now_ms=NOW,
    )

    assert result.entries_opened == 0
    assert result.supply_report.skip_reasons["INVALID_FILL_MEASUREMENT"] == 2


def test_v9_rejects_malformed_reduce_fraction_instead_of_using_default():
    result = run_v9_paper_session(
        [
            _fill(action_type="OPEN_LONG", fill_ts_ms=NOW - 5_000),
            _fill(action_type="REDUCE", fill_ts_ms=NOW - 1_000, reduce_fraction="NaN"),
        ],
        now_ms=NOW,
    )

    assert result.reduces_applied == 0
    assert any(decision.get("reason") == "INVALID_REDUCE_FRACTION" for decision in result.decisions)
