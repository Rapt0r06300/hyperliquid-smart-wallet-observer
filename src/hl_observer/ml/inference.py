"""V13 — Model inference (pure-python, no numpy) + shadow→authoritative gate.

Lazily loads the persisted model (JSON) and scores decision-time features. Default
behaviour is SHADOW: P(profit) is exposed for context, the decision is unchanged.
Authoritative promotion is opt-in and can only TIGHTEN (turn an accept into a reject),
never create a trade — same discipline as the V12 gate. Read-only / paper-only.
"""

from __future__ import annotations

import math
import numbers
import os
from pathlib import Path

from hl_observer.ml.model import LogisticModel

DEFAULT_MODEL_PATH = "runtime/models/trade_model_v13.json"
ACCEPT_MARKER = "EDGE_OK_FOR_LOCAL_SIMULATION"
MODEL_INVALID = "MODEL_INVALID"
CONFIG_INVALID = "CONFIG_INVALID"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
MODEL_FEATURES_UNAVAILABLE = "MODEL_FEATURES_UNAVAILABLE"

_CACHE: dict = {"path": None, "mtime": None, "model": None}


def get_model(path: str | None = None) -> LogisticModel | None:
    """Load + cache the trained model by mtime. Returns None if absent/untrained."""
    p = str(path or os.environ.get("HYPERSMART_V13_MODEL_PATH") or DEFAULT_MODEL_PATH)
    try:
        fp = Path(p)
        if not fp.exists():
            return None
        mtime = fp.stat().st_mtime
        if _CACHE["path"] == p and _CACHE["mtime"] == mtime:
            return _CACHE["model"]
        m = LogisticModel.load(p)
        if m is not None and not m.trained:
            m = None                       # an untrained refusal model never scores live
        _CACHE.update({"path": p, "mtime": mtime, "model": m})
        return m
    except Exception:
        return None


def predict_p_profit(features: dict, *, path: str | None = None) -> float | None:
    """Calibrated P(profit) for these features, or None when no trained model exists."""
    m = get_model(path)
    if m is None:
        return None
    try:
        return float(m.predict_proba_one(features))
    except Exception:
        return None


def model_min_p() -> float | None:
    raw = os.environ.get("HYPERSMART_V13_MODEL_MIN_P", "0.5")
    try:
        threshold = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return threshold if _valid_probability(threshold) else None


def _valid_probability(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        probability = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return probability if math.isfinite(probability) and 0.0 <= probability <= 1.0 else None


def model_accepts(p_profit: float | None, *, min_p: float | None = None) -> bool | None | str:
    """Return a decision, no-model None, or a distinct invalid-input status."""
    if p_profit is None:
        return None
    probability = _valid_probability(p_profit)
    if probability is None:
        return MODEL_INVALID
    threshold = model_min_p() if min_p is None else _valid_probability(min_p)
    if threshold is None:
        return CONFIG_INVALID
    return probability >= threshold


def apply_model_promotion(
    *, score_reason: str, model_accept: bool | None | str, authoritative: bool,
    accept_marker: str = ACCEPT_MARKER,
) -> str:
    """Authoritative = stricter intersection: only turns an ACCEPT into a reject.

    Invalid model/configuration outputs receive distinct rejection reasons. Never turns a
    reject into an accept. Shadow (authoritative=False) is a no-op.
    """
    if authoritative and score_reason == accept_marker:
        if model_accept == MODEL_INVALID:
            return "REJECT_MODEL_INVALID"
        if model_accept == CONFIG_INVALID:
            return "REJECT_MODEL_CONFIG_INVALID"
        if model_accept == MODEL_FEATURES_UNAVAILABLE:
            return "REJECT_MODEL_FEATURES_UNAVAILABLE"
        if model_accept == MODEL_UNAVAILABLE or model_accept is None:
            return "REJECT_MODEL_UNAVAILABLE"
        if model_accept is False:
            return "REJECT_MODEL_LOW_P"
    return score_reason


__all__ = [
    "DEFAULT_MODEL_PATH", "get_model", "predict_p_profit", "model_min_p",
    "model_accepts", "apply_model_promotion", "MODEL_INVALID", "CONFIG_INVALID",
    "MODEL_UNAVAILABLE", "MODEL_FEATURES_UNAVAILABLE",
]
