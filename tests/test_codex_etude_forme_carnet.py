import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / p) for p in ("src", "tools")]
import codex_etude_forme_carnet as etude  # noqa: E402
from codex_audit_fraicheur_forme_carnet import tranche_age  # noqa: E402

from hl_observer.collection.forward_poll_fills import TELECHARGE_RECU_EXTERNE_SOURCE  # noqa: E402


def signal(sens=1):
    source = TELECHARGE_RECU_EXTERNE_SOURCE
    return {"signal_ts_ms": 10_000, "coin": "BTC", "direction": sens,
            "causal_forward_eligible": True, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "signal_source": source, "first_event_id": "f1", "member_events": [
                {"event_id": "f1", "causal_forward_eligible": True, "source": source,
                 "ts_ms": 9_900, "local_receipt_at_ms": 10_000}]}


def carnet():
    return {"coin": "BTC", "ts_ms": 9_900, "received_at_ms": 9_900, "exchange_ts_ms": 9_800,
            "source": "CRYPTOHFTDATA_L2_WS", "data_origin": "REAL_OBSERVED_EXTERNAL",
            "connection_id": "cryptohftdata-l2:BTC", "causal_observation": True, "l2_gap_epoch": 0,
            "bid": 99, "ask": 100, "bids5": [[99-i, 1] for i in range(5)],
            "asks5": [[100+i, 1] for i in range(5)]}


def test_forme_distingue_le_cote_execute():
    ref = carnet()
    ref["asks5"][0][1] = 5
    assert etude.classer(signal(1), ref) == "CONCENTRE"
    assert etude.classer(signal(-1), ref) == "DIFFUS"


def test_seuil_inclusif():
    ref = carnet()
    ref["asks5"] = [[100, 4], [101, 100 / 101], [102, 100 / 102], [103, 100 / 103], [104, 100 / 104]]
    assert etude.classer(signal(), ref) == "CONCENTRE"


@pytest.mark.parametrize("modif, attendu", [
    ({"ts_ms": 10_001, "received_at_ms": 10_001}, "CARNET_NON_CAUSAL_OU_ANCIEN"),
    ({"coin": "ETH"}, "CARNET_INCONNU"),
    ({"causal_observation": False}, "CARNET_INCONNU"),
    ({"connection_id": "autre"}, "CARNET_INCONNU"),
    ({"asks5": [[100, 1], [101, 1], [102, 1], [103, 1]]}, "PROFONDEUR_INCOMPLETE"),
    ({"asks5": [[100, 1], [100, 2]]}, "CARNET_INCONNU"),
])
def test_donnees_inadmissibles(modif, attendu):
    assert etude.classer(signal(), {**carnet(), **modif}) == attendu


def test_signal_non_observe_refuse():
    assert etude.classer({**signal(), "causal_forward_eligible": False}, carnet()) == "SIGNAL_INCONNU"


def test_carnet_trop_ancien_refuse():
    ordre = {**signal(), "signal_ts_ms": 9_900 + etude.MAX_REFERENCE_LAG_MS + 1}
    assert etude.classer(ordre, carnet()) == "CARNET_NON_CAUSAL_OU_ANCIEN"


@pytest.mark.parametrize("age, classe", [
    (None, "INCONNU"), (True, "INCONNU"), (-1, "INCONNU"), (0, "0_1S"),
    (1000, "0_1S"), (1001, "1_5S"), (5000, "1_5S"), (5001, "5_30S"),
    (30000, "5_30S"), (30001, "PLUS_DE_30S"),
])
def test_tranches_age_sans_recouvrement(age, classe):
    assert tranche_age(age) == classe
