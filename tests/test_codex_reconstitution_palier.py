from __future__ import annotations

import pytest

from tools.codex_etude_reconstitution_l2 import indexer
from tools.codex_etude_reconstitution_palier import classer


def signal(**overrides):
    return {"action": "ADD", "coin": "BTC", "direction": 1, "signal_ts_ms": 30_000,
            "causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT",
            "signal_source": "LIVE_WS", "first_event_id": "e1",
            "member_events": [{"event_id": "e1", "causal_forward_eligible": True,
                               "source": "LIVE_WS", "ts_ms": 29_999,
                               "local_receipt_at_ms": 30_000}], **overrides}


def carnet(ts, size, **overrides):
    return {"ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "coin": "BTC", "causal_observation": True, "data_origin": "REAL_OBSERVED",
            "source": "HYPERLIQUID_L2_WS", "connection_id": "native", "l2_gap_epoch": 2,
            "bids5": [[99.0, size]], "asks5": [[101.0, size]], **overrides}


def test_reconstitution_au_meme_prix_et_sans_information_future():
    rows = [carnet(20_000, 10), carnet(30_000, 15)]
    assert classer(signal(), indexer(rows)) == "RECONSTITUTION"
    assert classer(signal(), indexer(rows + [carnet(30_001, 1)])) == "RECONSTITUTION"
    assert classer(signal(), indexer([rows[0], carnet(30_000, 10)])) == "AUTRE_AU_MEME_PRIX"
    assert classer(signal(), indexer([rows[0], carnet(30_000, 15, asks5=[[102, 15]])])) == "PRIX_DEPLACE"


def test_vente_observe_le_cote_bid():
    rows = [carnet(20_000, 10), carnet(30_000, 15, asks5=[[102, 1]])]
    assert classer(signal(direction=-1), indexer(rows)) == "RECONSTITUTION"


@pytest.mark.parametrize("override, attendu", [
    ({"connection_id": "other"}, "RUPTURE_L2"),
    ({"l2_gap_epoch": 3}, "RUPTURE_L2"),
    ({"received_at_ms": 30_001}, "CARNET_INVALIDE"),
    ({"asks5": [[98, 1]]}, "CARNET_INVALIDE"),
])
def test_rejette_carnet_invalide_ou_rupture(override, attendu):
    assert classer(signal(), indexer([carnet(20_000, 10), carnet(30_000, 15, **override)])) == attendu


def test_signal_sans_reception_ou_reference_ambigue():
    assert classer(signal(member_events=[]), indexer([carnet(20_000, 10)])) == "SIGNAL_INCONNU"
    assert classer(signal(), indexer([carnet(20_000, 10), carnet(30_000, 15),
                                     carnet(30_000, 16)])) == "HISTORIQUE_INSUFFISANT"
