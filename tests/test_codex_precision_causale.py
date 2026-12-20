from tools import codex_precision_causale as outil


def test_precision_selectionnee_a_la_reception_du_signal(monkeypatch):
    monkeypatch.setattr(outil.replay, "execute_metaorder", lambda *a, **k: ({"quantity": 1, "entry_price": 100,
                                                                             "coin": "BTC"}, None))
    base = {"coin": "BTC", "signal_source": "LIVE_POLL", "signal_time_basis": "LOCAL_RECEIPT",
            "causal_forward_eligible": True}
    ordres = [dict(base, signal_ts_ms=t) for t in (99, 100, 199, 200, None)]
    ordres.append(dict(base, signal_ts_ms=100, signal_source="BACKFILL"))
    resultat = outil.mesurer(ordres, {}, {"BTC": ((100, 5), (200, 4))}, delai=1, horizon=2, notionnel=50)
    assert resultat["total"] == {"PRECISION_NON_PROUVEE": 2, "SCREENING_PASSE": 2,
                                 "SIGNAL_SANS_RECEPTION_PROUVEE": 1}
