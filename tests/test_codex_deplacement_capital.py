import pytest

from tools import codex_deplacement_capital as mesure


def test_comparaison_distingue_gain_deplacement_et_commun():
    ordres = [{"metaorder_id": str(i), "coin": "BTC"} for i in range(4)]
    ancien = dict(zip(map(str, range(4)), ("ADMIS", "ADMIS", "REFUS", "REFUS"), strict=True))
    nouveau = dict(zip(map(str, range(4)), ("ADMIS", "CANDIDAT_NON_ADMIS", "ADMIS", "REFUS"), strict=True))
    resultat = mesure.comparer(ordres, ancien, nouveau)
    assert resultat["par_marche"]["BTC"] == {"COMMUN": 1, "DEPLACE": 1, "GAGNE": 1, "NON_ADMIS": 1}
    assert sum(resultat["transitions"].values()) == 4
    with pytest.raises(ValueError, match="populations"):
        mesure.comparer(ordres, ancien, {})


def test_observation_refuse_identites_dupliquees():
    with pytest.raises(ValueError, match="dupliquées"):
        mesure.observer([{"metaorder_id": "x"}, {"metaorder_id": "x"}], {},
                        delai=100, horizon=200, reference=False)
