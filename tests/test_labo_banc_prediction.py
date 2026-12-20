"""Banc de prédiction du cerveau du labo (4/12/2026, n° 328) : qui classe le mieux les essais AVANT qu'ils soient joués ?

Rejeu chronologique : blocs dans l'ordre de la suite ; chaque méthode n'apprend que sur les essais d'avant le bloc.
Jugé sur la note à MISE ÉGALE (l'objectif du cerveau) : sur 704 vrais essais, penchants additifs +0,13, substitut appris
à mise égale +0,24 (7 blocs sur 8). Une première version, jugée sur la note brute, avait surestimé l'écart.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import labo_banc_prediction as B  # noqa: E402

DOMAINES = {"a": list(range(10)), "b": list(range(10)), "muet": ["x", "y", "z"]}


def _essais(n: int) -> list[dict]:
    rng = random.Random(11)
    sortie = []
    for i in range(n):
        r = {"a": rng.randrange(10), "b": rng.randrange(10), "muet": rng.choice("xyz")}
        sortie.append({"sequence_index": i, "parameters": r, "note": 10.0 - 3.0 * abs(r["a"] - r["b"]) + rng.gauss(0, 1.0)})
    return sortie


def test_le_banc_rejoue_l_histoire_bloc_par_bloc_et_classe_les_methodes() -> None:
    rapport = B.evaluer(_essais(320), DOMAINES, bloc=40, blocs_d_apprentissage=3)
    assert rapport["blocs"] == 5
    assert rapport["methodes"]["substitut"]["rang_moyen"] > 0.7
    assert abs(rapport["methodes"]["hasard"]["rang_moyen"]) < 0.2
    assert rapport["methodes"]["substitut"]["rang_moyen"] > rapport["methodes"]["penchants"]["rang_moyen"]
    assert rapport["meilleure"] == "substitut"


def test_sans_assez_d_histoire_le_banc_ne_conclut_rien() -> None:
    rapport = B.evaluer(_essais(60), DOMAINES, bloc=40, blocs_d_apprentissage=3)
    assert rapport["blocs"] == 0 and rapport["meilleure"] is None


def test_comparaison_appariee_ne_favorise_pas_les_blocs_absents() -> None:
    comparaison = B._comparer_rangs({
        "penchants": {1: 0.3, 2: 0.2},
        "substitut": {1: 0.1, 3: 0.99},
    })
    assert comparaison["blocs_communs"] == 1
    assert comparaison["meilleure"] == "penchants"
    assert comparaison["comparaisons_appariees"]["substitut"]["ecart_moyen"] == pytest.approx(-0.2)


def test_comparaison_sans_bloc_commun_ou_ex_aequo_s_abstient() -> None:
    assert B._comparer_rangs({"penchants": {1: 0.3}, "substitut": {2: 0.9}})["meilleure"] is None
    assert B._comparer_rangs({"penchants": {1: 0.3}, "substitut": {1: 0.3}})["meilleure"] is None


def test_les_rangs_moyens_rendent_spearman_invariant_aux_permutations_d_ex_aequo() -> None:
    un = B._correlation_de_rang([0, 0, 1, 1], [0, 1, 2, 3])
    deux = B._correlation_de_rang([0, 0, 1, 1], [1, 0, 3, 2])

    assert un == pytest.approx(deux)
    assert un == pytest.approx(0.8944271909999159)
    assert B._correlation_de_rang([1, 1, 1], [1, 2, 3]) is None
    assert B._correlation_de_rang([1, 2, 3], [7, 7, 7]) is None


def test_un_modele_non_ajuste_est_non_mesure_et_le_repli_additif_reste_visible() -> None:
    essais = _essais(24)
    for essai in essais:
        essai["note"] = float(essai["note"])
    rapport = B.evaluer(essais, DOMAINES, bloc=12, blocs_d_apprentissage=1)

    assert rapport["blocs"] == 1
    assert rapport["methodes"]["substitut"]["blocs_predits"] == 0
    assert rapport["methodes"]["substitut"]["refus_par_motif"]["NOTES_VALIDES_INSUFFISANTES"] == 1
    assert rapport["methodes"]["substitut"]["rang_moyen"] is None
    assert rapport["methodes"]["penchants"]["blocs_predits"] == 1
    assert rapport["methodes"]["penchants"]["role"] == "REPLI_ADDITIF"
    assert rapport["normalisation_cible"] == "FACTEURS_AJUSTES_SUR_LE_PREFIXE_SEULEMENT"


def test_un_lot_cible_constant_est_declare_non_discriminant_sans_faux_meilleur_quart() -> None:
    essais = _essais(48)
    for essai in essais:
        essai["note"] = -8.0
    rapport = B.evaluer(essais, DOMAINES, bloc=12, blocs_d_apprentissage=2)

    assert rapport["blocs"] == 2
    assert rapport["couverture"]["blocs_non_discriminants"] == 2
    assert rapport["methodes"]["hasard"]["meilleur_quart_juste"] is None
    assert rapport["meilleure"] is None


def test_egalite_a_la_frontiere_du_quart_est_partagee_et_non_double_comptee() -> None:
    score, motif = B._taux_meilleur_quart(
        [2, 1, 1, 0, -1, -2, -3, -4],
        [10, 9, 8, 7, 6, 5, 4, 3],
    )

    assert motif is None
    assert score == pytest.approx(0.75)
    score_frontiere_cible, motif_frontiere_cible = B._taux_meilleur_quart(
        [0, 4, 3, 2, 1, -1, -2, -3],
        [10, 9, 9, 9, 8, 7, 6, 5],
    )
    # Une seule des trois cibles à 9 occupe la deuxième place du quart.
    assert motif_frontiere_cible is None and score_frontiere_cible == pytest.approx(1 / 3)
    assert B._taux_meilleur_quart([1] * 8, list(range(8))) == (None, "PREDICTIONS_NON_DISCRIMINANTES")
    assert B._taux_meilleur_quart(list(range(8)), [-8] * 8) == (None, "CIBLE_NON_DISCRIMINANTE")


def test_fenetre_recente_ne_lit_que_le_prefixe_passe(monkeypatch) -> None:
    vus = []

    def profil(campagnes, domaines, *, strates):
        vus.extend(campagnes[0][0])
        return {"x": [0.0, 1.0]}

    monkeypatch.setattr(B.A, "profil_des_reglages", profil)
    passe = [{"parameters": {"x": i % 2}, "note": i} for i in range(150)]
    bloc = [{"parameters": {"x": 1}, "note": -999999}]
    methode = B._methodes({"x": [0, 1]}, ())["penchants_recents"]
    assert methode(passe, bloc, 0) == [1.0]
    assert vus == passe[-B.FENETRE_RECENTE:]
    bloc[0]["note"] = 999999
    assert methode(passe, bloc, 0) == [1.0]


def test_les_lignes_sans_resultat_sont_comptabilisees_globalement_et_par_bloc() -> None:
    essais = _essais(48)
    for essai in essais:
        essai.pop("note")
    rapport = B.evaluer(essais, DOMAINES, bloc=12, blocs_d_apprentissage=2)

    assert rapport["essais"] == 48
    assert rapport["couverture"]["planifies"] == 48
    assert rapport["couverture"]["joues"] == 0
    assert rapport["couverture"]["mesurables"] == 0
    assert rapport["couverture"]["refus_par_motif"]["RESULTAT_ABSENT"] == 48
    assert rapport["couverture"]["blocs_mesurables"] == 0
    assert len(rapport["couverture"]["par_bloc"]) == 2
    assert all(b["planifies"] == 12 and b["mesurables"] == 0 for b in rapport["couverture"]["par_bloc"])
    assert rapport["methodes"]["substitut"]["blocs_predits"] == 0
    assert rapport["meilleure"] is None


def test_une_fenetre_avec_11_mesures_sur_12_est_visible_mais_non_scoree() -> None:
    essais = _essais(36)
    for essai in essais[-12:-1]:
        essai["note"] = float(essai["note"])
    essais[-1].pop("note")
    rapport = B.evaluer(essais, DOMAINES, bloc=12, blocs_d_apprentissage=2)
    dernier = rapport["couverture"]["par_bloc"][-1]

    assert dernier["planifies"] == 12
    assert dernier["joues"] == 11
    assert dernier["mesurables"] == 11
    assert dernier["etat"] == "INSUFFISANT_MOINS_DE_12_MESURES"
    assert rapport["couverture"]["blocs_mesurables"] == 0


def test_normalisation_mise_egale_est_gelée_sur_le_seul_prefixe() -> None:
    passe = ([{"parameters": {"mise": "petite"}, "note": 1.0} for _ in range(5)]
             + [{"parameters": {"mise": "grande"}, "note": 10.0} for _ in range(5)])
    avenir_a = [{"parameters": {"mise": "petite"}, "note": 2.0},
                {"parameters": {"mise": "grande"}, "note": 20.0}]
    avenir_b = [{"parameters": {"mise": "petite"}, "note": 200.0},
                {"parameters": {"mise": "grande"}, "note": 2000.0}]

    passe_a, cible_a = B._preparer_bloc_causal(passe, avenir_a, ("mise",))
    passe_b, cible_b = B._preparer_bloc_causal(passe, avenir_b, ("mise",))

    assert passe_a == passe_b == [5.5] * 10
    assert cible_a == [11.0, 11.0]
    assert cible_b == [1100.0, 1100.0]
