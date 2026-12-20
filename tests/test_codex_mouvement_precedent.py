import pytest

from hl_observer.collection.forward_poll_fills import TELECHARGE_RECU_EXTERNE_SOURCE
from tools.codex_etude_mouvement_precedent import classer


def ordre(sens=1):
    source = TELECHARGE_RECU_EXTERNE_SOURCE
    return {"action": "ADD", "direction": sens, "coin": "BTC", "signal_ts_ms": 30_000,
            "causal_forward_eligible": True, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "signal_source": source, "first_event_id": "e1", "member_events": [
                {"event_id": "e1", "source": source, "causal_forward_eligible": True,
                 "ts_ms": 29_000, "local_receipt_at_ms": 30_000}]}


def carnet(ts, bid, epoch=0):
    return {"coin": "BTC", "ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 10,
            "causal_observation": True, "data_origin": "REAL_OBSERVED_EXTERNAL",
            "source": "CRYPTOHFTDATA_L2_WS", "connection_id": "cryptohftdata-l2:BTC",
            "l2_gap_epoch": epoch, "bid": bid, "ask": bid + 2,
            "bids5": [[bid, 10]], "asks5": [[bid + 2, 10]]}


def classe(o, rows):
    return classer(o, ([r["ts_ms"] for r in rows], rows), recul_ms=10_000, retard_max_ms=5_000)


@pytest.mark.parametrize("sens, attendu", [(1, "ALIGNE"), (-1, "OPPOSE")])
def test_sens_du_mouvement_connu(sens, attendu):
    assert classe(ordre(sens), [carnet(20_000, 99), carnet(30_000, 100),
                               carnet(31_000, 200)]) == attendu


def test_stable_et_ruptures_refusees():
    assert classe(ordre(), [carnet(20_000, 99), carnet(30_000, 99)]) == "STABLE"
    assert classe(ordre(), [carnet(20_000, 99), carnet(30_000, 100, 1)]) == "RUPTURE_L2"
    assert classe(ordre(), [carnet(14_000, 99), carnet(30_000, 100)]) == "CARNET_INSUFFISANT"
    assert classe(ordre(), [carnet(20_000, 99), carnet(30_001, 100)]) == "CARNET_INSUFFISANT"


@pytest.mark.parametrize("invalid", [{"received_at_ms": 30_001}, {"coin": "ETH"},
                                     {"source": "UNKNOWN"}, {"bid": 80}])
def test_carnet_non_prouve_refuse(invalid):
    assert classe(ordre(), [carnet(20_000, 99), {**carnet(30_000, 100), **invalid}]) == "CARNET_INVALIDE"


def test_confirmation_future_refusee():
    o = ordre()
    o["member_events"][0]["local_receipt_at_ms"] = 30_001
    assert classe(o, [carnet(20_000, 99), carnet(30_000, 100)]) == "SIGNAL_INCONNU"
