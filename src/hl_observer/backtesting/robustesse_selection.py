"""ROBUSTESSE DE SÉLECTION — rendre la recherche EXTRÊME sans en faire une machine à faux
gagnants (22/07, demande de Flo « trouve tous les meilleurs calibrages, extrême ET robuste »).

LE PIÈGE QUE CE MODULE FERME
----------------------------
Plus on essaie de configurations, plus la MEILLEURE d'entre elles a de chances d'être un
gagnant CHANCEUX — pas un edge. Une recherche à 1 420 essais qui ne pénalise pas le nombre
d'essais est une **fabrique d'artefacts**. La robustesse doit donc GRANDIR avec l'agressivité
de la recherche. Deux outils, tous deux standards de la littérature quant :

1. **PBO — Probability of Backtest Overfitting** (Bailey & López de Prado, 2014), via CSCV
   (Combinatorially-Symmetric Cross-Validation). On découpe la performance en S blocs
   temporels, on forme toutes les partitions IS/OOS de S/2 blocs, et pour chacune : la config
   la MEILLEURE en IS, à quel rang tombe-t-elle en OOS ? Si elle passe SOUS la médiane OOS,
   c'est une instance de sur-ajustement. **PBO = fraction de partitions sur-ajustées.**
   PBO ≈ 0 → la procédure GÉNÉRALISE ; PBO ≥ 0,5 → elle sur-ajuste, le « meilleur » est du bruit.

2. **Le seuil de bruit du multiple-testing** : avec N essais indépendants d'espérance nulle,
   le meilleur atteint déjà ≈ σ·√(2·ln N) par pur hasard. Un gagnant qui ne dépasse pas cette
   barre n'a rien prouvé — il a juste gagné à la loterie des N tirages.

Ce module ne PROMET aucun edge. Il REFUSE d'en déclarer un qui ne survit pas à ces deux tests.
Pur calcul sur une matrice de performances déjà mesurées : aucune donnée réseau, aucun ordre.
"""
from __future__ import annotations

import itertools
import json
import math
import random
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from numbers import Real
from pathlib import Path
from typing import Any

#: au-dessus, la procédure de sélection sur-ajuste : le « meilleur » ne généralise pas.
PBO_SEUIL = 0.5
#: plafond de partitions IS/OOS évaluées (C(S,S/2) explose ; on échantillonne, graine fixe).
MAX_PARTITIONS = 2000
HARD_PLACEBO_DIMENSIONS = (
    "RANDOM_WALLET",
    "RANDOM_TIME",
    "RANDOM_DIRECTION",
    "COIN_MATCHED",
    "SAME_COSTS",
    "SAME_L2",
    "SAME_LATENCY",
)


def _finite_real(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, TypeError, ValueError):
        return False


@dataclass(frozen=True, slots=True)
class TrialRecord:
    trial_id: str
    hypothesis_id: str
    parameters_hash: str
    horizon: str
    coin: str
    regime: str
    state: str
    sharpe: float | None = None
    renamed_from: str | None = None
    recorded_at_ms: int = 0

    def normalized(self) -> TrialRecord:
        return TrialRecord(
            trial_id=str(self.trial_id),
            hypothesis_id=str(self.hypothesis_id),
            parameters_hash=str(self.parameters_hash),
            horizon=str(self.horizon),
            coin=str(self.coin),
            regime=str(self.regime),
            state=str(self.state).upper(),
            sharpe=None if self.sharpe is None else float(self.sharpe),
            renamed_from=None if self.renamed_from is None else str(self.renamed_from),
            recorded_at_ms=int(self.recorded_at_ms or time.time() * 1000),
        )


class GlobalTrialRegistry:
    """Append-only registry: renamed and killed trials still count as attempts."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = None if path is None else Path(path)
        self._records: list[TrialRecord] = []

    def append(self, record: TrialRecord) -> TrialRecord:
        normalized = record.normalized()
        if any(existing.trial_id == normalized.trial_id for existing in self._records):
            raise ValueError(f"duplicate trial_id: {normalized.trial_id}")
        self._records.append(normalized)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(asdict(normalized), sort_keys=True) + "\n")
        return normalized

    @property
    def n_trials(self) -> int:
        return len(self._records)

    @property
    def trial_sharpes(self) -> tuple[float, ...]:
        return tuple(record.sharpe for record in self._records if record.sharpe is not None)

    def hypothesis_attempts(self, hypothesis_id: str) -> int:
        return sum(record.hypothesis_id == hypothesis_id for record in self._records)


def _matrice_propre(matrice: Sequence[Sequence[float]]) -> tuple[list[list[float]], int]:
    """Valide strictement la matrice [config][bloc], sans supprimer ni tronquer d'observations."""
    if isinstance(matrice, (str, bytes)) or matrice is None:
        return [], 0
    try:
        rows = list(matrice)
    except TypeError:
        return [], 0
    lignes: list[list[float]] = []
    for row in rows:
        if isinstance(row, (str, bytes)):
            return [], 0
        try:
            vals = []
            for value in row:
                if isinstance(value, (bool, str, bytes)):
                    return [], 0
                vals.append(float(value))
        except (TypeError, ValueError, OverflowError):
            return [], 0
        if not vals or not all(math.isfinite(value) for value in vals):
            return [], 0
        lignes.append(vals)
    if len(lignes) < 2:
        return [], 0
    longueurs = {len(row) for row in lignes}
    if len(longueurs) != 1:
        return [], 0
    s = next(iter(longueurs))
    if s < 4 or s % 2:
        return [], s
    return lignes, s


def _partition_par_rang(n: int, k: int, rang: int) -> tuple[int, ...]:
    """Retrouve une combinaison dans l'ordre lexicographique sans les matérialiser."""
    resultat = []
    debut = 0
    while k:
        for valeur in range(debut, n - k + 1):
            taille = math.comb(n - valeur - 1, k - 1)
            if rang < taille:
                resultat.append(valeur)
                debut = valeur + 1
                k -= 1
                break
            rang -= taille
        else:
            raise ValueError("rang de partition hors limites")
    return tuple(resultat)


def _partitions_cscv(n: int, limite: int, graine: int) -> list[tuple[int, ...]]:
    """Borne la mémoire avant l'échantillonnage, même pour un nombre énorme de combinaisons."""
    k = n // 2
    total = math.comb(n, k)
    if total <= limite:
        return list(itertools.combinations(range(n), k))
    rng = random.Random(graine)
    if total <= sys.maxsize:
        # Même tirage et même ordre que sample(list(combinations(...)), limite).
        rangs = rng.sample(range(total), limite)
    else:
        # Algorithme de Floyd, uniforme sans remise, y compris au-delà de sys.maxsize.
        choisis: set[int] = set()
        rangs = []
        for borne in range(total - limite, total):
            rang = rng.randrange(borne + 1)
            if rang in choisis:
                rang = borne
            choisis.add(rang)
            rangs.append(rang)
    return [_partition_par_rang(n, k, rang) for rang in rangs]


def pbo_cscv(matrice: Sequence[Sequence[float]], *, max_partitions: int = MAX_PARTITIONS,
             graine: int = 7) -> dict[str, Any]:
    """PBO par CSCV sur une matrice [config][bloc] de performance (plus haut = mieux).

    Rend {pbo, n_configs, n_blocs, n_partitions, lambda_median, verdict}. `pbo=None` si la
    matrice est incomplète, invalide ou trop maigre (< 2 configs ou < 4 blocs pairs) —
    INSUFFISANT, jamais un faux 0 issu d'un sous-ensemble ou d'une troncature.
    """
    if type(max_partitions) is not int or max_partitions < 1:
        return {
            "pbo": None,
            "n_configs": 0,
            "n_blocs": 0,
            "n_partitions": 0,
            "verdict": "INSUFFISANT_PARAMETRE_PARTITIONS",
            "real_execution": False,
        }
    if type(graine) is not int or graine < 0:
        return {
            "pbo": None,
            "n_configs": 0,
            "n_blocs": 0,
            "n_partitions": 0,
            "verdict": "INSUFFISANT_GRAINE_INVALIDE",
            "real_execution": False,
        }
    M, S = _matrice_propre(matrice)
    if not M:
        return {"pbo": None, "n_configs": len(matrice or []), "n_blocs": S,
                "verdict": "INSUFFISANT (< 2 configs ou < 4 blocs pairs)", "real_execution": False}
    N = len(M)
    if len({tuple(row) for row in M}) < 2:
        return {
            "pbo": None,
            "n_configs": N,
            "n_blocs": S,
            "n_partitions": 0,
            "verdict": "INSUFFISANT_CONFIGURATIONS_IDENTIQUES",
            "real_execution": False,
        }
    blocs = list(range(S))
    partitions = _partitions_cscv(S, max_partitions, graine)
    n_surajuste = 0
    lambdas: list[float] = []
    for IS in partitions:
        ens_is = set(IS)
        OOS = [b for b in blocs if b not in ens_is]
        perf_is = [sum(M[i][b] for b in IS) for i in range(N)]
        perf_oos = [sum(M[i][b] for b in OOS) for i in range(N)]
        best_is = max(perf_is)
        winners = [index for index, value in enumerate(perf_is) if value == best_is]
        # Conservative tie handling: retain the worst OOS member of the IS tie.
        n_star = min(winners, key=lambda index: perf_oos[index])
        val = perf_oos[n_star]
        lower = sum(1 for value in perf_oos if value < val)
        equal = sum(1 for value in perf_oos if value == val)
        rang = lower + (equal + 1.0) / 2.0
        omega = min(max(rang / (N + 1), 1e-6), 1 - 1e-6)          # rang relatif dans (0,1)
        lam = math.log(omega / (1 - omega))                       # logit : <0 => sous la médiane OOS
        lambdas.append(lam)
        if lam < 0:
            n_surajuste += 1
    pbo = n_surajuste / len(partitions)
    total_partitions = math.comb(S, S // 2)
    return {"pbo": round(pbo, 4), "n_configs": N, "n_blocs": S, "n_partitions": len(partitions),
            "n_partitions_total": total_partitions, "partitions_exhaustives": len(partitions) == total_partitions,
            "graine": graine,
            "lambda_median": round(statistics.median(lambdas), 4),
            "verdict": "SUR_AJUSTE" if pbo >= PBO_SEUIL else "ROBUSTE", "real_execution": False}


def seuil_bruit_multiple_testing(n_essais: int, sigma: float) -> float:
    """La performance qu'atteint DÉJÀ le meilleur de `n_essais` tirages d'espérance nulle, par
    pur hasard : σ·√(2·ln N). Un gagnant qui ne la dépasse pas n'a rien prouvé."""
    if type(n_essais) is not int or n_essais < 1:
        raise ValueError("n_essais must be an exact positive integer")
    if not _finite_real(sigma) or float(sigma) < 0.0:
        raise ValueError("sigma must be finite and non-negative")
    n = max(n_essais, 2)
    threshold = float(sigma) * math.sqrt(2.0 * math.log(n))
    if not math.isfinite(threshold):
        raise ValueError("multiple-testing threshold is not finite")
    return threshold


def verdict_robustesse(matrice: Sequence[Sequence[float]], n_essais: int, *,
                       net_gagnant: float | None = None, sigma_null: float | None = None,
                       max_partitions: int = MAX_PARTITIONS) -> dict[str, Any]:
    """Le verdict combiné : ROBUSTE seulement si (PBO <= 0,5) ET (le gagnant bat le seuil de
    bruit du multiple-testing, quand on peut le calculer). DENY-BY-DEFAULT : un PBO incalculable
    n'est jamais 'robuste'."""
    if type(n_essais) is not int or n_essais < 1:
        return {
            "pbo": None,
            "n_configs": 0,
            "n_blocs": 0,
            "n_partitions": 0,
            "n_essais": None,
            "robuste": False,
            "verdict": "INSUFFISANT_NOMBRE_ESSAIS",
            "seuil_bruit": None,
            "bat_le_bruit": False,
            "real_execution": False,
        }
    res = pbo_cscv(matrice, max_partitions=max_partitions)
    res["n_essais"] = int(n_essais or 0)
    robuste = (res.get("pbo") is not None) and (res["pbo"] < PBO_SEUIL)
    if net_gagnant is not None or sigma_null is not None:
        if net_gagnant is None or sigma_null is None:
            res["seuil_bruit"] = None
            res["bat_le_bruit"] = False
            robuste = False
        elif (
            not _finite_real(net_gagnant)
            or not _finite_real(sigma_null)
        ):
            res["seuil_bruit"] = None
            res["bat_le_bruit"] = False
            robuste = False
            res["verdict"] = "INSUFFISANT_PARAMETRE_SEUIL"
        else:
            try:
                seuil = seuil_bruit_multiple_testing(n_essais, sigma_null)
            except (TypeError, ValueError, OverflowError):
                res["seuil_bruit"] = None
                res["bat_le_bruit"] = False
                robuste = False
                res["verdict"] = "INSUFFISANT_PARAMETRE_SEUIL"
            else:
                res["seuil_bruit"] = round(seuil, 6)
                res["bat_le_bruit"] = bool(float(net_gagnant) > seuil)
                robuste = robuste and res["bat_le_bruit"]
    res["robuste"] = bool(robuste)
    if res.get("pbo") is None:
        res["verdict"] = "INSUFFISANT"
    elif not robuste and res.get("verdict") == "ROBUSTE":
        res["verdict"] = "SUR_AJUSTE"          # le PBO passe mais le bruit non -> pas robuste
    return res


__all__ = [
    "PBO_SEUIL",
    "MAX_PARTITIONS",
    "HARD_PLACEBO_DIMENSIONS",
    "TrialRecord",
    "GlobalTrialRegistry",
    "pbo_cscv",
    "seuil_bruit_multiple_testing",
    "verdict_robustesse",
]
