import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import codex_diagnostic_funding_desaccord as diagnostic  # noqa: E402


def test_observation_ne_retenu_que_les_refus_funding(monkeypatch):
    ordres = [{"id": 1}, {"id": 2}, {"id": 3}]

    def executer(ordre):
        return (None, "FUNDING_RATES_UNAVAILABLE") if ordre["id"] == 2 else (None, "AUTRE")

    def rejouer(orders, livres, **kwargs):
        assert kwargs["horizon"] == diagnostic.etude.CONFIG["holding_ms"]
        for ordre in orders:
            diagnostic.replay.execute_metaorder(ordre)

    monkeypatch.setattr(diagnostic.replay, "execute_metaorder", executer)
    monkeypatch.setattr(diagnostic, "rejouer", rejouer)
    assert diagnostic.observer_refus(ordres, {}) == [ordres[1]]
    assert diagnostic.replay.execute_metaorder is executer


def test_taux_seuls_ne_valident_pas_un_reglement(monkeypatch):
    appels = []

    def executer(*args, **kwargs):
        appels.append(kwargs)
        return None, "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"

    monkeypatch.setattr(diagnostic.replay, "execute_metaorder", executer)
    assert diagnostic.reexaminer({}, [], {"BTC": []}, (1, 2)) == "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"
    assert appels[0]["horizon_ms"] == diagnostic.etude.CONFIG["holding_ms"]
    assert appels[0]["couverture_funding_ms"] == (1, 2)

    monkeypatch.setattr(diagnostic.replay, "execute_metaorder", lambda *a, **k: ({}, "OK"))
    with pytest.raises(ValueError, match="prix oracle"):
        diagnostic.reexaminer({}, [], {"BTC": []}, (1, 2))
