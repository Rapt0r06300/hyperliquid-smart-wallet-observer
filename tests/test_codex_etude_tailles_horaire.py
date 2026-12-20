import pytest

from tools import codex_etude_tailles_horaire as etude


def test_tailles_transmises_au_moteur_et_restauration(monkeypatch):
    appels = []

    def executer(*args, **options):
        appels.append((args, options))
        return options["notional_usd"]

    def portefeuille(ordres, livres, *, delai, horizon):
        return etude.replay.execute_metaorder(ordres, livres, copy_delay_ms=delai, horizon_ms=horizon)

    monkeypatch.setattr(etude.replay, "execute_metaorder", executer)
    monkeypatch.setattr(etude, "portefeuille", portefeuille)
    resultat = etude.portefeuille_taille([], {}, delai=60_000, horizon=900_000)
    assert list(resultat.values()) == list(etude.TAILLES)
    assert [options["notional_usd"] for _, options in appels] == list(etude.TAILLES)
    assert all(options["copy_delay_ms"] == 60_000 for _, options in appels)
    assert etude.replay.execute_metaorder is executer


def test_restauration_apres_erreur(monkeypatch):
    original = etude.replay.execute_metaorder

    def panne(*_args, **_kwargs):
        raise RuntimeError("panne")

    monkeypatch.setattr(etude, "portefeuille", panne)
    with pytest.raises(RuntimeError, match="panne"):
        etude.portefeuille_taille([], {}, delai=60_000, horizon=900_000)
    assert etude.replay.execute_metaorder is original
