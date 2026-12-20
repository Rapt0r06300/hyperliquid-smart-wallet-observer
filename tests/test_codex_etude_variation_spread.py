"""Tests de causalite de la variation du spread."""
import pytest

from tools import codex_etude_variation_spread as etude


def signal():
    source = "TELECHARGE_RECU_EXTERNE"
    return {"action": "ADD", "signal_ts_ms": 100_000, "coin": "BTC", "direction": 1,
            "causal_forward_eligible": True, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "signal_source": source, "first_event_id": "f1", "member_events": [
                {"event_id": "f1", "causal_forward_eligible": True, "source": source,
                 "ts_ms": 99_990, "local_receipt_at_ms": 100_000}]}


def book(ts, spread=2, epoch=0):
    bid, ask = 10_000, 10_000 + spread
    return {"coin": "BTC", "ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "source": "CRYPTOHFTDATA_L2_WS", "data_origin": "REAL_OBSERVED_EXTERNAL",
            "connection_id": "cryptohftdata-l2:BTC", "causal_observation": True,
            "l2_gap_epoch": epoch, "bid": bid, "ask": ask,
            "bids5": [[bid-i, 1] for i in range(5)], "asks5": [[ask+i, 1] for i in range(5)]}


@pytest.mark.parametrize("ancien,nouveau,attendu", [(4, 2, "ETROIT"), (2, 4, "ELARGI"),
                                                    (2, 2, "STABLE")])
def test_variation(ancien, nouveau, attendu):
    index = etude.indexer([book(90_000, ancien), book(99_999, nouveau)])
    assert etude.classer(signal(), index) == attendu


def test_futur_et_simultane_exclus():
    past = [book(90_000, 4), book(99_999, 2)]
    assert etude.classer(signal(), etude.indexer(past + [book(100_000, 9), book(100_001, 12)])) == "ETROIT"
    assert etude.classer(signal(), etude.indexer([book(90_000, 4), book(100_000, 2)])) == "CARNET_INSUFFISANT"


def test_rupture_ancien_doublon_et_invalidite():
    assert etude.classer(signal(), etude.indexer([book(90_000), book(99_999, epoch=1)])) == "RUPTURE_L2"
    assert etude.classer(signal(), etude.indexer([book(86_000), book(99_999)])) == "CARNET_INSUFFISANT"
    assert etude.classer(signal(), etude.indexer([book(90_000), book(99_999), book(99_999)])) == "CARNET_INSUFFISANT"
    invalide = {**book(99_999), "causal_observation": False}
    assert etude.classer(signal(), etude.indexer([book(90_000), invalide])) == "CARNET_INVALIDE"
    assert etude.classer({**signal(), "signal_source": "BACKFILL"}, etude.indexer([])) == "SIGNAL_INCONNU"


def test_carnet_non_chronologique():
    ancien, actuel = book(90_000), book(99_999)
    actuel["exchange_ts_ms"] = ancien["exchange_ts_ms"]
    assert etude.classer(signal(), etude.indexer([ancien, actuel])) == "CARNET_NON_CHRONOLOGIQUE"


def test_age_maximal_mesure_au_signal_et_non_a_la_milliseconde_precedente():
    avant = book(90_000, 4)
    assert etude.classer(signal(), etude.indexer([avant, book(97_500, 2)])) == "ETROIT"
    assert etude.classer(signal(), etude.indexer([avant, book(97_499, 2)])) == "CARNET_INSUFFISANT"
