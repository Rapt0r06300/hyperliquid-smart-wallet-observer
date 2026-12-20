import pytest

from tools.codex_hypothese_l2 import DELAI_MS, HORIZON_MS, decision, sans_reglement_possible

SIGNAL = 10_000_000


def ordre(**champs):
    return {"coin": "BTC", "signal_ts_ms": SIGNAL, "direction": 1, "action": "ADD",
            "signal_source": "LIVE_POLL", "signal_time_basis": "LOCAL_RECEIPT",
            "causal_forward_eligible": True, "leader_notional_usd_at_signal": 150,
            "leader_notional_usd": 5000, **champs}


def carnet(**champs):
    return {"coin": "BTC", "ts_ms": SIGNAL - 1000, "received_at_ms": SIGNAL - 1000,
            "exchange_ts_ms": SIGNAL - 1001, "source": "HYPERLIQUID_L2_WS", "data_origin": "REAL_OBSERVED",
            "causal_observation": True, "connection_id": "c1", "l2_gap_epoch": 0,
            "bid": 99, "ask": 101, "bids5": [[99, 4]], "asks5": [[101, 1]], **champs}


def test_decision_utilise_la_taille_au_signal_et_non_le_total_final():
    assert decision(ordre(), [carnet()]) == "RETENU"
    assert decision(ordre(leader_notional_usd_at_signal=50), [carnet()]) == "TAILLE_INSUFFISANTE"
    assert decision(ordre(leader_notional_usd_at_signal=None), [carnet()]) == "TAILLE_INCONNUE"
    assert decision(ordre(direction=-1), [carnet()]) == "PENCHE_INSUFFISANT"


@pytest.mark.parametrize("champs", [
    {"received_at_ms": SIGNAL + 1}, {"exchange_ts_ms": SIGNAL + 1}, {"connection_id": ""},
    {"l2_gap_epoch": None}, {"source": "BACKFILL"}, {"data_origin": "ESTIMATED"},
    {"causal_observation": False}, {"coin": "ETH"}, {"checkpoint_id": "autre"},
])
def test_reference_non_causale_ou_non_identifiee_refusee(champs):
    assert decision(ordre(), [carnet(**champs)]) == "REFERENCE_NON_CAUSALE"


def test_carnet_futur_ne_change_pas_la_decision():
    assert decision(ordre(), [carnet(), carnet(ts_ms=SIGNAL + 1, received_at_ms=SIGNAL + 1)]) == "RETENU"
    assert decision(ordre(), [carnet(ts_ms=SIGNAL + 1)]) == "REFERENCE_ABSENTE"
    assert decision(ordre(), [carnet(ts_ms=SIGNAL + 1), carnet()]) == "REFERENCES_DESORDONNEES"


@pytest.mark.parametrize("champs", [{"action": "OPEN"}, {"coin": "DOGE"}, {"direction": True},
                                    {"signal_source": "REST_BACKFILL"}, {"signal_time_basis": "EXCHANGE"}])
def test_hors_perimetre(champs):
    assert decision(ordre(**champs), [carnet()]) == "HORS_PERIMETRE"


def test_fenetre_de_funding_inclut_les_retards_maximaux():
    heure = 3_600_000
    horizon = 900_000
    assert not sans_reglement_possible(10 * heure + 1000, HORIZON_MS)
    assert sans_reglement_possible(10 * heure + 1000, horizon)
    assert not sans_reglement_possible(11 * heure - DELAI_MS, horizon)
    # Une sortie au règlement est ambiguë même si l'entrée arrive au plus tôt.
    assert not sans_reglement_possible(11 * heure - DELAI_MS - horizon - 60_000, horizon)
    assert sans_reglement_possible(11 * heure - DELAI_MS - horizon - 60_001, horizon)
    for valeur in (None, True, 0, float("nan")):
        assert not sans_reglement_possible(valeur, HORIZON_MS)
