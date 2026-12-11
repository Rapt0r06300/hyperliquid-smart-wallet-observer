"""Fail-closed probability calibration for explicitly paired observations.

Calibration is only diagnostic; small or mismatched samples never authorize sizing.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Sequence

SEUIL_ECE = 0.1
MIN_PAR_CLASSE = 5


def _validated_pairs(
    probas: Sequence[float] | None,
    resultats: Sequence[int] | None,
    *,
    prediction_ids: Sequence[str] | None,
    resultat_ids: Sequence[str] | None,
    n_bins: int,
    min_par_classe: int,
) -> tuple[list[float], list[int], str | None]:
    if type(n_bins) is not int or n_bins <= 0:
        return [], [], "INVALID_BIN_COUNT"
    if type(min_par_classe) is not int or min_par_classe <= 0:
        return [], [], "INVALID_CLASS_MINIMUM"
    if probas is None or resultats is None:
        return [], [], "MISSING_OBSERVATIONS"
    try:
        raw_probas, raw_resultats = list(probas), list(resultats)
    except TypeError:
        return [], [], "INVALID_OBSERVATIONS"
    if len(raw_probas) != len(raw_resultats):
        return [], [], "PAIR_LENGTH_MISMATCH"
    if prediction_ids is None or resultat_ids is None:
        return [], [], "PAIR_IDENTITIES_MISSING"
    try:
        pred_ids, result_ids = list(prediction_ids), list(resultat_ids)
    except TypeError:
        return [], [], "INVALID_PAIR_IDENTITIES"
    if len(pred_ids) != len(raw_probas) or len(result_ids) != len(raw_resultats):
        return [], [], "PAIR_IDENTITY_LENGTH_MISMATCH"
    if any(not isinstance(value, str) or not value.strip() for value in (*pred_ids, *result_ids)):
        return [], [], "INVALID_PAIR_IDENTITY"
    if pred_ids != result_ids:
        return [], [], "PAIR_IDENTITY_MISMATCH"
    if len(set(pred_ids)) != len(pred_ids):
        return [], [], "DUPLICATE_PAIR_IDENTITY"
    values: list[float] = []
    labels: list[int] = []
    for probability, label in zip(raw_probas, raw_resultats, strict=True):
        if isinstance(probability, bool) or not isinstance(probability, (int, float)):
            return [], [], "INVALID_PROBABILITY"
        probability_float = float(probability)
        if not math.isfinite(probability_float) or not 0.0 <= probability_float <= 1.0:
            return [], [], "INVALID_PROBABILITY"
        if type(label) is not int or label not in (0, 1):
            return [], [], "INVALID_BINARY_LABEL"
        values.append(probability_float)
        labels.append(label)
    if not values:
        return [], [], "NO_OBSERVATIONS"
    coverage = Counter(labels)
    if any(coverage[label] < min_par_classe for label in (0, 1)):
        return values, labels, "INSUFFICIENT_CLASS_COVERAGE"
    return values, labels, None


def _curve(values: list[float], labels: list[int], *, n_bins: int) -> list[tuple[float, float, float, int]]:
    bins: list[list[tuple[float, int]]] = [[] for _ in range(n_bins)]
    for probability, label in zip(values, labels, strict=True):
        index = min(n_bins - 1, int(probability * n_bins))
        bins[index].append((probability, label))
    output = []
    for index, bucket in enumerate(bins):
        if bucket:
            probability_mean = sum(value for value, _ in bucket) / len(bucket)
            observed_rate = sum(label for _, label in bucket) / len(bucket)
            output.append(((index + 0.5) / n_bins, round(probability_mean, 4), round(observed_rate, 4), len(bucket)))
    return output


def calibration_receipt(
    probas: Sequence[float] | None,
    resultats: Sequence[int] | None,
    *,
    prediction_ids: Sequence[str] | None = None,
    resultat_ids: Sequence[str] | None = None,
    n_bins: int = 10,
    min_par_classe: int = MIN_PAR_CLASSE,
) -> dict[str, object]:
    values, labels, reason = _validated_pairs(
        probas, resultats, prediction_ids=prediction_ids, resultat_ids=resultat_ids,
        n_bins=n_bins, min_par_classe=min_par_classe,
    )
    coverage = Counter(labels)
    if reason is not None:
        return {
            "status": "INSUFFICIENT" if reason in {"NO_OBSERVATIONS", "INSUFFICIENT_CLASS_COVERAGE"} else "UNMEASURABLE",
            "reason": reason,
            "sample_count": len(values),
            "class_0_count": coverage[0],
            "class_1_count": coverage[1],
            "minimum_per_class": min_par_classe if type(min_par_classe) is int else None,
            "ece": None,
            "paper_read_only": True,
        }
    curve = _curve(values, labels, n_bins=n_bins)
    ece = sum((count / len(values)) * abs(probability_mean - observed_rate)
              for _, probability_mean, observed_rate, count in curve)
    return {
        "status": "MEASURED",
        "reason": None,
        "sample_count": len(values),
        "class_0_count": coverage[0],
        "class_1_count": coverage[1],
        "minimum_per_class": min_par_classe,
        "ece": round(ece, 6),
        "bins": curve,
        "paper_read_only": True,
    }


def courbe_fiabilite(
    probas: Sequence[float],
    resultats: Sequence[int],
    *,
    prediction_ids: Sequence[str] | None = None,
    resultat_ids: Sequence[str] | None = None,
    n_bins: int = 10,
    min_par_classe: int = MIN_PAR_CLASSE,
) -> list[tuple[float, float, float, int]]:
    receipt = calibration_receipt(
        probas, resultats, prediction_ids=prediction_ids, resultat_ids=resultat_ids,
        n_bins=n_bins, min_par_classe=min_par_classe,
    )
    return receipt.get("bins", []) if receipt["status"] == "MEASURED" else []


def erreur_calibration(
    probas: Sequence[float],
    resultats: Sequence[int],
    *,
    prediction_ids: Sequence[str] | None = None,
    resultat_ids: Sequence[str] | None = None,
    n_bins: int = 10,
    min_par_classe: int = MIN_PAR_CLASSE,
) -> float | None:
    receipt = calibration_receipt(
        probas, resultats, prediction_ids=prediction_ids, resultat_ids=resultat_ids,
        n_bins=n_bins, min_par_classe=min_par_classe,
    )
    value = receipt.get("ece")
    return float(value) if receipt["status"] == "MEASURED" and isinstance(value, (int, float)) else None


def est_calibre(
    probas: Sequence[float],
    resultats: Sequence[int],
    *,
    prediction_ids: Sequence[str] | None = None,
    resultat_ids: Sequence[str] | None = None,
    seuil_ece: float = SEUIL_ECE,
    n_bins: int = 10,
    min_par_classe: int = MIN_PAR_CLASSE,
) -> bool:
    if isinstance(seuil_ece, bool) or not isinstance(seuil_ece, (int, float)):
        return False
    threshold = float(seuil_ece)
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        return False
    ece = erreur_calibration(
        probas, resultats, prediction_ids=prediction_ids, resultat_ids=resultat_ids,
        n_bins=n_bins, min_par_classe=min_par_classe,
    )
    return ece is not None and ece <= threshold


__all__ = [
    "SEUIL_ECE", "MIN_PAR_CLASSE", "calibration_receipt",
    "courbe_fiabilite", "erreur_calibration", "est_calibre",
]
