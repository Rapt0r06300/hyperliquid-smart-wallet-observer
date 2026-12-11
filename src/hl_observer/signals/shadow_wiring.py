"""V13 — Shadow wiring of dormant quant modules into the live decision path.

The live copy-decision (routes.opportunity_metrics) historically used only the base
realtime score. A treasure of quant modules (whale-fill, vol-regime, multi-TF bias,
opportunity-ranker, streak sizing) was BUILT and TESTED but never reached the hot path.

This module computes their verdicts in **SHADOW**: it returns a flat dict of context-only
fields that the dashboard/ledger can expose. It NEVER changes the real decision by itself
(``context_only=True``); promotion to authoritative is a separate, explicit, env-gated step
(like the V12 gate). Pure / read-only: no order, no fabrication; each module call is guarded
so a single failure degrades gracefully (field = None) and never breaks the engine.
"""

from __future__ import annotations

import math
import numbers

from hl_observer.edge.bias_model import bias_from_closes
from hl_observer.risk.adaptive_sizing import compute_size_pct
from hl_observer.risk.regime_guard import regime_allows_paper
from hl_observer.signals.opportunity_ranker import OpportunityInput, RankerConfig, power_score
from hl_observer.signals.whale_fill_signal import WhaleFillConfig, build_whale_fill_signal


def _finite_proxy(value: object) -> tuple[float | None, str]:
    if value is None:
        return None, "MISSING"
    if isinstance(value, bool):
        return None, "INVALID"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None, "INVALID"
    if not math.isfinite(number):
        return None, "INVALID"
    return abs(number), "VALID"


def _finite_threshold(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _is_finite_numeric(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _assess_vol_regime(
    *,
    adverse_move_bps: object,
    price_deviation_bps: object,
    high_bps: object,
    panic_bps: object,
) -> tuple[str, str, dict[str, str]]:
    adverse, adverse_state = _finite_proxy(adverse_move_bps)
    deviation, deviation_state = _finite_proxy(price_deviation_bps)
    states = {"adverse_move_bps": adverse_state, "price_deviation_bps": deviation_state}
    high = _finite_threshold(high_bps)
    panic = _finite_threshold(panic_bps)
    if high is None or panic is None or high <= 0 or panic <= high:
        return "unknown", "INVALID_CONFIG", states

    valid = [value for value in (adverse, deviation) if value is not None]
    if not valid:
        state = "INVALID" if "INVALID" in states.values() else "UNAVAILABLE"
        return "unknown", state, states

    measurement_state = "COMPLETE" if len(valid) == 2 else "PARTIAL"
    peak = max(valid)  # invalid values were removed before max; result is order invariant.
    if peak >= panic:
        return "panic", measurement_state, states
    if peak >= high:
        return "high", measurement_state, states
    if measurement_state != "COMPLETE":
        return "unknown", measurement_state, states
    if peak <= high / 3.0:
        return "low", measurement_state, states
    return "normal", measurement_state, states


def classify_vol_regime(*, adverse_move_bps: float | None = None, price_deviation_bps: float | None = None,
                        high_bps: float = 30.0, panic_bps: float = 60.0) -> str:
    """Classifie uniquement les seuils établis par des mesures valides.

    Un proxy extrême suffit à signaler HIGH/PANIC. Un proxy unique et calme ne suffit
    pas à affirmer LOW/NORMAL : la fonction retourne alors UNKNOWN.
    """
    regime, _, _ = _assess_vol_regime(
        adverse_move_bps=adverse_move_bps,
        price_deviation_bps=price_deviation_bps,
        high_bps=high_bps,
        panic_bps=panic_bps,
    )
    return regime


def compute_shadow_signals(
    *,
    action_type: str,
    coin: str,
    side: str,
    age_ms: int,
    consensus_wallets: int,
    leader_score: float,
    leader_notional_usdc: float,
    net_edge_bps: float,
    liquidity_score: float,
    directional_bias_bps: float | None = None,
    leader_winrate: float | None = None,
    consecutive_losses: int | None = None,
    consecutive_wins: int | None = None,
    confidence: float = 1.0,
    adverse_move_bps: float | None = None,
    price_deviation_bps: float | None = None,
    closes_fast_tf: list[float] | None = None,
    closes_slow_tf: list[float] | None = None,
) -> dict:
    """Return SHADOW verdicts of the dormant modules. context_only — never decides alone."""
    out: dict = {"shadow_context_only": True, "shadow_changes_decision": False}

    # --- whale-fill freshness signal (Harrier A1) ---
    try:
        wf = build_whale_fill_signal(
            action_type=action_type, coin=coin, side=side,
            leader_notional_usdc=leader_notional_usdc, fill_age_ms=int(age_ms),
            leader_score=leader_score, consensus_wallets=int(consensus_wallets),
            config=WhaleFillConfig(),
        )
        out["shadow_whale_primary"] = None if wf is None else bool(wf.is_primary)
        out["shadow_whale_strength"] = None if wf is None else float(wf.strength)
        out["shadow_whale_reasons"] = "" if wf is None else "|".join(wf.reasons)
    except Exception:
        out["shadow_whale_primary"] = None
        out["shadow_whale_strength"] = None
        out["shadow_whale_reasons"] = ""

    # --- vol regime guard (CloddsBot A2) ---
    try:
        regime, regime_state, regime_measurements = _assess_vol_regime(
            adverse_move_bps=adverse_move_bps,
            price_deviation_bps=price_deviation_bps,
            high_bps=30.0,
            panic_bps=60.0,
        )
        out["shadow_regime"] = regime
        out["shadow_regime_measurement_state"] = regime_state
        out["shadow_regime_measurements"] = regime_measurements
        out["shadow_regime_allows"] = regime != "unknown" and bool(regime_allows_paper(regime))
    except Exception:
        out["shadow_regime"] = "unknown"
        out["shadow_regime_measurement_state"] = "INVALID"
        out["shadow_regime_measurements"] = {"adverse_move_bps": "INVALID", "price_deviation_bps": "INVALID"}
        out["shadow_regime_allows"] = False

    # --- multi-TF directional bias (mlmodelpoly A3 / bias_model) ---
    bias_bps = None
    try:
        if closes_fast_tf and closes_slow_tf:
            br = bias_from_closes(direction_side=side, closes_fast_tf=list(closes_fast_tf),
                                  closes_slow_tf=list(closes_slow_tf))
            bias_bps = float(br.bias_bps)
            out["shadow_bias_bps"] = bias_bps
            out["shadow_bias_aligned"] = bool(br.aligned)
            out["shadow_bias_combined"] = str(br.combined)
        elif directional_bias_bps is not None:
            bias_value = float(directional_bias_bps)
            if not math.isfinite(bias_value):
                raise ValueError("directional bias is not finite")
            bias_bps = bias_value
            out["shadow_bias_bps"] = bias_bps
            out["shadow_bias_aligned"] = None
            out["shadow_bias_combined"] = "EXTERNAL_MEASURED"
        else:
            out["shadow_bias_bps"] = None      # candles unavailable in this scope -> degraded
            out["shadow_bias_aligned"] = None
            out["shadow_bias_combined"] = None
    except Exception:
        out["shadow_bias_bps"] = None
        out["shadow_bias_aligned"] = None
        out["shadow_bias_combined"] = None

    # --- opportunity ranker power score (mlmodelpoly/Harrier) ---
    if bias_bps is None:
        out["shadow_power_score"] = None
        out["shadow_power_score_status"] = "FEATURES_UNAVAILABLE"
    else:
        try:
            ps = power_score(OpportunityInput(
                coin=coin, side=side, net_edge_bps=float(net_edge_bps), signal_age_ms=int(age_ms),
                consensus_wallets=int(consensus_wallets), liquidity_score=float(liquidity_score),
                directional_bias_bps=float(bias_bps), leader_winrate=leader_winrate,
            ), RankerConfig())
            out["shadow_power_score"] = float(ps)          # 0 => failed a hard floor (drop)
            out["shadow_power_score_status"] = "MEASURED"
        except Exception:
            out["shadow_power_score"] = None
            out["shadow_power_score_status"] = "INVALID"

    # --- streak-adaptive sizing (MrFadiAi A3) ---
    if consecutive_losses is None and consecutive_wins is None:
        out["shadow_size_pct"] = None
        out["shadow_size_multiplier"] = None
        out["shadow_size_measurement_state"] = "UNAVAILABLE"
    elif consecutive_losses is None or consecutive_wins is None:
        out["shadow_size_pct"] = None
        out["shadow_size_multiplier"] = None
        out["shadow_size_measurement_state"] = "PARTIAL"
    else:
        try:
            sd = compute_size_pct(
                consecutive_losses=consecutive_losses,
                consecutive_wins=consecutive_wins,
                confidence=confidence,
            )
            out["shadow_size_pct"] = float(sd.size_pct)
            out["shadow_size_multiplier"] = float(sd.multiplier)
            # The caller has supplied values; this function has no provenance or
            # as-of timestamp with which to certify them as pre-decision history.
            out["shadow_size_measurement_state"] = "INPUTS_PRESENT_UNVERIFIED"
        except (TypeError, ValueError, OverflowError):
            out["shadow_size_pct"] = None
            out["shadow_size_multiplier"] = None
            out["shadow_size_measurement_state"] = "INVALID"

    # --- local model P(profit) (V13 #147/#148) — SHADOW, never decides alone ---
    try:
        from hl_observer.ml.features import canonical_features
        from hl_observer.ml.inference import (
            CONFIG_INVALID,
            MODEL_FEATURES_UNAVAILABLE,
            MODEL_INVALID,
            MODEL_UNAVAILABLE,
            model_accepts,
            predict_p_profit,
        )

        model_inputs = {
            "net_edge_bps": net_edge_bps,
            "signal_age_ms": age_ms,
            "consensus_wallets": consensus_wallets,
            "liquidity_score": liquidity_score,
            "bias_bps": bias_bps,
            "whale_strength": out.get("shadow_whale_strength"),
            "leader_score": leader_score,
            "adverse_move_bps": adverse_move_bps,
            "price_deviation_bps": price_deviation_bps,
        }
        missing_features = [name for name, value in model_inputs.items() if value is None]
        invalid_features = [
            name for name, value in model_inputs.items()
            if value is not None and not _is_finite_numeric(value)
        ]
        if missing_features:
            out["shadow_model_p_profit"] = None
            out["shadow_model_accept"] = MODEL_FEATURES_UNAVAILABLE
            out["shadow_model_status"] = MODEL_FEATURES_UNAVAILABLE
            out["shadow_model_missing_features"] = missing_features
        elif invalid_features:
            out["shadow_model_p_profit"] = None
            out["shadow_model_accept"] = MODEL_INVALID
            out["shadow_model_status"] = MODEL_INVALID
            out["shadow_model_invalid_features"] = invalid_features
        else:
            _feats = canonical_features(**{name: float(value) for name, value in model_inputs.items()})
            _p = predict_p_profit(_feats)
            decision = model_accepts(_p)
            if decision == MODEL_INVALID:
                out["shadow_model_p_profit"] = None
                out["shadow_model_accept"] = MODEL_INVALID
                out["shadow_model_status"] = MODEL_INVALID
            elif decision == CONFIG_INVALID:
                out["shadow_model_p_profit"] = None if _p is None else round(_p, 6)
                out["shadow_model_accept"] = CONFIG_INVALID
                out["shadow_model_status"] = CONFIG_INVALID
            elif decision is None:
                out["shadow_model_p_profit"] = None
                out["shadow_model_accept"] = MODEL_UNAVAILABLE
                out["shadow_model_status"] = MODEL_UNAVAILABLE
            else:
                out["shadow_model_p_profit"] = round(_p, 6) if _p is not None else None
                out["shadow_model_accept"] = decision
                out["shadow_model_status"] = "ACCEPT" if decision else "BELOW_THRESHOLD"
    except Exception:
        out["shadow_model_p_profit"] = None
        out["shadow_model_accept"] = "MODEL_INVALID"
        out["shadow_model_status"] = "MODEL_INVALID"

    # --- V26 L1 — vetos funding/tendance d'edge (repo 32) : vue SHADOW read-only ---
    # L'écriture de l'historique d'edge vit dans le scorer (apply_v26_entry_vetos) ;
    # ici on EXPOSE seulement l'état courant. Vide/None = état honnête, jamais fabriqué.
    try:
        from hl_observer.funding.funding_runtime_cache import recent_rates
        from hl_observer.signals.v26_entry_vetos import edge_trend, funding_sanity

        out["shadow_edge_trend"] = edge_trend(coin, side)
        _fs = funding_sanity(recent_rates(coin))
        out["shadow_funding_ok"] = _fs.ok
        out["shadow_funding_code"] = _fs.code
        out["shadow_funding_z"] = _fs.z_score
    except Exception:
        out["shadow_edge_trend"] = None
        out["shadow_funding_ok"] = None
        out["shadow_funding_code"] = None
        out["shadow_funding_z"] = None

    return out


__all__ = ["classify_vol_regime", "compute_shadow_signals"]
