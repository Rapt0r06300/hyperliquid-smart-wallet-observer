import json

from tools import codex_mesure_apres_signal as outil


def test_mesure_compte_les_marches_absents_et_refuse_la_sortie_non_causale(tmp_path, monkeypatch):
    monkeypatch.setattr(outil, "verifier_tranche_preparee", lambda _: {"sha256_metaordres": "m", "sha256_carnets": "c"})
    base = {"action": "ADD", "causal_forward_eligible": True, "signal_source": "LIVE_POLL",
            "signal_time_basis": "LOCAL_RECEIPT", "signal_ts_ms": 1_000_000, "direction": 1}
    ordres = [dict(base, coin="BTC"), dict(base, coin="ETH")]
    (tmp_path / "metaordres.jsonl").write_text("".join(json.dumps(x) + "\n" for x in ordres), encoding="utf-8")

    def carnet(ts, causal=True):
        return {"coin": "BTC", "ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
                "bid": 99, "ask": 101, "connection_id": "c", "l2_gap_epoch": 0,
                "causal_observation": causal, "bids5": [[99, 1]], "asks5": [[101, 1]]}

    bloc = {"coin": "BTC", "carnets": [carnet(999_000), carnet(1_060_000), carnet(1_360_000, False)]}
    (tmp_path / "carnets.jsonl").write_text(json.dumps(bloc) + "\n", encoding="utf-8")
    resultat = outil.etudier(tmp_path)
    assert resultat["ordres"] == 2
    assert resultat["comptes"]["MARCHE_SANS_CARNET"] == 1
    assert resultat["comptes"]["SORTIE_NON_MESURABLE_300000"] == 1
    assert resultat["horizons"] == {}
