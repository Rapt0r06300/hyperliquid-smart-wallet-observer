import io
import json

import pytest

from tools import codex_audit_sens_recent as audit


def signal(ts, ident, direction=1, vault="vault-a", coin="ETH"):
    source = "TELECHARGE_RECU_EXTERNE"
    return {"signal_ts_ms": ts, "first_event_id": ident, "direction": direction, "coin": coin,
            "vault": vault, "signal_source": source, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "causal_forward_eligible": True, "member_events": [
                {"event_id": ident, "source": source, "ts_ms": ts - 1,
                 "local_receipt_at_ms": ts, "causal_forward_eligible": True}]}


def flux(rows):
    return io.StringIO("".join(json.dumps(row) + "\n" for row in rows))


def test_sens_observe_strictement_avant_et_par_vault_et_actif():
    cible = signal(4_000_000, "cible")
    rows = [signal(3_900_000, "a", -1), signal(3_910_000, "b", 1, coin="BTC"),
            signal(3_920_000, "c", 1, vault="vault-b"), signal(4_000_000, "simultane", 1)]
    historique = audit.historiques(flux(rows), [cible])[('vault-a', 'ETH')]
    assert audit.classer(cible, historique, 1_000_000) == "SENS_OPPOSE_OBSERVE"
    assert audit.classer(cible, historique + [(3_950_000, 1, "d")], 1_000_000) == "MIXTE_OBSERVE"
    assert audit.classer(cible, [(4_000_000, -1, "b"), (4_000_001, 1, "c")], 1_000_000) == "AUCUN_SENS_OBSERVE"
    assert audit.classer(cible, [], 3_800_000) == "FENETRE_INCOMPLETE"


def test_contradiction_et_direction_invalide():
    cible = signal(4_000_000, "cible")
    with pytest.raises(ValueError, match="contradictoire"):
        audit.historiques(flux([signal(3_900_000, "a", 1), signal(3_900_000, "a", -1)]), [cible])
    cible["direction"] = True
    assert audit.classer(cible, [], 1_000_000) == "SIGNAL_INCONNU"
