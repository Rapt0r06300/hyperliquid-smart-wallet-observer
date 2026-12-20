"""[AUD-197/199/200/204] Complements de validation statistique : bootstrap STATIONNAIRE
(Politis-Romano, blocs geometriques), Model Confidence Set (elimination du pire jusqu'a
equivalence), alpha-spending pour l'ARRET OPTIONNEL (anti p-hacking sequentiel), et intervalle
CONFORME split (couverture sans hypothese de loi). Deterministe (seed), stdlib pure, 0 reseau."""
from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from typing import Any


def _validated_alpha(alpha: float) -> float:
    if isinstance(alpha, bool) or not isinstance(alpha, (int, float)):
        raise ValueError("alpha must be finite and in (0, 1)")
    value = float(alpha)
    if not math.isfinite(value) or not 0.0 < value < 1.0:
        raise ValueError("alpha must be finite and in (0, 1)")
    return value


def purge_train_oos_overlap(
    train_rows: Sequence[Mapping[str, Any]],
    oos_rows: Sequence[Mapping[str, Any]],
    *,
    signal_ts_field: str = "signal_ts_ms",
    outcome_ts_field: str = "outcome_ts_ms",
    episode_id_field: str = "episode_id",
    embargo_ms: int = 0,
) -> dict[str, Any]:
    """Audit temporal separation before any TRAIN/OOS statistic is computed.

    Each interval is observed evidence.  Any overlap or embargo collision is
    rejected; rows are never silently dropped to manufacture a clean split.
    """
    if isinstance(embargo_ms, bool) or not isinstance(embargo_ms, int) or embargo_ms < 0:
        return {"status": "UNMEASURABLE", "reason": "invalid_embargo", "paper_read_only": True}

    def _parse(rows: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], str | None]:
        parsed: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows or ():
            if not isinstance(row, Mapping):
                return [], "invalid_row"
            key = str(row.get(episode_id_field) or "").strip()
            start = row.get(signal_ts_field)
            end = row.get(outcome_ts_field)
            if (
                not key or key in seen or isinstance(start, bool) or not isinstance(start, int)
                or isinstance(end, bool) or not isinstance(end, int) or start < 0 or end < start
            ):
                return [], "invalid_interval_or_duplicate"
            seen.add(key)
            parsed.append({"episode_id": key, "start": start, "end": end, "row": dict(row)})
        return parsed, None

    train, train_error = _parse(train_rows)
    oos, oos_error = _parse(oos_rows)
    if train_error or oos_error or not train or not oos:
        return {
            "status": "UNMEASURABLE", "reason": train_error or oos_error or "empty_split",
            "paper_read_only": True, "real_execution": False,
        }
    collisions: list[dict[str, str]] = []
    for left in train:
        for right in oos:
            if left["start"] <= right["end"] + embargo_ms and right["start"] <= left["end"] + embargo_ms:
                collisions.append({"train_episode": left["episode_id"], "oos_episode": right["episode_id"]})
    return {
        "status": "PROVEN" if not collisions else "REJECTED",
        "verdict": "DISJOINT_TEMPORAL_SPLIT" if not collisions else "OVERLAP_REJECTED",
        "reason": None if not collisions else "train_oos_overlap_or_embargo_collision",
        "train_rows": len(train), "oos_rows": len(oos), "collisions": collisions,
        "embargo_ms": embargo_ms, "purge_applied": True,
        "paper_read_only": True, "real_execution": False,
    }


def block_position_bootstrap_receipt(
    rows: Sequence[Mapping[str, Any]],
    *,
    day_field: str = "day_id",
    position_field: str = "position_id",
    value_field: str = "net_pnl_bps",
    n_resamples: int = 1000,
    seed: int = 7,
) -> dict[str, Any]:
    """Bootstrap whole day blocks while retaining within-day position order."""
    if isinstance(n_resamples, bool) or not isinstance(n_resamples, int) or n_resamples < 1:
        return {"status": "UNMEASURABLE", "reason": "invalid_resample_count", "paper_read_only": True}
    grouped: dict[str, list[tuple[str, float]]] = {}
    for row in rows or ():
        if not isinstance(row, Mapping):
            return {"status": "UNMEASURABLE", "reason": "invalid_row", "paper_read_only": True}
        day = str(row.get(day_field) or "").strip()
        position = str(row.get(position_field) or "").strip()
        try:
            value = float(row.get(value_field))
        except (TypeError, ValueError):
            return {"status": "UNMEASURABLE", "reason": "missing_value", "paper_read_only": True}
        if not day or not position or not math.isfinite(value):
            return {"status": "UNMEASURABLE", "reason": "invalid_block_metadata", "paper_read_only": True}
        grouped.setdefault(day, []).append((position, value))
    if len(grouped) < 2:
        return {"status": "MORE_DATA", "reason": "need_at_least_two_day_blocks", "day_blocks": len(grouped), "paper_read_only": True}
    rng = random.Random(seed)
    days = sorted(grouped)
    means: list[float] = []
    for _ in range(n_resamples):
        sampled = [rng.choice(days) for _ in days]
        values = [value for day in sampled for _, value in sorted(grouped[day])]
        means.append(sum(values) / len(values))
    return {
        "status": "PROVEN", "verdict": "DAY_BLOCK_POSITION_BOOTSTRAP",
        "day_blocks": len(days), "observations": sum(len(v) for v in grouped.values()),
        "n_resamples": n_resamples, "seed": seed,
        "mean_of_resample_means": sum(means) / len(means),
        "min_resample_mean": min(means), "max_resample_mean": max(means),
        "paper_read_only": True, "real_execution": False,
    }


def pbo_all_attempts(
    attempts: Sequence[Mapping[str, Any]],
    *,
    max_partitions: int = 2000,
    seed: int = 7,
) -> dict[str, Any]:
    """Calculate CSCV PBO while preserving the exact count of all attempts.

    Every attempt must provide a unique identifier and a complete sequence of
    net performance values under ``performance_by_block`` and matching explicit
    ``block_ids``. Invalid or failed
    attempts remain counted in ``n_attempts_total`` but make PBO unmeasurable;
    they are never silently dropped or replaced with zeros. This is a
    PAPER/read-only analysis of already observed values and cannot promote a
    model.
    """
    rows = list(attempts or [])
    base: dict[str, Any] = {
        "pbo": None,
        "n_attempts_total": len(rows),
        "n_attempts_used": 0,
        "n_blocks": 0,
        "n_partitions": 0,
        "attempt_ids": [],
        "invalid_attempt_ids": [],
        "status": "UNMEASURABLE",
        "verdict": "INSUFFISANT",
        "reason": None,
        "selection_source": "all_attempts",
        "real_execution": False,
    }
    if not rows:
        base["reason"] = "aucune_tentative"
        return base
    try:
        from hl_observer.backtesting.robustesse_selection import pbo_cscv
    except ImportError as exc:  # pragma: no cover - fail closed if wiring is broken
        base["reason"] = f"dependance_pbo_indisponible:{exc}"
        return base

    matrices: list[list[float]] = []
    seen_ids: set[str] = set()
    invalid: list[str] = []
    expected_blocks: int | None = None
    reference_block_ids: tuple[Any, ...] | None = None
    block_ids_present: bool | None = None
    for position, row in enumerate(rows):
        if not isinstance(row, Mapping):
            identifiant = f"<row:{position}>"
            base["attempt_ids"].append(identifiant)
            invalid.append(identifiant)
            continue
        attempt_id = row.get("attempt_id")
        attempt_key = str(attempt_id) if attempt_id is not None else f"<row:{position}>"
        base["attempt_ids"].append(attempt_key)
        values = row.get("performance_by_block")
        valid = True
        if not isinstance(attempt_id, str) or not attempt_id.strip() or attempt_id in seen_ids:
            valid = False
        else:
            seen_ids.add(attempt_id)
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            valid = False
        else:
            try:
                numeric = []
                for value in values:
                    if isinstance(value, (bool, str, bytes)):
                        valid = False
                        break
                    numeric.append(float(value))
            except (TypeError, ValueError, OverflowError):
                valid = False
            else:
                if not valid:
                    pass
                elif not numeric or not all(math.isfinite(value) for value in numeric):
                    valid = False
                elif expected_blocks is None:
                    expected_blocks = len(numeric)
                elif len(numeric) != expected_blocks:
                    valid = False
                if valid:
                    matrices.append(numeric)
        if valid:
            block_ids = row.get("block_ids")
            present = block_ids is not None
            if block_ids_present is None:
                block_ids_present = present
            elif present != block_ids_present:
                valid = False
            if present:
                if isinstance(block_ids, (str, bytes)) or not isinstance(block_ids, Sequence):
                    valid = False
                else:
                    ids = tuple(block_ids)
                    if (len(ids) != len(numeric) or any(type(v) not in (str, int) or v == "" for v in ids)
                            or len(set(ids)) != len(ids)):
                        valid = False
                    elif reference_block_ids is None:
                        reference_block_ids = ids
                    elif ids != reference_block_ids:
                        valid = False
            if not valid:
                matrices.pop()
        if not valid:
            invalid.append(attempt_key)

    base["invalid_attempt_ids"] = invalid
    base["n_attempts_used"] = len(matrices)
    base["n_blocks"] = expected_blocks or 0
    if invalid:
        base["reason"] = "tentatives_incompletes_ou_invalides"
        return base
    if len(matrices) < 2 or (expected_blocks or 0) < 4 or (expected_blocks or 0) % 2:
        base["reason"] = "matrice_insuffisante_pour_cscv"
        return base
    if block_ids_present is not True:
        base["reason"] = "identites_blocs_absentes"
        base["block_alignment_verified"] = False
        return base
    result = pbo_cscv(matrices, max_partitions=max_partitions, graine=seed)
    base.update(
        pbo=result.get("pbo"),
        n_blocks=int(result.get("n_blocs") or 0),
        n_partitions=int(result.get("n_partitions") or 0),
        n_partitions_total=result.get("n_partitions_total"),
        partitions_exhaustives=result.get("partitions_exhaustives"),
        graine=result.get("graine"),
        block_alignment_verified=block_ids_present is True,
        status="PROVEN" if result.get("pbo") is not None else "UNMEASURABLE",
        verdict=result.get("verdict", "INSUFFISANT"),
        reason=None if result.get("pbo") is not None else result.get("verdict"),
    )
    return base


def calculer_pbo_toutes_les_tentatives(
    attempts: Sequence[Mapping[str, Any]],
    *,
    max_partitions: int = 2000,
    seed: int = 7,
) -> dict[str, Any]:
    """French alias for the strict ``pbo_all_attempts`` API."""
    return pbo_all_attempts(attempts, max_partitions=max_partitions, seed=seed)


def stationary_bootstrap(x: Sequence[float], *, p: float = 0.1, n: int = 1000, seed: int = 7) -> list[list[float]]:
    """Bootstrap STATIONNAIRE : blocs de longueur geometrique (moyenne 1/p), depart aleatoire,
    indices circulaires -> conserve la dependance serielle (contrairement au bootstrap IID)."""
    if isinstance(p, bool) or not isinstance(p, (int, float)):
        raise ValueError("p must be finite and in (0, 1]")
    try:
        block_restart_probability = float(p)
    except OverflowError as exc:
        raise ValueError("p must be finite and in (0, 1]") from exc
    if not math.isfinite(block_restart_probability) or not 0.0 < block_restart_probability <= 1.0:
        raise ValueError("p must be finite and in (0, 1]")
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError("n must be a positive integer")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if isinstance(x, (str, bytes)):
        raise ValueError("x must be a finite numeric sequence")
    values: list[float] = []
    try:
        for value in x:
            if isinstance(value, (bool, str, bytes)):
                raise ValueError("x must contain only finite numeric values")
            numeric = float(value)
            if not math.isfinite(numeric):
                raise ValueError("x must contain only finite numeric values")
            values.append(numeric)
    except (TypeError, OverflowError) as exc:
        raise ValueError("x must contain only finite numeric values") from exc
    m = len(values)
    if m == 0:
        return []
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        ech: list = []
        while len(ech) < m:
            i = rng.randrange(m)
            while True:
                ech.append(values[i])
                if len(ech) >= m or rng.random() < block_restart_probability:
                    break
                i = (i + 1) % m
        out.append(ech[:m])
    return out


MIN_EXPECTED_MCS_BLOCKS = 30


def model_confidence_set(
    pertes_par_modele: Mapping[str, Sequence[float]], *, alpha: float = 0.1,
    n_bootstrap: int = 999, p: float = 0.1, seed: int = 7, max_work: int = 50_000_000,
) -> dict:
    """Sequential range MCS with joint stationary bootstrap of aligned losses.

    Based on Hansen, Lunde and Nason (2011). The caller must align observations
    in time and choose a suitable block length (mean length 1/p). Degenerate
    nonzero loss differences cannot be studentized and leave the set unfiltered.
    `meilleur_observe` is descriptive. `meilleur` requires a single survivor
    after comparison and never establishes positive economic performance.
    The minimum expected number of bootstrap blocks is a conservative screening
    rule, not a guarantee of calibration. Stationarity and block length still
    need validation for the series being studied.
    """
    alpha = _validated_alpha(alpha)
    if type(n_bootstrap) is not int or n_bootstrap < 99 or type(seed) is not int:
        raise ValueError("n_bootstrap must be >= 99 and seed must be an integer")
    if type(max_work) is not int or max_work < 1:
        raise ValueError("max_work must be a positive integer")
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 < p <= 1:
        raise ValueError("p must be in (0, 1]")
    if not isinstance(pertes_par_modele, Mapping) or any(
        not isinstance(name, str) or not name for name in pertes_par_modele
    ):
        raise ValueError("model names must be non-empty strings")
    names = sorted(pertes_par_modele)
    base = {"mcs": names, "elimines": [], "meilleur": None, "meilleur_observe": None, "status": "UNMEASURABLE",
            "method": "RANGE_STATIONARY_BOOTSTRAP", "tests": [], "real_execution": False,
            "promotion_eligible": False, "inference_assumptions": "STATIONARITY_AND_BLOCK_LENGTH_REQUIRED"}
    if not names:
        return base
    losses = []
    for name in names:
        values = pertes_par_modele[name]
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            return base
        try:
            if any(isinstance(v, (bool, str, bytes)) for v in values):
                return base
            numeric = [float(v) for v in values]
        except (TypeError, ValueError, OverflowError):
            return base
        if not all(math.isfinite(v) for v in numeric):
            return base
        losses.append(numeric)
    n = len(losses[0])
    if n < 4 or any(len(row) != n for row in losses):
        return base
    # Upper bound for joint resampling and repeated pairwise range tests.
    estimated_work = n_bootstrap * (n * len(names) + len(names) ** 3)
    if estimated_work > max_work:
        return {**base, "reason": "RESOURCE_BUDGET_EXCEEDED", "estimated_work": estimated_work}
    # Scale the entire panel together to avoid overflow without changing t-statistics.
    scale = max(abs(value) for row in losses for value in row) or 1.0
    losses = [[value / scale for value in row] for row in losses]
    means = [math.fsum(row) / n for row in losses]
    base["meilleur_observe"] = names[min(range(len(names)), key=lambda i: means[i])]
    if len(names) == 1:
        return {**base, "reason": "NO_COMPARATOR", "n_observations": n}
    # A short series with long blocks gives too few resampled segments for
    # reliable inference. This is a screening bound, not an independence test.
    expected_blocks = 1 + (n - 1) * p
    base["expected_bootstrap_blocks"] = expected_blocks
    if expected_blocks < MIN_EXPECTED_MCS_BLOCKS:
        return {**base, "reason": "INSUFFICIENT_EXPECTED_BOOTSTRAP_BLOCKS", "n_observations": n}
    rng = random.Random(seed)
    errors = []
    for _ in range(n_bootstrap):
        indices = []
        index = rng.randrange(n)
        for t in range(n):
            if t and rng.random() < p:
                index = rng.randrange(n)
            indices.append(index)
            index = (index + 1) % n
        errors.append([math.fsum(row[t] for t in indices) / n - mean
                       for row, mean in zip(losses, means, strict=True)])
    pairs = {}
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            differences = [a - b for a, b in zip(losses[i], losses[j], strict=True)]
            mean = math.fsum(differences) / n
            if min(differences) == max(differences):
                if mean != 0:
                    return {**base, "reason": "DEGENERATE_NONZERO_LOSS_DIFFERENCE"}
                pairs[i, j] = (0.0, 0.0)
                continue
            boot = [row[i] - row[j] for row in errors]
            center = math.fsum(boot) / n_bootstrap
            se = math.sqrt(math.fsum((v - center) ** 2 for v in boot) / (n_bootstrap - 1))
            if not math.isfinite(se) or se <= 0:
                return {**base, "reason": "UNESTIMABLE_STANDARD_ERROR"}
            pairs[i, j] = (mean, se)
    survivors = list(range(len(names)))
    eliminated = []
    tests = []
    while len(survivors) > 1:
        active = [(i, j, *pairs[i, j]) for i in survivors for j in survivors if i < j]
        scores = {i: 0.0 for i in survivors}
        observed = 0.0
        for i, j, mean, se in active:
            t = mean / se if se else 0.0
            observed = max(observed, abs(t))
            scores[i] = max(scores[i], t)
            scores[j] = max(scores[j], -t)
        exceed = 0
        for error in errors:
            simulated = max((abs(error[i] - error[j]) / se if se else 0.0
                             for i, j, _, se in active), default=0.0)
            exceed += simulated >= observed
        p_value = (1 + exceed) / (n_bootstrap + 1)
        tests.append({"models": [names[i] for i in survivors], "p_value": p_value})
        if p_value >= alpha:
            break
        worst = max(survivors, key=lambda i: scores[i])
        survivors.remove(worst)
        eliminated.append(names[worst])
    return {**base, "mcs": [names[i] for i in survivors], "elimines": eliminated,
            "meilleur": names[survivors[0]] if len(survivors) == 1 else None,
            "status": "COMPUTED", "tests": tests, "n_observations": n,
            "n_bootstrap": n_bootstrap, "restart_probability": p, "seed": seed}


def alpha_spending(n_looks: int, *, alpha: float = 0.05, methode: str = "pocock") -> list[float]:
    """Bornes d'ARRET OPTIONNEL : depense le budget d'erreur alpha sur n_looks regards (la somme
    des seuils vaut alpha) -> empeche 'regarder N fois et s'arreter quand c'est significatif'."""
    if isinstance(n_looks, bool) or not isinstance(n_looks, int) or n_looks < 1:
        raise ValueError("n_looks must be a positive integer")
    alpha = _validated_alpha(alpha)
    if methode in ("bonferroni", "pocock"):
        return [alpha / n_looks] * n_looks
    if methode == "obrien":
        poids = [1.0 / ((k / n_looks) ** 0.5) for k in range(1, n_looks + 1)]
        s = sum(poids)
        return [alpha * w / s for w in poids]
    raise ValueError(f"methode inconnue: {methode}")


def intervalle_conforme(residus_calibration: Sequence[float], *, alpha: float = 0.1) -> dict:
    """Split conformal under exchangeability of calibration and future scores.

    The augmented quantile can be infinite when calibration is too small. Represent
    that case explicitly with None so it cannot be mistaken for a finite bound.
    """
    alpha = _validated_alpha(alpha)
    residual_values: list[float] = []
    try:
        for residual in residus_calibration:
            if isinstance(residual, (bool, str, bytes)):
                raise ValueError("calibration residuals must be finite numeric values")
            value = float(residual)
            if not math.isfinite(value):
                raise ValueError("calibration residuals must be finite numeric values")
            residual_values.append(abs(value))
    except (TypeError, OverflowError) as exc:
        raise ValueError("calibration residuals must be finite numeric values") from exc
    r = sorted(residual_values)
    if not r:
        return {"demi_largeur": None, "couverture_cible": 1 - alpha, "n_calibration": 0,
                "status": "UNBOUNDED_INSUFFICIENT_CALIBRATION"}
    n = len(r)
    k = math.ceil((n + 1) * (1 - alpha))
    if k > n:
        return {"demi_largeur": None, "couverture_cible": 1 - alpha, "n_calibration": n,
                "status": "UNBOUNDED_INSUFFICIENT_CALIBRATION"}
    return {"demi_largeur": r[k - 1], "couverture_cible": 1 - alpha, "n_calibration": n,
            "status": "FINITE_UNDER_EXCHANGEABILITY"}
