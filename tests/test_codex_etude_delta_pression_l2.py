import pytest

from tools.codex_etude_delta_pression_l2 import classer
from tools.codex_etude_reconstitution_l2 import indexer


def carnet(ts, bid_q, ask_q, **changes):
    return {"coin": "BTC", "ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "source": "HYPERLIQUID_L2_WS", "causal_observation": True, "data_origin": "REAL_OBSERVED",
            "connection_id": "c1", "l2_gap_epoch": 0, "bids5": [[99, bid_q]],
            "asks5": [[101, ask_q]], **changes}


def signal():
    return {"coin": "BTC", "action": "ADD", "direction": 1, "signal_ts_ms": 20_000,
            "signal_time_basis": "LOCAL_RECEIPT", "signal_source": "LIVE_WS",
            "causal_forward_eligible": True, "first_event_id": "e1", "member_events": [
                {"event_id": "e1", "source": "LIVE_WS", "ts_ms": 19_998,
                 "local_receipt_at_ms": 20_000, "causal_forward_eligible": True}]}


def test_pression_causale_directionnelle_et_sans_carnet_futur():
    rows = [carnet(10_000, 1, 1), carnet(20_000, 5, 1), carnet(20_001, 1, 100)]
    assert classer(signal(), indexer(rows)) == "RENFORCEMENT_ALIGNE"
    assert classer({**signal(), "direction": -1}, indexer(rows)) == "RENFORCEMENT_OPPOSE"
    assert classer(signal(), indexer([carnet(10_000, 1, 1), carnet(20_000, 1, 1)])) == "VARIATION_FAIBLE"


def test_pression_refuse_rupture_ambiguite_et_source_non_observee():
    assert classer(signal(), indexer([carnet(10_000, 1, 1), carnet(20_000, 5, 1, l2_gap_epoch=1)])) == "RUPTURE_L2"
    assert classer(signal(), indexer([carnet(10_000, 1, 1), carnet(20_000, 5, 1),
                                     carnet(20_000, 5, 1)])) == "HISTORIQUE_INSUFFISANT"
    assert classer(signal(), indexer([carnet(10_000, 1, 1), carnet(20_000, 5, 1,
                                     source="ESTIMATED")])) == "CARNET_INVALIDE"
    assert classer({**signal(), "causal_forward_eligible": False}, ([], [])) == "SIGNAL_INCONNU"
    with pytest.raises(ValueError):
        classer(signal(), ([], []), seuil=float("nan"))
