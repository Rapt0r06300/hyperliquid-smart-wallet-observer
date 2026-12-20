from tools import codex_etude_delai as etude


def test_empreinte_etude_inclut_runtime_et_outil(monkeypatch):
    monkeypatch.setattr(etude, "sources_replay", lambda: {"runtime:identite_etude.v1": "abc"})
    sources = etude.empreintes_sources()
    assert sources["runtime:identite_etude.v1"] == "abc"
    assert len(sources["tools/codex_etude_delai.py"]) == 64


def test_les_delais_sont_apparies_sur_le_meme_signal():
    ordre = {"causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT", "signal_source": "LIVE_WS"}
    config = {"delays_ms": [60, 65, 75], "holding_ms_after_entry": 120,
              "notional_usd": 50, "reference_lag_ms": 30, "target_lag_ms": 30}
    appels = []

    def replay(_ordre, _livres, **options):
        delai = options["copy_delay_ms"]
        appels.append(delai)
        return ({"net_pnl_usd": delai / 100}, "OK") if delai != 65 else (None, "GAP")

    valeurs, refus = etude.comparer_ordre(ordre, [], config, executer=replay)
    assert appels == [60, 65, 75] and valeurs is None and refus == {65: "GAP"}


def test_un_signal_non_observe_n_est_jamais_rejoue():
    def interdit(*_args, **_kwargs):
        raise AssertionError("replay interdit")

    assert etude.comparer_ordre({}, [], {}, executer=interdit) == (None, {-1: "SIGNAL_NON_OBSERVE"})


def test_un_signal_externe_meme_marque_local_n_est_pas_rejoue():
    def interdit(*_args, **_kwargs):
        raise AssertionError("replay interdit")

    ordre = {"causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT",
             "signal_source": "TELECHARGE_RECU_EXTERNE"}
    assert etude.comparer_ordre(ordre, [], {}, executer=interdit) == (None, {-1: "SIGNAL_NON_OBSERVE"})
