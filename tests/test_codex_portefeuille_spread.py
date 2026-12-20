import codex_portefeuille_spread as etude


def test_filtre_spread_refuse_inconnu_et_respecte_le_seuil(monkeypatch):
    ordre = {"coin": "BTC"}
    monkeypatch.setattr(etude, "features", lambda *_: None)
    assert not etude.garder(ordre, {})
    monkeypatch.setattr(etude, "features", lambda *_: {"spread_bps": 10})
    assert etude.garder(ordre, {})
    monkeypatch.setattr(etude, "features", lambda *_: {"spread_bps": 10.01})
    assert not etude.garder(ordre, {})
