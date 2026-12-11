from __future__ import annotations

from math import inf, nan

import pytest

from hl_observer.copy_fidelity.slippage_model import slippage_bps


@pytest.mark.parametrize("score", [nan, inf, -inf, True, -0.01, 1.01, "0.5", None])
def test_invalid_liquidity_never_becomes_a_low_slippage_cost(score: object) -> None:
    with pytest.raises(ValueError):
        slippage_bps(notional_usd=100.0, liquidity_score=score)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("notional_usd", nan),
        ("notional_usd", -1.0),
        ("base_bps", inf),
        ("base_bps", -0.1),
        ("impact_coef", True),
        ("impact_coef", -1.0),
        ("size_ref_usd", 0.0),
        ("size_ref_usd", inf),
    ],
)
def test_invalid_cost_inputs_fail_closed(name: str, value: object) -> None:
    kwargs: dict[str, object] = {
        "notional_usd": 100.0,
        "liquidity_score": 0.5,
        "base_bps": 1.0,
        "impact_coef": 8.0,
        "size_ref_usd": 1_000.0,
    }
    kwargs[name] = value
    with pytest.raises(ValueError):
        slippage_bps(**kwargs)  # type: ignore[arg-type]


def test_finite_liquidity_preserves_expected_cost_ordering() -> None:
    deep = slippage_bps(notional_usd=100.0, liquidity_score=1.0, base_bps=7.0)
    shallow = slippage_bps(notional_usd=100.0, liquidity_score=0.1, base_bps=7.0)
    assert deep == 7.0
    assert shallow > deep
