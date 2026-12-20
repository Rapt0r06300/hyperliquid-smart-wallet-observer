from tools.codex_audit_crossed_copyvault import aggressivite


def signal(crossed):
    source = "TELECHARGE_RECU_EXTERNE"
    return {"signal_ts_ms": 100, "signal_source": source, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "causal_forward_eligible": True, "first_event_id": "a", "member_events": [
                {"event_id": "a", "source": source, "ts_ms": 98, "local_receipt_at_ms": 100,
                 "causal_forward_eligible": True, "crossed": crossed}]}


def test_seul_le_cote_preneur_du_premier_fill_est_utilise():
    assert aggressivite(signal(True)) == "TAKER"
    assert aggressivite(signal(False)) == "MAKER"
    assert aggressivite(signal(None)) == "CROSSED_INCONNU"
    assert aggressivite(signal(1)) == "CROSSED_INCONNU"


def test_fill_futur_ou_source_inconnue_rejetes():
    row = signal(True)
    row["member_events"][0]["local_receipt_at_ms"] = 101
    assert aggressivite(row) == "SIGNAL_INCONNU"
    row = signal(True)
    row["member_events"][0]["source"] = "INCONNUE"
    assert aggressivite(row) == "SIGNAL_INCONNU"
