from __future__ import annotations

import json

import pytest

from hl_observer.backtesting import copy_vault_labo_budget as B


def _corpus(tmp_path):
    tranche = tmp_path / "corpus" / "t001"
    tranche.mkdir(parents=True)
    (tranche / "MANIFESTE.json").write_text("{}", encoding="utf-8")
    return tranche.parent


def test_rejette_les_entrees_de_budget_non_mesurables():
    for value in (float("nan"), float("inf"), -1, True):
        with pytest.raises(B.BudgetLaboInvalide):
            B.budget_go(value)
    with pytest.raises(B.BudgetLaboInvalide):
        B.choisir_la_taille(lambda _seuil: {"carnets": -1}, 1.0)


def test_un_budget_manuel_reste_borne_a_la_ram_mesuree(tmp_path):
    espace = tmp_path / "rejeu"
    choix = B.taille_selon_la_memoire(espace, "100", planifier=lambda _:{"carnets":1}, memoire_libre=lambda:2.0)
    recu = json.loads((espace / B.CHOIX_DE_LA_TAILLE).read_text(encoding="utf-8"))
    assert choix is None and recu["budget_go"] == 0.8


def test_le_choix_reste_lie_au_corpus_aux_leaders_et_au_budget(tmp_path):
    corpus = _corpus(tmp_path)
    espace = tmp_path / "rejeu"
    options = dict(corpus=corpus,max_leaders=5,planifier=lambda _:{"carnets":1},memoire_libre=lambda:4.0)
    B.taille_selon_la_memoire(espace, "1.5", **options)
    with pytest.raises(B.BudgetLaboInvalide):
        B.taille_selon_la_memoire(espace, "1.0", **options)
    with pytest.raises(B.BudgetLaboInvalide):
        B.taille_selon_la_memoire(espace, "1.5", **{**options,"max_leaders":6})
    fichier = corpus / "t001" / "MANIFESTE.json"
    fichier.write_text('{"autre":true}', encoding="utf-8")
    with pytest.raises(B.BudgetLaboInvalide):
        B.taille_selon_la_memoire(espace, "1.5", **options)
    def mouvement(_):
        fichier.write_text('{"autre":false}', encoding="utf-8")
        return {"carnets":1}
    with pytest.raises(B.BudgetLaboInvalide):
        B.taille_selon_la_memoire(tmp_path / "neuf", "1.5", **{**options, "planifier":mouvement})


def test_la_reprise_ne_change_pas_de_populations_en_cas_de_pression_ram(tmp_path):
    espace = tmp_path / "rejeu"
    B.taille_selon_la_memoire(espace, "auto", planifier=lambda _:{"carnets":100_000}, memoire_libre=lambda:3.0)
    fichier = espace / B.CHOIX_DE_LA_TAILLE
    original = fichier.read_bytes()
    def pas_de_recalcul(_):
        pytest.fail("la sélection d'origine doit rester la même")
    with pytest.raises(B.BudgetLaboInsuffisant):
        B.taille_selon_la_memoire(espace, "auto", planifier=pas_de_recalcul, memoire_libre=lambda:1.0)
    assert B.taille_selon_la_memoire(espace, "auto", planifier=pas_de_recalcul, memoire_libre=lambda:3.0) is None
    assert fichier.read_bytes() == original


def test_le_plus_petit_corpus_trop_gros_ne_produit_pas_de_faux_choix(tmp_path):
    espace = tmp_path / "rejeu"
    with pytest.raises(B.BudgetLaboInsuffisant):
        B.taille_selon_la_memoire(espace, "auto", planifier=lambda _:{"carnets":2_000_000}, memoire_libre=lambda:1.0)
    assert not (espace / B.CHOIX_DE_LA_TAILLE).exists()
