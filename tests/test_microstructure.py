"""Tests des algorithmes de microstructure (données synthétiques)."""
from __future__ import annotations

import pytest

from hl_observer.backtesting.microstructure import (
    kyle_lambda,
    lee_ready_sign,
    order_flow_imbalance,
    order_flow_imbalance_receipt,
    slippage_from_depth,
    vpin,
)


def test_ofi_positive_on_buy_pressure():
    # taille au bid qui GONFLE (pression acheteuse), ask stable -> OFI > 0
    bid_p = [100.0] * 5
    bid_s = [10.0, 20.0, 30.0, 40.0, 50.0]
    ask_p = [101.0] * 5
    ask_s = [10.0] * 5
    assert order_flow_imbalance(bid_p, bid_s, ask_p, ask_s) > 0


@pytest.mark.parametrize(
    ("bid_p", "bid_s", "ask_p", "ask_s", "reason"),
    [
        ([100.0, 100.1], [1.0, 2.0], [101.0], [1.0, 1.0], "LENGTH_MISMATCH"),
        ([100.0, 100.1], [1.0, float("nan")], [101.0, 101.0], [1.0, 1.0], "NON_FINITE_VALUE"),
        ([102.0, 102.1], [1.0, 2.0], [101.0, 101.0], [1.0, 1.0], "CROSSED_BOOK"),
        ([100.0, 100.1], [1.0, -1.0], [101.0, 101.0], [1.0, 1.0], "INVALID_SIZE"),
        ([100.0], [1.0], [101.0], [1.0], "INSUFFICIENT_SNAPSHOTS"),
    ],
)
def test_ofi_invalid_inputs_are_unknown_not_numeric(bid_p, bid_s, ask_p, ask_s, reason):
    receipt = order_flow_imbalance_receipt(bid_p, bid_s, ask_p, ask_s)

    assert receipt.status == "INCONNU"
    assert receipt.value is None
    assert receipt.reason == reason


def test_ofi_zero_from_valid_stable_book_remains_a_measured_zero():
    receipt = order_flow_imbalance_receipt([100.0, 100.0], [10.0, 10.0], [101.0, 101.0], [9.0, 9.0])

    assert receipt.status == "OK"
    assert receipt.value == 0.0
    assert receipt.reason == ""


def test_ofi_legacy_scalar_api_raises_instead_of_fabricating_zero():
    with pytest.raises(ValueError, match="LENGTH_MISMATCH"):
        order_flow_imbalance([100.0, 100.1], [1.0, 2.0], [101.0], [1.0, 1.0])


def test_kyle_lambda_recovers_impact():
    vols = [float(v) for v in range(-20, 21)]
    dprice = [0.5 * v for v in vols]                 # impact = 0.5 par unité
    assert abs(kyle_lambda(dprice, vols) - 0.5) < 1e-6


def test_vpin_bounds():
    assert vpin([10, 10, 10], [10, 10, 10]) < 0.01   # flux équilibré -> ~0
    assert vpin([10, 10, 10], [0, 0, 0]) > 0.99      # tout acheteur -> ~1


def test_lee_ready():
    assert lee_ready_sign(100.6, 100.5) == 1
    assert lee_ready_sign(100.4, 100.5) == -1
    assert lee_ready_sign(100.5, 100.5, prev_trade=100.4) == 1


def test_slippage_walks_the_book():
    levels = [(100.0, 5.0), (100.5, 5.0), (101.0, 5.0)]
    assert slippage_from_depth(2.0, levels, side="BUY") == 0.0   # rempli au top -> 0 slippage
    assert slippage_from_depth(12.0, levels, side="BUY") > 0.0   # doit walker plus profond
