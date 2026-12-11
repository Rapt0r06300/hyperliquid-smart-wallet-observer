from __future__ import annotations

import pytest

from hl_observer.copy_fidelity.exec_cost_promotion import (
    ACCEPT_MARKER,
    REJECT_COST_UNAVAILABLE,
    REJECT_INVALID_FLOOR,
    REJECT_REASON,
    apply_exec_cost_promotion,
)


@pytest.mark.parametrize("floor", [-2.0, -0.0001])
def test_authoritative_negative_floor_is_never_an_economic_pass(floor: float) -> None:
    assert (
        apply_exec_cost_promotion(
            score_reason=ACCEPT_MARKER,
            net_edge_bps=-1.0,
            min_net_edge_bps=floor,
            authoritative=True,
        )
        == REJECT_INVALID_FLOOR
    )


@pytest.mark.parametrize(("edge", "floor", "expected"), [(0.01, 0.0, ACCEPT_MARKER), (0.0, 0.0, REJECT_REASON), (4.99, 5.0, REJECT_REASON), (5.0, 5.0, ACCEPT_MARKER), (6.0, 5.0, ACCEPT_MARKER)])
def test_nonnegative_authoritative_floor_has_explicit_boundary(
    edge: float, floor: float, expected: str
) -> None:
    assert (
        apply_exec_cost_promotion(
            score_reason=ACCEPT_MARKER,
            net_edge_bps=edge,
            min_net_edge_bps=floor,
            authoritative=True,
        )
        == expected
    )


def test_negative_floor_remains_available_only_for_non_authoritative_exploration() -> None:
    assert (
        apply_exec_cost_promotion(
            score_reason=ACCEPT_MARKER,
            net_edge_bps=-1.0,
            min_net_edge_bps=-2.0,
            authoritative=False,
        )
        == ACCEPT_MARKER
    )


@pytest.mark.parametrize("value", [True, float("nan"), float("inf")])
def test_invalid_authoritative_floor_is_not_treated_as_an_economic_result(value: object) -> None:
    assert (
        apply_exec_cost_promotion(
            score_reason=ACCEPT_MARKER,
            net_edge_bps=10.0,
            min_net_edge_bps=value,  # type: ignore[arg-type]
            authoritative=True,
        )
        == REJECT_COST_UNAVAILABLE
    )
