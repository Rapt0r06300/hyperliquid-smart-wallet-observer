from codex_etude_liquidite_signal import features, filtre

from hl_observer.backtesting.copy_vault_book_index import oublier_les_index


def carnet(ts, **modifications):
    return {"coin": "BTC", "ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "causal_observation": True, "data_origin": "REAL_OBSERVED",
            "source": "HYPERLIQUID_L2_WS", "connection_id": "c1", "l2_gap_epoch": 0,
            "bid": 99.99, "ask": 100.01, "bids5": [[99.99, 10]], "asks5": [[100.01, 10]],
            **modifications}


def test_caracteristiques_ne_lisent_pas_les_prix_futurs():
    ordre = {"signal_ts_ms": 2000, "coin": "BTC", "direction": 1}
    try:
        avant = features(ordre, [carnet(1500)])
        apres = features(ordre, [carnet(1500), carnet(2100, ask=999)])
        assert avant == apres
        assert avant["age_ms"] == 500 and avant["profondeur_entree"] is True
        assert filtre(avant, {"age_max_ms": 1000, "spread_max_bps": 10})
    finally:
        oublier_les_index()


def test_filtre_refuse_reception_future_et_profondeur_insuffisante():
    ordre = {"signal_ts_ms": 2000, "coin": "BTC", "direction": -1}
    config = {"age_max_ms": 1000, "spread_max_bps": 10}
    try:
        assert features(ordre, [carnet(1500, received_at_ms=2500)]) is None
        assert not filtre(None, config)
        faible = features(ordre, [carnet(1500, bids5=[[99.99, 0.001]])])
        assert faible is not None and not filtre(faible, config)
        assert not filtre({"age_ms": 1001, "spread_bps": 1, "profondeur_entree": True}, config)
        assert not filtre({"age_ms": 1, "spread_bps": 11, "profondeur_entree": True}, config)
    finally:
        oublier_les_index()
