import pytest

from tools.codex_etude_acceleration_fills import classer


def signal(temps):
    return {"signal_ts_ms": 100_000, "causal_forward_eligible": True,
            "signal_time_basis": "LOCAL_RECEIPT", "signal_source": "LIVE_WS",
            "first_event_id": "0", "member_events": [
                {"event_id": str(i), "ts_ms": t, "local_receipt_at_ms": t + 10,
                 "causal_forward_eligible": True, "source": "LIVE_WS"} for i, t in enumerate(temps)]}


@pytest.mark.parametrize("temps,attendu", [
    ([50_000, 70_000, 75_000], "ACCELERATION"),
    ([50_000, 55_000, 75_000], "RALENTISSEMENT"),
    ([50_000, 60_000, 70_000], "INTERVALLES_COMPARABLES"),
    ([50_000, 50_000, 70_000], "INTERVALLES_INDETERMINES"),
    ([50_000, 60_000], "HORS_GROUPE_OU_INCONNU"),
])
def test_cadence_trois_fills(temps, attendu):
    assert classer(signal(temps), 60_000, 2) == attendu


def test_futur_ignore_et_source_invalide_refuse():
    s = signal([50_000, 70_000, 75_000])
    s["member_events"].append({"event_id": "future", "local_receipt_at_ms": 100_001})
    assert classer(s, 60_000, 2) == "ACCELERATION"
    s["member_events"][1]["source"] = "BACKFILL"
    assert classer(s, 60_000, 2) == "HORS_GROUPE_OU_INCONNU"
    with pytest.raises(ValueError):
        classer(s, 60_000, 1)
