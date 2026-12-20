import codex_diagnostic_funding as diagnostic
import pytest


def test_funding_ne_rejoue_que_les_refus_concernes(monkeypatch):
    appels = []

    def executer(*args, **kwargs):
        appels.append(kwargs)
        return None, "FUNDING_RATES_UNAVAILABLE" if len(appels) == 1 else "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"

    monkeypatch.setattr(diagnostic, "execute_metaorder", executer)
    resultat = diagnostic.comparer({}, [], {"BTC": [(1, 0)]}, (1, 10))
    assert resultat == ("FUNDING_RATES_UNAVAILABLE", "SETTLEMENT_ORACLE_PRICE_NOT_JOINED")
    assert appels[1]["couverture_funding_ms"] == (1, 10)
    assert appels[1]["require_causal_books"] is True
    monkeypatch.setattr(diagnostic, "execute_metaorder", lambda *a, **k: (None, "L2_CONNECTION_GAP_CROSSED"))
    assert diagnostic.comparer({}, [], {}, (1, 10)) is None


def test_taux_seuls_ne_peuvent_pas_valider_le_funding(monkeypatch):
    def executer(*args, **kwargs):
        return ({}, "OK") if "taux_funding" in kwargs else (None, "FUNDING_RATES_UNAVAILABLE")

    monkeypatch.setattr(diagnostic, "execute_metaorder", executer)
    with pytest.raises(ValueError, match="prix oracle"):
        diagnostic.comparer({}, [], {"BTC": [(1, 0)]}, (1, 10))
