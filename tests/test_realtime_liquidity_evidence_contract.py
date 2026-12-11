from __future__ import annotations

import pytest

from hl_observer.markets.realtime_liquidity import resolve_realtime_liquidity_evidence


@pytest.mark.parametrize("value", [True, "0.5", -0.01, 1.01, float("nan"), float("inf")])
def test_invalid_measured_liquidity_is_not_replaced_by_an_estimate(value):
    result = resolve_realtime_liquidity_evidence(
        coin="BTC",
        leader_notional_usdc=100_000,
        cluster_notional_usdc=100_000,
        consensus_wallets=5,
        measured_market_score=value,
    )

    assert result.score is None
    assert result.source == "MEASURED_MARKET"
    assert result.status == "INVALID_MEASUREMENT"


@pytest.mark.parametrize("field,value", [
    ("leader_notional_usdc", float("nan")),
    ("cluster_notional_usdc", float("inf")),
    ("leader_notional_usdc", -1),
    ("cluster_notional_usdc", True),
    ("consensus_wallets", True),
])
def test_malformed_proxy_inputs_are_reported_as_unavailable(field, value):
    kwargs = {
        "coin": "BTC",
        "leader_notional_usdc": 10.0,
        "cluster_notional_usdc": 10.0,
        "consensus_wallets": 1,
    }
    kwargs[field] = value

    result = resolve_realtime_liquidity_evidence(**kwargs)

    assert result.score is None
    assert result.status in {"INVALID_NOTIONAL", "INVALID_CONSENSUS_COUNT"}


def test_valid_measurement_is_exact_even_when_proxy_is_higher():
    result = resolve_realtime_liquidity_evidence(
        coin="BTC",
        leader_notional_usdc=2_500,
        cluster_notional_usdc=2_500,
        consensus_wallets=1,
        measured_market_score=0.1,
    )

    assert result.score == 0.1
    assert result.source == "MEASURED_MARKET"
    assert result.status == "MEASURED"
