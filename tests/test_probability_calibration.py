"""K3 — calibration : un score 70% doit gagner ~70% du temps."""
from __future__ import annotations

import pytest

from hl_observer.modeling.probability_calibration import (
    calibration_receipt,
    erreur_calibration,
    est_calibre,
)


def test_parfaitement_calibre():
    # 100 preds a 0.7 dont 70 gagnent -> bin parfaitement calibre
    probas = [0.7] * 100
    resultats = [1] * 70 + [0] * 30
    ids = [f"episode-{index}" for index in range(100)]
    assert erreur_calibration(probas, resultats, prediction_ids=ids, resultat_ids=ids) == pytest.approx(0.0, abs=1e-6)
    assert est_calibre(probas, resultats, prediction_ids=ids, resultat_ids=ids) is True


def test_mal_calibre():
    # dit 90% mais ne gagne que 40% -> ECE ~0.5
    probas = [0.9] * 100
    resultats = [1] * 40 + [0] * 60
    ids = [f"episode-{index}" for index in range(100)]
    assert erreur_calibration(probas, resultats, prediction_ids=ids, resultat_ids=ids) > 0.1
    assert est_calibre(probas, resultats, prediction_ids=ids, resultat_ids=ids) is False


def test_pas_de_donnees_non_mesurable():
    assert erreur_calibration([], []) is None
    assert est_calibre([], []) is False


def test_longueurs_differentes_et_identites_non_appariees_refusees():
    assert calibration_receipt(
        [0.4, 0.6], [0, 1], prediction_ids=["a", "b"], resultat_ids=["a", "b", "c"]
    )["reason"] == "PAIR_IDENTITY_LENGTH_MISMATCH"
    assert calibration_receipt(
        [0.4, 0.6], [0, 1], prediction_ids=["a", "b"], resultat_ids=["b", "a"]
    )["reason"] == "PAIR_IDENTITY_MISMATCH"
    assert erreur_calibration([0.4, 0.6], [0, 1]) is None


@pytest.mark.parametrize("label", ["0", "1", True, False, 2, -1, None])
def test_label_non_binaire_ou_typage_incorrect_refuse(label):
    receipt = calibration_receipt(
        [0.4, 0.6], [label, 1], prediction_ids=["a", "b"], resultat_ids=["a", "b"],
        min_par_classe=1,
    )
    assert receipt["status"] == "UNMEASURABLE"
    assert receipt["reason"] == "INVALID_BINARY_LABEL"


@pytest.mark.parametrize("probability", [float("nan"), float("inf"), -0.01, 1.01, True])
def test_probabilite_hors_domaine_ou_non_finie_refusee(probability):
    receipt = calibration_receipt(
        [probability, 0.6], [0, 1], prediction_ids=["a", "b"], resultat_ids=["a", "b"],
        min_par_classe=1,
    )
    assert receipt["status"] == "UNMEASURABLE"
    assert receipt["reason"] == "INVALID_PROBABILITY"


def test_echantillon_trop_maigre_dans_une_classe_reste_insufficient():
    probas = [0.7] * 100
    resultats = [1] * 96 + [0] * 4
    ids = [f"episode-{index}" for index in range(100)]
    receipt = calibration_receipt(
        probas, resultats, prediction_ids=ids, resultat_ids=ids
    )
    assert receipt["status"] == "INSUFFICIENT"
    assert receipt["reason"] == "INSUFFICIENT_CLASS_COVERAGE"
    assert erreur_calibration(probas, resultats, prediction_ids=ids, resultat_ids=ids) is None


def test_identite_dupliquee_ne_compte_pas_deux_fois():
    receipt = calibration_receipt(
        [0.4, 0.6], [0, 1], prediction_ids=["same", "same"],
        resultat_ids=["same", "same"], min_par_classe=1,
    )
    assert receipt["status"] == "UNMEASURABLE"
    assert receipt["reason"] == "DUPLICATE_PAIR_IDENTITY"
