from __future__ import annotations

import pytest

from tools.codex_diagnostic_reconstitution_l2 import diagnostic
from tools.codex_etude_reconstitution_l2 import classer, indexer


def carnet(ts: int, taille: float, **overrides) -> dict:
    return {"ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "coin": "BTC", "causal_observation": True, "data_origin": "REAL_OBSERVED",
            "source": "HYPERLIQUID_L2_WS", "connection_id": "native", "l2_gap_epoch": 2,
            "bids5": [[99.0, taille]], "asks5": [[101.0, taille]], **overrides}


def signal(**overrides) -> dict:
    return {"signal_ts_ms": 30_000, "direction": 1, "coin": "BTC",
            "causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT",
            "signal_source": "LIVE_WS", **overrides}


def classe(rows, ordre=None):
    return classer(ordre or signal(), indexer(rows), recul_ms=10_000, retard_max_ms=5_000, ratio_min=1.1)


def test_reconstitution_causale_et_invariance_au_futur():
    rows = [carnet(20_000, 10), carnet(30_000, 12)]
    assert classe(rows) == "RECONSTITUTION"
    assert classe([*rows, carnet(30_001, 1000)]) == "RECONSTITUTION"
    assert classe([carnet(20_000, 10), carnet(30_000, 9)]) == "AUTRE"


@pytest.mark.parametrize("modification, attendu", [
    ({"connection_id": "autre"}, "RUPTURE_L2"),
    ({"l2_gap_epoch": 3}, "RUPTURE_L2"),
    ({"received_at_ms": 30_001}, "CARNET_NON_CAUSAL_OU_INVALIDE"),
    ({"data_origin": "BACKFILL"}, "CARNET_NON_CAUSAL_OU_INVALIDE"),
    ({"connection_id_observee": "native"}, "CARNET_NON_CAUSAL_OU_INVALIDE"),
    ({"asks5": [[98, 1]]}, "CARNET_NON_CAUSAL_OU_INVALIDE"),
])
def test_refus_si_preuve_manquante(modification, attendu):
    assert classe([carnet(20_000, 10), carnet(30_000, 12, **modification)]) == attendu


def test_ambiguite_et_historique_absent():
    assert classe([carnet(20_000, 10), carnet(30_000, 12), carnet(30_000, 13)]) == "HISTORIQUE_INSUFFISANT"
    assert classe([carnet(30_000, 12)]) == "HISTORIQUE_INSUFFISANT"
    assert classe([carnet(20_000, 10)], signal(causal_forward_eligible=False)) == "SIGNAL_INCONNU"


@pytest.mark.parametrize("dates, attendu", [
    ([], "DEUX_REFERENCES_ABSENTES_OU_AMBIGUES"),
    ([20_000], "REFERENCE_SIGNAL_ABSENTE_OU_AMBIGUE"),
    ([30_000], "REFERENCE_ANTERIEURE_ABSENTE_OU_AMBIGUE"),
    ([20_000, 30_000], "DEUX_REFERENCES_TEMPORELLES_PRESENTES"),
])
def test_diagnostic_separe_les_deux_lacunes(dates, attendu):
    assert diagnostic(30_000, indexer([carnet(t, 1) for t in dates]), 10_000, 5_000) == attendu
