import pytest

from tools.codex_precision_dimensionnement import examiner_taille


@pytest.mark.parametrize("sz", [None, -1, 7, True, 2.5])
def test_precision_inconnue_refusee(sz):
    assert examiner_taille({"coin": "BTC", "quantity": 1, "entry_price": 100}, {"BTC": sz}) == "PRECISION_NON_PROUVEE"


@pytest.mark.parametrize("valeur", [None, True, 0, -1, float("nan"), float("inf")])
@pytest.mark.parametrize("champ", ["quantity", "entry_price"])
def test_entrees_invalides_refusees(champ, valeur):
    trade = {"coin": "BTC", "quantity": 1, "entry_price": 100, champ: valeur}
    assert examiner_taille(trade, {"BTC": 2}) == "QUANTITE_OU_PRIX_INVALIDE"


@pytest.mark.parametrize(("quantite", "prix", "attendu"), [
    (0.009, 1000, "QUANTITE_NULLE"),
    (0.019, 600, "SOUS_MINIMUM_ESTIME"),
    (0.019, 1000, "SCREENING_PASSE"),
])
def test_arrondi_vers_le_bas_et_minimum(quantite, prix, attendu):
    assert examiner_taille({"coin": "BTC", "quantity": quantite, "entry_price": prix}, {"BTC": 2}) == attendu
