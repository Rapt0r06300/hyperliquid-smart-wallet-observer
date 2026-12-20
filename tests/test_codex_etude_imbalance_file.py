"""Vérifie la causalité et les seuils de l'étude exploratoire L1."""
import pytest

from tools import codex_etude_imbalance_file as etude


def signal(sens=1):
    source = "TELECHARGE_RECU_EXTERNE"
    return {"action": "ADD", "signal_ts_ms": 100_000, "coin": "BTC", "direction": sens,
            "causal_forward_eligible": True, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "signal_source": source, "first_event_id": "f1", "member_events": [
                {"event_id": "f1", "causal_forward_eligible": True, "source": source,
                 "ts_ms": 99_990, "local_receipt_at_ms": 100_000}]}


def book(ts=99_999, bid_qty=3, ask_qty=2):
    bid, ask = 10_000, 10_002
    return {"coin": "BTC", "ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "source": "CRYPTOHFTDATA_L2_WS", "data_origin": "REAL_OBSERVED_EXTERNAL",
            "connection_id": "cryptohftdata-l2:BTC", "causal_observation": True,
            "l2_gap_epoch": 0, "bid": bid, "ask": ask,
            "bids5": [[bid-i, bid_qty] for i in range(5)],
            "asks5": [[ask+i, ask_qty] for i in range(5)]}


@pytest.mark.parametrize("sens,bid,ask,attendu", [
    (1, 3, 2, "ALIGNE"), (-1, 3, 2, "OPPOSE"), (1, 2, 3, "OPPOSE"),
    (-1, 2, 3, "ALIGNE"), (1, 1, 1, "NEUTRE"), (1, 2.9, 2, "NEUTRE"),
])
def test_imbalance_et_seuil(sens, bid, ask, attendu):
    assert etude.classer(signal(sens), etude.indexer([book(bid_qty=bid, ask_qty=ask)])) == attendu


def test_futur_simultane_et_perime_exclus():
    assert etude.classer(signal(), etude.indexer([book(97_500)])) == "ALIGNE"
    assert etude.classer(signal(), etude.indexer([book(97_499)])) == "CARNET_INSUFFISANT"
    assert etude.classer(signal(), etude.indexer([book(100_000), book(100_001)])) == "CARNET_INSUFFISANT"
    assert etude.classer(signal(), etude.indexer([book(), book(100_001, 1, 9)])) == "ALIGNE"


def test_ambiguite_et_provenance():
    assert etude.classer(signal(), etude.indexer([book(), book()])) == "CARNET_INSUFFISANT"
    for changement in ({"causal_observation": False}, {"coin": "ETH"}, {"checkpoint_id": "x"},
                       {"source": "BACKFILL"}, {"received_at_ms": 100_000}, {"bids5": [[10000, 0]]}):
        assert etude.classer(signal(), etude.indexer([{**book(), **changement}])) == "CARNET_INVALIDE"
    for changement in ({"action": "CLOSE"}, {"signal_source": "BACKFILL"}, {"direction": True}):
        assert etude.classer({**signal(), **changement}, etude.indexer([book()])) == "SIGNAL_INCONNU"
