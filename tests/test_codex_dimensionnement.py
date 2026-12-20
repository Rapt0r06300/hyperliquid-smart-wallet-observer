import pytest

from tools import codex_dimensionnement as mesure


@pytest.mark.parametrize("taille", [0, -1, float("nan"), float("inf"), 51, True])
def test_tailles_invalides_refusees(taille):
    with pytest.raises(ValueError, match="notionnel"):
        mesure.mesurer([], {}, notionnel=taille, delai=100, horizon=200)


def test_taille_transmise_au_moteur_et_pnl_censure_exclu(monkeypatch):
    appels = []

    def executer(*args, **kwargs):
        appels.append(kwargs)

    def portefeuille(*args, **kwargs):
        mesure.replay.execute_metaorder({}, [], copy_delay_ms=100)
        return {"positions": 0, "comptage": {}, "couverture": {"status": "UNPROVEN"},
                "portefeuille_reconciliable": False, "pnl_paper_partiel_usd": None,
                "pnl_exploratoire_censure_usd": "999"}

    monkeypatch.setattr(mesure.replay, "execute_metaorder", executer)
    monkeypatch.setattr(mesure, "portefeuille", portefeuille)
    resultat = mesure.mesurer([], {}, notionnel=24, delai=100, horizon=200)
    assert appels == [{"copy_delay_ms": 100, "notional_usd": 24}]
    assert "pnl_exploratoire_censure_usd" not in resultat
    assert mesure.replay.execute_metaorder is executer
