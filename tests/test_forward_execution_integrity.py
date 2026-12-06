from __future__ import annotations

import pytest

from tools import forward_portefeuille as FPF
from tools import moteur_execution_prod as MEP
from tools.portefeuille_paper import PortefeuillePaper


def _episode(**overrides):
    episode = {
        "episode_id": "episode-one",
        "coin": "HYPE",
        "ts_ms": 1_800_000_000_000,
        "bid": 99.0,
        "ask": 100.0,
        "asks": ((100.0, 1.0),),
        "fwd_bid": {1000: 101.0},
        "fwd_ask": {1000: 102.0},
    }
    episode.update(overrides)
    return episode


@pytest.mark.parametrize(
    "overrides",
    [
        {"fwd_bid": {1000: 105.0}, "fwd_ask": {1000: 102.0}, "fwd_mid": {1000: 104.0}},
        {"fwd_bid": {1000: -1.0}, "fwd_ask": {1000: 102.0}, "fwd_mid": {1000: 104.0}},
        {"fwd_bid": {1000: 101.0}, "fwd_ask": None, "fwd_mid": {1000: 104.0}},
    ],
)
def test_invalid_or_one_sided_future_book_is_not_replaced_by_mid(overrides):
    episode = _episode(**overrides)
    exit_price, source = MEP.prix_exit_executable(episode, sens=1, horizon_ms=1000)
    result = MEP.evaluer_episode(episode, sens=1, horizon_ms=1000)

    assert exit_price is None
    assert source == "INVALID_FWD_BOOK"
    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "INVALID_FWD_BOOK"
    assert result["net_bps"] is None


def test_taker_fill_under_minimum_is_rejected_with_available_depth_reported():
    result = MEP.evaluer_episode(
        _episode(asks=((100.0, 0.01),)),
        sens=1,
        horizon_ms=1000,
        notional_usd=100.0,
    )

    assert result["status"] == "NO_FILL"
    assert result["reason"] == "BELOW_MIN_FILL_RATIO"
    assert result["available_fill_frac"] == pytest.approx(0.01)
    assert result["available_notional_usd"] == pytest.approx(1.0)
    assert result["filled_notional_usd"] == 0.0
    assert result["filled_quantity"] == 0.0


def test_forward_portfolio_opens_only_the_verified_partial_quantity():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    episode = _episode(asks=((100.0, 0.9),))
    candidate = {
        "trial_id": "candidate-one",
        "coin": "HYPE",
        "regime": None,
        "direction": 1,
        "horizon_ms": 1000,
    }
    result = FPF.simuler(
        [candidate],
        [episode],
        filtrer=lambda corpus, coin=None, regime=None: corpus,
        evaluer=lambda ep, sens, horizon_ms, notional_usd=100.0: MEP.evaluer_episode(
            ep, sens=sens, horizon_ms=horizon_ms, notional_usd=notional_usd
        ),
        notional_par_trade=100.0,
        levier=1.0,
        portefeuille=portfolio,
        maintenant_ms=episode["ts_ms"],
    )

    assert result["n_signaux"] == 1
    assert result["n_ouverts"] == 1
    position = next(iter(portfolio.positions.values()))
    assert position["notional"] == pytest.approx(90.0)
    assert position["quantity"] == pytest.approx(0.9)
    assert position["entry_px"] == pytest.approx(100.0)
    assert portfolio.ledger[0]["quantity"] == pytest.approx(0.9)


def test_taker_without_entry_depth_is_unmeasurable():
    result = MEP.evaluer_episode(
        _episode().copy() | {"asks": ()},
        sens=1,
        horizon_ms=1000,
    )

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "ENTRY_DEPTH_MISSING"
    assert result["filled_notional_usd"] == 0.0
