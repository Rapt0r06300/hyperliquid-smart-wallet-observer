"""Le classement d'un signal ne doit pas voir les fills futurs."""
from __future__ import annotations

from copy import deepcopy

import pytest

from tools.codex_etude_burst_observe import nombre_fills_observes


def _signal():
    event = {"event_id": "a", "ts_ms": 9900, "local_receipt_at_ms": 10000,
             "source": "LIVE_WS", "causal_forward_eligible": True}
    return {"signal_ts_ms": 10000, "signal_time_basis": "LOCAL_RECEIPT", "signal_source": "LIVE_WS",
            "causal_forward_eligible": True, "first_event_id": "a", "member_events": [event]}


def test_fills_futurs_et_doublons_ne_changent_pas_le_compte():
    signal = _signal()
    signal["member_events"].extend([deepcopy(signal["member_events"][0]),
                                    {"local_receipt_at_ms": 10001, "event_id": "futur"}])
    assert nombre_fills_observes(signal, 1000) == 1
    signal["member_events"].append({**signal["member_events"][0], "event_id": "b"})
    assert nombre_fills_observes(signal, 1000) == 2


@pytest.mark.parametrize("patch", [{"local_receipt_at_ms": None}, {"ts_ms": 10001},
                                    {"source": "BACKFILL"}, {"event_id": ""},
                                    {"causal_forward_eligible": False}])
def test_identite_et_horloge_inconnues_refusees(patch):
    signal = _signal()
    signal["member_events"][0].update(patch)
    assert nombre_fills_observes(signal, 1000) is None


def test_fenetre_et_premier_fill_obligatoires():
    signal = _signal()
    assert nombre_fills_observes(signal, 1000) == 1
    assert nombre_fills_observes(signal, 0) is None
    signal["first_event_id"] = []
    assert nombre_fills_observes(signal, 1000) is None
