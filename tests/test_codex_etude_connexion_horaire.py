from tools import codex_etude_connexion_horaire as etude


def test_comparaison_memes_ordres_delai_horizon(monkeypatch):
    appels = []

    def moteur(nom):
        def simuler(ordres, livres, *, delai, horizon):
            appels.append((nom, ordres, livres, delai, horizon))
            return {"moteur": nom}
        return simuler

    monkeypatch.setattr(etude, "standard", moteur("standard"))
    monkeypatch.setattr(etude, "reference_connexion", moteur("reference"))
    ordres, livres = [{"signal_ts_ms": 123}], {"BTC": []}
    resultat = etude.comparer(ordres, livres, delai=60_000, horizon=900_000)
    assert resultat == {"standard": {"moteur": "standard"}, "connexion_reference": {"moteur": "reference"}}
    assert [a[0] for a in appels] == ["standard", "reference"]
    assert all(a[1:] == (ordres, livres, 60_000, 900_000) for a in appels)
