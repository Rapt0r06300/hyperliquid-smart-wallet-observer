from __future__ import annotations

import pytest
from codex_etude_spread_reference import spread_reference

from hl_observer.backtesting.copy_vault_book_index import index_des_carnets


def _spread(book):
    livres = {"BTC": [book]}
    return spread_reference({"coin": "BTC", "signal_ts_ms": 10_000}, livres,
                            {"BTC": index_des_carnets(livres["BTC"])})


def test_spread_connu_avant_signal():
    assert _spread({"ts_ms": 9_000, "received_at_ms": 9_001, "causal_observation": True,
                    "bid": 99.0, "ask": 101.0}) == pytest.approx(200.0)


@pytest.mark.parametrize("changes", [
    {"received_at_ms": 10_001}, {"received_at_ms": None}, {"ts_ms": 10_001},
    {"causal_observation": False}, {"bid": 0}, {"ask": float("nan")},
    {"bid": 102.0},
])
def test_spread_inconnu_ou_futur_refuse(changes):
    book = {"ts_ms": 9_000, "received_at_ms": 9_001, "causal_observation": True,
            "bid": 99.0, "ask": 101.0, **changes}
    assert _spread(book) is None


def test_spread_carnet_trop_ancien_refuse():
    book = {"ts_ms": 1, "received_at_ms": 2, "causal_observation": True, "bid": 99, "ask": 101}
    livres = {"BTC": [book]}
    assert spread_reference({"coin": "BTC", "signal_ts_ms": 30_002}, livres,
                            {"BTC": index_des_carnets(livres["BTC"])}) is None
