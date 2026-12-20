import io
import json

import pytest

from tools import codex_etude_activite_autre_actif as etude


def signal(ts, ident, coin="ETH", vault="vault-a"):
    source = "TELECHARGE_RECU_EXTERNE"
    return {"signal_ts_ms": ts, "first_event_id": ident, "coin": coin, "vault": vault,
            "signal_source": source, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "causal_forward_eligible": True, "member_events": [
                {"event_id": ident, "source": source, "ts_ms": ts - 1,
                 "local_receipt_at_ms": ts, "causal_forward_eligible": True}]}


def flux(rows):
    return io.StringIO("".join(json.dumps(row) + "\n" for row in rows))


def test_autre_actif_strictement_anterieur_et_meme_vault():
    cible = signal(4_000_000, "cible")
    rows = [signal(3_900_000, "a", "BTC"), signal(3_950_000, "b", "BTC", "vault-b"),
            signal(4_000_000, "c", "SOL"), signal(4_000_001, "d", "SOL")]
    passes = etude.historiques(flux(rows), [cible])
    assert etude.classer(cible, passes["vault-a"], 1_000_000) == "AUTRE_ACTIF_OBSERVE"
    assert etude.classer(cible, passes.get("vault-b", []), 1_000_000) == "AUCUNE_AUTRE_OBSERVATION"
    assert etude.classer(cible, [(4_000_000, "BTC", "c"), (4_000_001, "BTC", "d"),
                                (3_900_000, "ETH", "a")], 1_000_000) == "AUCUNE_AUTRE_OBSERVATION"
    assert "vault-b" not in passes
    assert etude.classer(cible, [], 3_800_000) == "FENETRE_INCOMPLETE"


def test_source_non_observee_et_contradiction_ne_deviennent_pas_des_faits():
    cible = signal(4_000_000, "cible")
    invalide = signal(3_900_000, "a", "BTC")
    invalide["member_events"][0]["local_receipt_at_ms"] += 1
    assert etude.historiques(flux([invalide]), [cible]) == {}
    with pytest.raises(ValueError, match="contradictoire"):
        etude.historiques(flux([signal(3_900_000, "a", "BTC"),
                               signal(3_900_000, "a", "SOL")]), [cible])
    cible["causal_forward_eligible"] = False
    assert etude.classer(cible, [], 1_000_000) == "SIGNAL_INCONNU"
