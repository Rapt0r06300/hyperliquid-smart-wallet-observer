import pytest

from tools.codex_divergence_l2 import accord_l1

SIGNAL = 10_000_000


def ordre(**champs):
    return {"coin": "BTC", "signal_ts_ms": SIGNAL, "direction": 1, "action": "ADD",
            "signal_source": "LIVE_POLL", "signal_time_basis": "LOCAL_RECEIPT",
            "causal_forward_eligible": True, "leader_notional_usd_at_signal": 150, **champs}


def carnet(**champs):
    return {"coin": "BTC", "ts_ms": SIGNAL - 1000, "received_at_ms": SIGNAL - 1000,
            "exchange_ts_ms": SIGNAL - 1001, "source": "HYPERLIQUID_L2_WS", "data_origin": "REAL_OBSERVED",
            "causal_observation": True, "connection_id": "c1", "l2_gap_epoch": 0,
            "bid": 99, "ask": 101, "bids5": [[99, 4]], "asks5": [[101, 1]], **champs}


def test_accord_et_desaccord_sur_les_niveaux_profonds():
    assert accord_l1(ordre(), [carnet()]) == "ACCORD_L1_L2"
    divergent = carnet(bids5=[[99, 1], [98, 20]], asks5=[[101, 2]])
    assert accord_l1(ordre(), [divergent]) == "DESACCORD_L1_L2"
    neutre = carnet(bids5=[[99, 101], [98, 100]], asks5=[[101, 99]])
    assert accord_l1(ordre(), [neutre]) == "L1_NEUTRE"


@pytest.mark.parametrize("champs", [{"received_at_ms": SIGNAL + 1}, {"data_origin": "ESTIMATED"},
                                    {"connection_id": ""}, {"causal_observation": False}])
def test_reference_non_causale_refusee(champs):
    assert accord_l1(ordre(), [carnet(**champs)]) == "REFERENCE_NON_CAUSALE"


def test_carnet_futur_ne_modifie_pas_le_signal():
    futur = carnet(ts_ms=SIGNAL + 1, received_at_ms=SIGNAL + 1,
                   bids5=[[99, 1], [98, 20]], asks5=[[101, 2]])
    assert accord_l1(ordre(), [carnet(), futur]) == "ACCORD_L1_L2"
    assert accord_l1(ordre(), [futur]) == "REFERENCE_ABSENTE"
