from tools import codex_portefeuille_reference as experience


def test_portefeuille_utilise_connexion_reference_et_restaure_executeur(monkeypatch):
    rows = [{"ts_ms": t, "received_at_ms": t, "exchange_ts_ms": t - 1,
             "causal_observation": True, "data_origin": "REAL_OBSERVED", "source": "HYPERLIQUID_L2_WS",
             "connection_id": c, "l2_gap_epoch": 0}
            for t, c in ((990, "a"), (1100, "b"), (1300, "b"))]
    ordre = {"coin": "BTC", "signal_ts_ms": 1000}
    appels = []

    def executer(metaordre, livres, **options):
        appels.append((metaordre, livres, options))
        return None, "STALE_OR_MISSING_ENTRY_BOOK"

    def simuler(ordres, livres, **options):
        assert options["require_causal_observation"] and options["require_local_forward_source"]
        _, raison = experience.replay.execute_metaorder(ordres[0], livres["BTC"], horizon_ms=200)
        return [], {"metaorders_considered": 1, "completed_positions": 0, raison: 1}

    monkeypatch.setattr(experience.replay, "execute_metaorder", executer)
    monkeypatch.setattr(experience.replay, "replay_metaorders", simuler)
    resultat = experience.portefeuille([ordre], {"BTC": rows}, delai=100, horizon=200)
    assert appels[0][1] == [rows[0]] and appels[0][2]["copy_delay_ms"] == 100
    assert experience.replay.execute_metaorder is executer
    assert resultat["couverture"]["status"] == "UNPROVEN"
    assert resultat["pnl_paper_partiel_usd"] is None
