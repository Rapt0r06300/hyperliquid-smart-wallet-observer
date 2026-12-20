import pytest
from codex_etude_age_connexion import chronologie, classe


def carnet(ts, connexion="c1", epoch=0, **extra):
    return {"coin": "BTC", "ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "causal_observation": True, "data_origin": "REAL_OBSERVED",
            "source": "HYPERLIQUID_L2_WS", "connection_id": connexion, "l2_gap_epoch": epoch,
            "bid": 99, "ask": 101, "bids5": [[99, 2]], "asks5": [[101, 2]], **extra}


def test_age_est_observe_avant_signal_et_reset_aux_ruptures():
    lignes = [carnet(t) for t in (1000, 31_000, 61_000, 91_000, 121_000)]
    serie = chronologie(lignes + [carnet(122_000, "c2")], "BTC")
    assert classe(120_999, serie) == "RECENTE"
    assert classe(121_000, serie) == "STABLE_OBSERVEE"
    assert classe(122_000, serie) == "RECENTE"
    assert classe(152_001, serie) == "INCONNUE"
    assert classe(121_000, chronologie(lignes, "BTC")) == classe(121_000, serie)


def test_rupture_epoch_trou_et_ambiguite_ne_prolongent_pas_age():
    serie = chronologie([carnet(1000), carnet(2000, epoch=1), carnet(40_001, epoch=1),
                         carnet(40_001, "c2", 1)], "BTC")
    assert serie[1] == [0, 0, 0, None]
    assert classe(40_001, serie) == "INCONNUE"
    with pytest.raises(ValueError):
        chronologie([carnet(2000), carnet(1000)], "BTC")


def test_carnet_non_causal_ou_synthetique_ne_prouve_pas_la_continuite():
    serie = chronologie([carnet(1000), carnet(2000, "chaine:synthetique"),
                         carnet(3000, received_at_ms=4000)], "BTC")
    assert serie[1] == [0, None, None]
    assert classe(3000, serie) == "INCONNUE"
