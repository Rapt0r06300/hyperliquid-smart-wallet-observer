"""Le reçu Copy-Vault décrit le prix et les frais réellement simulés."""
import pytest

from hl_observer.backtesting.copy_vault_executable import execute_metaorder
from hl_observer.backtesting.copy_vault_protocol import paper_profile, protocol_signature


def _book(ts, bid, ask, line, profondeur):
    row = {"coin": "BTC", "ts_ms": ts, "bid": bid, "ask": ask, "capacity_usd": 1000.0,
           "source_line": line, "causal_observation": True, "connection_id": "fixture", "l2_gap_epoch": 0}
    if profondeur:
        row.update(bids5=[[bid, 20.0]], asks5=[[ask, 20.0]])
    return row


def test_signature_de_protocole_decrit_le_replay_taker():
    assert protocol_signature()["paper_profile"]["execution_style"] == "taker"


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("profondeur", [True, False])
def test_recu_prix_et_frais_taker(direction, profondeur):
    signal = {"metaorder_id": "test", "vault": "0xabc", "coin": "BTC", "direction": direction,
              "signal_ts_ms": 1000, "first_fill_ts_ms": 1000, "signal_source": "LIVE_WS",
              "causal_forward_eligible": True}
    books = [_book(1000, 100.0, 100.04, 1, profondeur),
             _book(61000, 100.5, 100.54, 2, profondeur),
             _book(361000, 101.0, 101.04, 3, profondeur)]
    trade, raison = execute_metaorder(signal, books, horizon_ms=300000)
    assert raison == "LIQUIDATABLE_NET" and trade is not None
    assert paper_profile().execution_style == "taker"
    assert trade["entry_execution_style"] == trade["exit_execution_style"] == "TAKER"
    assert trade["execution_pricing_policy"] == (
        "OBSERVED_OPPOSITE_BOOK_LEVELS_VWAP" if profondeur else "OBSERVED_OPPOSITE_TOP_ONLY"
    )
    assert trade["entry_price"] == pytest.approx(100.54 if direction == 1 else 100.5)
    assert trade["exit_price"] == pytest.approx(101.0 if direction == 1 else 101.04)
    attendu = trade["quantity"] * (trade["entry_price"] + trade["exit_price"]) * trade["execution_fee_rate_bps"] / 10000
    assert trade["fees_usd"] == pytest.approx(attendu)
    assert trade["fee_provenance_source"] == "CANONICAL_ECONOMIC_ASSUMPTION_REGISTRY"
