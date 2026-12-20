"""Une réception externe historique ne prouve pas un forward du bot."""
from hl_observer.backtesting import copy_vault_causal_selection as C
from hl_observer.collection.forward_poll_fills import (
    TELECHARGE_RECU_EXTERNE_SOURCE,
    is_causal_replay_source,
    is_local_forward_source,
)


def _event(source):
    return {"event_id": "event", "ts_ms": 1_000, "received_at_ms": 1_400, "observed_at_ms": 1_400,
            "direction": 1, "coin": "ETH", "vault": "0xabc", "action": "OPEN", "dir": "Open Long",
            "taille_usd": 100.0, "move_frac": 0.0, "source": source, "is_snapshot": False}


def test_externe_reste_rejouable_sans_devenir_forward():
    assert is_causal_replay_source(TELECHARGE_RECU_EXTERNE_SOURCE)
    assert not is_local_forward_source(TELECHARGE_RECU_EXTERNE_SOURCE)
    metaordres, _ = C.cluster_metaorders([_event(TELECHARGE_RECU_EXTERNE_SOURCE)])
    assert len(metaordres) == 1
    assert metaordres[0]["signal_ts_ms"] == 1_400
    assert metaordres[0]["signal_time_basis"] == "EXTERNAL_RECEIPT_WITH_MARGIN"
    # Le drapeau historique reste lisible par le laboratoire exploratoire.
    assert metaordres[0]["causal_forward_eligible"] is True
    selection, _, _ = C.select_causal_protocol_inputs(metaordres, {})
    assert not selection


def test_rejeu_forward_refuse_meme_un_ancien_drapeau_positif():
    from hl_observer.backtesting.copy_vault_executable import replay_metaorders

    ancien = {"signal_ts_ms": 1_400, "signal_source": TELECHARGE_RECU_EXTERNE_SOURCE,
              "signal_time_basis": "LOCAL_RECEIPT", "causal_forward_eligible": True}
    trades, diagnostics = replay_metaorders([ancien], {}, horizon_ms=60_000,
                                             require_causal_observation=True, require_local_forward_source=True)
    assert trades == [] and diagnostics["NON_LOCAL_FORWARD_SOURCE"] == 1


def test_preuve_temporelle_refuse_un_trade_externe():
    from hl_observer.backtesting.copy_vault_evidence import temporal_evidence

    ancien = {"signal_source": TELECHARGE_RECU_EXTERNE_SOURCE, "signal_time_basis": "LOCAL_RECEIPT",
              "causal_forward_eligible": True}
    preuve = temporal_evidence({"trades": {"forward": [ancien]}})
    assert preuve["forward"]["causal_live_only"] is False


def test_forward_local_conserve_et_externe_sans_reception_non_antidate():
    local, _ = C.cluster_metaorders([_event("LIVE_WS")])
    assert local[0]["causal_forward_eligible"] is True
    assert local[0]["signal_time_basis"] == "LOCAL_RECEIPT"
    absent = _event(TELECHARGE_RECU_EXTERNE_SOURCE)
    del absent["received_at_ms"]
    external, _ = C.cluster_metaorders([absent])
    assert not is_local_forward_source(external[0]["signal_source"])
    assert external[0]["signal_time_basis"] == "EXCHANGE_EVENT_TIME_REPLAY_ONLY"
