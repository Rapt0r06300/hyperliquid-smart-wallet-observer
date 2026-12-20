import pytest

from hl_observer.market.execution_constraints import (
    MOTIF_COTATION_INCONNUE,
    MOTIF_PRECISION_INCONNUE,
    MOTIF_PRIX_INVALIDE,
    MOTIF_TAILLE_INVALIDE,
    valider_ordre,
)


@pytest.mark.parametrize("sz", [None, True, -1, 7, 2.5, "2"])
def test_precision_inconnue_ferme_validation(sz):
    verdict = valider_ordre(prix=100, taille=1, sz_decimals=sz)
    assert not verdict.valide and verdict.motif == MOTIF_PRECISION_INCONNUE


@pytest.mark.parametrize("valeur", [None, True, 0, -1, float("nan"), float("inf"), 1e308])
@pytest.mark.parametrize(("champ", "motif"), [("prix", MOTIF_PRIX_INVALIDE), ("taille", MOTIF_TAILLE_INVALIDE)])
def test_valeurs_non_representables_refusees(champ, motif, valeur):
    parametres = {"prix": 100, "taille": 1, "sz_decimals": 2, champ: valeur}
    verdict = valider_ordre(**parametres)
    assert not verdict.valide and verdict.motif == motif


@pytest.mark.parametrize("cotation", [None, True, 0, -1, float("nan"), float("inf")])
def test_post_only_sans_cotation_fiable_refuse(cotation):
    verdict = valider_ordre(prix=100, taille=1, sz_decimals=2, post_only=True, meilleur_oppose=cotation)
    assert not verdict.valide and verdict.motif == MOTIF_COTATION_INCONNUE


def test_minimum_exact_apres_arrondi():
    assert valider_ordre(prix=100, taille=0.1, sz_decimals=2).valide
    assert not valider_ordre(prix=100, taille=0.099, sz_decimals=2).valide
