import pytest

from hl_observer.research.deflated_sharpe import (
    deflated_sharpe_all_attempts,
    sharpe_depuis_votes,
)
from hl_observer.research.validation_stats import (
    alpha_spending,
    calculer_pbo_toutes_les_tentatives,
    intervalle_conforme,
    model_confidence_set,
    pbo_all_attempts,
    stationary_bootstrap,
)


def test_stationary_bootstrap_taille_et_determinisme():
    x = list(range(20))
    a = stationary_bootstrap(x, p=0.2, n=50, seed=1)
    assert a == stationary_bootstrap(x, p=0.2, n=50, seed=1)
    assert len(a) == 50 and all(len(s) == 20 for s in a)
    assert all(v in x for s in a for v in s)


@pytest.mark.parametrize("probability", [0.0, -0.1, 1.01, float("nan"), float("inf"), True])
def test_stationary_bootstrap_refuse_une_probabilite_de_bloc_invalide(probability):
    with pytest.raises(ValueError):
        stationary_bootstrap([1.0, 2.0, 3.0], p=probability, n=5)


def test_stationary_bootstrap_refuse_un_compte_et_des_retours_invalides():
    with pytest.raises(ValueError):
        stationary_bootstrap([1.0, 2.0], n=0)
    with pytest.raises(ValueError):
        stationary_bootstrap([1.0, float("nan")], n=5)


def test_mcs_garde_les_equivalents_elimine_les_pires():
    pertes = {
        "bon": [1.0, 1.2, 0.9, 1.1, 0.8] * 4,
        "bon2": [1.02, 1.19, 0.91, 1.08, 0.81] * 4,
        "nul": [49.0, 52.0, 48.0, 51.0, 50.0] * 4,
    }
    pertes = {nom: valeurs * 3 for nom, valeurs in pertes.items()}
    r = model_confidence_set(pertes, alpha=0.1, n_bootstrap=199, p=1.0)
    assert r["status"] == "COMPUTED"
    assert "nul" in r["elimines"] and "bon" in r["mcs"]
    assert r == model_confidence_set(pertes, alpha=0.1, n_bootstrap=199, p=1.0)


def test_mcs_ne_tranche_pas_sans_variance_estimable_ou_alignement():
    for pertes in ({"a": [1.0] * 8, "b": [2.0] * 8},
                   {"a": [1, 2, 3, 4], "b": [1, 2, 3]},
                   {"a": [1, 2, 3, float("nan")], "b": [1, 2, 3, 4]}):
        resultat = model_confidence_set(pertes)
        assert resultat["status"] == "UNMEASURABLE"
        assert resultat["elimines"] == []


def test_mcs_identical_models_are_retained():
    pertes = {"a": [1, 2, 3, 4, 5] * 8, "b": [1, 2, 3, 4, 5] * 8}
    resultat = model_confidence_set(pertes, n_bootstrap=99, p=1.0)
    assert resultat["status"] == "COMPUTED"
    assert resultat["mcs"] == ["a", "b"]
    assert resultat["tests"][0]["p_value"] == 1.0
    assert resultat["meilleur"] is None


def test_mcs_ne_designe_pas_de_gagnant_sans_comparaison_estimable():
    constant = model_confidence_set({"a": [1.0] * 400, "b": [2.0] * 400}, n_bootstrap=99)
    seul = model_confidence_set({"a": [1.0, 2.0, 3.0, 4.0]}, n_bootstrap=99)
    assert constant["status"] == "UNMEASURABLE" and constant["meilleur"] is None
    assert constant["meilleur_observe"] == "a"
    assert seul["meilleur"] is None and seul["meilleur_observe"] == "a"


def test_mcs_refuse_les_series_aux_trop_rares_blocs_attendus():
    resultat = model_confidence_set({"a": list(range(64)), "b": list(range(1, 65))}, p=0.1)
    assert resultat["status"] == "UNMEASURABLE"
    assert resultat["reason"] == "INSUFFICIENT_EXPECTED_BOOTSTRAP_BLOCKS"
    assert resultat["elimines"] == [] and resultat["meilleur"] is None
    assert resultat["promotion_eligible"] is False


def test_mcs_respecte_le_budget_sans_supprimer_de_modeles():
    resultat = model_confidence_set({"a": [1, 2, 3, 4], "b": [3, 1, 5, 2]}, max_work=1)
    assert resultat["status"] == "UNMEASURABLE"
    assert resultat["reason"] == "RESOURCE_BUDGET_EXCEEDED"
    assert resultat["mcs"] == ["a", "b"]


def test_alpha_spending_somme_a_alpha():
    for methode in ("bonferroni", "pocock", "obrien"):
        seuils = alpha_spending(4, alpha=0.05, methode=methode)
        assert len(seuils) == 4 and abs(sum(seuils) - 0.05) < 1e-9


@pytest.mark.parametrize("looks", [0, -1, True, 1.5])
def test_alpha_spending_refuse_un_nombre_de_regards_invalide(looks):
    with pytest.raises(ValueError):
        alpha_spending(looks)


@pytest.mark.parametrize("alpha", [0.0, -0.1, 1.0, 1.1, float("nan"), float("inf"), True])
def test_seuils_statistiques_refusent_alpha_hors_domaine(alpha):
    with pytest.raises(ValueError):
        alpha_spending(4, alpha=alpha)
    with pytest.raises(ValueError):
        intervalle_conforme([0.1, 0.2], alpha=alpha)


def test_intervalle_conforme_refuse_un_residu_non_fini_ou_booleen():
    with pytest.raises(ValueError):
        intervalle_conforme([0.1, float("nan")])
    with pytest.raises(ValueError):
        intervalle_conforme([0.1, True])


def test_conforme_couvre_la_cible():
    residus = [0.1, -0.2, 0.3, -0.4, 0.5, -0.05, 0.15, 0.12, -0.11]
    r = intervalle_conforme(residus, alpha=0.1)
    assert r["status"] == "FINITE_UNDER_EXCHANGEABILITY"
    couverts = sum(1 for e in residus if abs(e) <= r["demi_largeur"])
    assert couverts / len(residus) >= 0.9 - 1e-9


def test_conforme_avec_trop_peu_de_calibration_ne_fabrique_pas_de_borne():
    for residus in ([], [0.1] * 7, [0.1] * 8):
        resultat = intervalle_conforme(residus, alpha=0.1)
        assert resultat["demi_largeur"] is None
        assert resultat["status"] == "UNBOUNDED_INSUFFICIENT_CALIBRATION"


def test_conforme_couvre_neuf_des_dix_rangs_echangeables():
    valeurs = list(range(10))
    couverts = 0
    for i, futur in enumerate(valeurs):
        resultat = intervalle_conforme(valeurs[:i] + valeurs[i + 1:], alpha=0.1)
        couverts += futur <= resultat["demi_largeur"]
    assert couverts == 9


def test_pbo_conserve_et_refuse_une_tentative_non_objet():
    resultat = pbo_all_attempts([None, {"attempt_id": "a", "performance_by_block": [1, 2, 3, 4]}])
    assert resultat["status"] == "UNMEASURABLE"
    assert resultat["n_attempts_total"] == 2
    assert resultat["invalid_attempt_ids"] == ["<row:0>"]


def test_pbo_refuse_des_blocs_de_dates_differentes():
    attempts = [
        {"attempt_id": "a", "performance_by_block": [1, 2, 3, 4], "block_ids": [1, 2, 3, 4]},
        {"attempt_id": "b", "performance_by_block": [4, 3, 2, 1], "block_ids": [4, 3, 2, 1]},
    ]
    assert pbo_all_attempts(attempts)["status"] == "UNMEASURABLE"
    attempts[1]["block_ids"] = [1, 2, 3, 4]
    assert pbo_all_attempts(attempts)["block_alignment_verified"] is True
    del attempts[1]["block_ids"]
    assert pbo_all_attempts(attempts)["status"] == "UNMEASURABLE"


def test_pbo_compte_toutes_les_tentatives_et_reste_deterministe():
    attempts = [
        {"attempt_id": "a", "performance_by_block": [2, 2, 2, 2], "block_ids": [1, 2, 3, 4]},
        {"attempt_id": "b", "performance_by_block": [1, 1, 1, 1], "block_ids": [1, 2, 3, 4]},
    ]
    result = pbo_all_attempts(attempts)
    assert result["status"] == "PROVEN"
    assert result["n_attempts_total"] == result["n_attempts_used"] == 2
    assert result["pbo"] == 0.0
    assert calculer_pbo_toutes_les_tentatives(attempts) == result


def test_pbo_refuse_une_tentative_incomplete_sans_zero_implicit():
    result = pbo_all_attempts([
        {"attempt_id": "ok", "performance_by_block": [1, 1, 1, 1]},
        {"attempt_id": "missing", "performance_by_block": None},
    ])
    assert result["status"] == "UNMEASURABLE"
    assert result["pbo"] is None
    assert result["n_attempts_total"] == 2
    assert result["n_attempts_used"] == 1
    assert result["invalid_attempt_ids"] == ["missing"]


def test_pbo_refuse_les_booleens_comme_performances_numeriques():
    result = pbo_all_attempts([
        {"attempt_id": "boolean", "performance_by_block": [True, 0, 0, 0]},
        {"attempt_id": "numeric", "performance_by_block": [0, 1, 0, 0]},
    ])

    assert result["status"] == "UNMEASURABLE"
    assert result["pbo"] is None
    assert result["invalid_attempt_ids"] == ["boolean"]


def test_dsr_compare_tous_les_essais_et_compte_la_selection():
    attempts = [
        {"attempt_id": "a", "returns": [2, 1, 2, 1]},
        {"attempt_id": "b", "returns": [1, 1, 1, 2]},
        {"attempt_id": "c", "returns": [0, 1, 0, 1]},
    ]
    result = deflated_sharpe_all_attempts(attempts)
    assert result["status"] == "PROVEN"
    assert result["n_trials"] == result["n_attempts_total"] == 3
    assert result["candidate_id"] == "a"
    assert result["dsr"] is not None


def test_dsr_refuse_une_tentative_non_alignee_sans_la_supprimer():
    result = deflated_sharpe_all_attempts([
        {"attempt_id": "a", "returns": [2, 1, 2, 1]},
        {"attempt_id": "b", "returns": [1, 1, 1]},
    ])
    assert result["status"] == "UNMEASURABLE"
    assert result["dsr"] is None
    assert result["n_attempts_total"] == 2
    assert result["n_trials"] == 1


@pytest.mark.parametrize("bad_value", [True, "1", b"1", float("nan"), float("inf"), 10**1_000])
def test_dsr_refuse_les_retours_coercitifs_ou_hors_plage(bad_value):
    result = deflated_sharpe_all_attempts([
        {"attempt_id": "bad", "returns": [bad_value, 1.0, 0.0]},
        {"attempt_id": "reference", "returns": [0.0, 1.0, 0.0]},
    ])
    assert result["status"] == "UNMEASURABLE"
    assert result["dsr"] is None
    assert result["n_attempts_total"] == 2
    assert result["n_trials"] < 2


@pytest.mark.parametrize("values", [[1.0, True], [1.0, "2"], [1.0, float("nan")], [1.0, float("inf")]])
def test_sharpe_depuis_votes_refuse_toute_entree_invalide_sans_filtrage(values):
    assert sharpe_depuis_votes(values) is None


def test_dsr_refuse_un_alignement_partiellement_absent():
    attempts = [
        {"attempt_id": "a", "returns": [2, 1, 2, 1]},
        {
            "attempt_id": "b",
            "returns": [1, 1, 1, 2],
            "observation_ids": ["d1", "d2", "d3", "d4"],
        },
    ]

    for ordered_attempts in (attempts, list(reversed(attempts))):
        result = deflated_sharpe_all_attempts(ordered_attempts)
        assert result["status"] == "UNMEASURABLE"
        assert result["dsr"] is None
        assert result["reason"] == "tentatives_incompletes_ou_non_alignees"
