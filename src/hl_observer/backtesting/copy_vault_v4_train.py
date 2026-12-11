"""Copy-Vault V4 TRAIN-only: continuation causale à notional paper fixe.

La stratégie Copy-Vault historique exige un NAV observable afin de reproduire
un ratio de taille leader. Cette hypothèse distincte ne dépend pas du NAV : elle
attend plusieurs fills LIVE_WS causaux du même métaordre, puis engage le
notional paper fixe déjà défini par le protocole exécutable.

La sélection reste strictement TRAIN-only. Une grille finie et pré-déclarée
contrôle le nombre de fills observés et l'horizon. Les coûts, le prix exécutable
et le placebo inversé passent tous par le replay canonique. Ce module ne lit ni
validation, ni OOS, ni forward et ne peut pas certifier la famille.

PAPER/READ-ONLY. Aucun client d'ordre ou d'exchange n'est importé.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from hl_observer.backtesting.copy_vault_executable import (
    replay_metaorders,
    select_observed_continuations,
    summarize,
    temporal_bounds,
)
from hl_observer.backtesting.copy_vault_protocol import (
    COPY_DELAY_MS,
    HORIZONS_MS,
    MAX_TARGET_LAG_MS,
    NOTIONAL_USD,
    PAPER_EQUITY_USD,
)
from hl_observer.backtesting.train_statistics import (
    exact_net_rank_value,
    profit_factor_above_one,
    select_unambiguous_lcb_candidate,
    stable_hash,
    summarize_realized_drawdown,
    summarize_train_rows,
    top_positive_share_within_limit,
)
from hl_observer.economics.numeric import decimal_value

SCHEMA_VERSION = "hypersmart.copy_vault_v4_train.v1"
MECHANISM = "copy_vault_v4_causal_observed_fill_continuation"
REQUIRED_OBSERVED_FILLS = (2, 3, 4, 5)
MIN_TRAIN_TRADES = 8
MIN_DISTINCT_DAYS = 3
MAX_COIN_TRADE_SHARE = 0.65
MAX_VAULT_TRADE_SHARE = 0.60
MAX_TOP_POSITIVE_SHARE = 0.60
FAMILY_ALPHA = 0.05


def _strict_positive_int(value: object) -> int | None:
    if type(value) is not int or value <= 0:
        return None
    return value


def _share_exceeds(count: int, total: int, threshold: object) -> bool:
    """Compare a count ratio to the decimal policy limit without float rounding."""
    if type(count) is not int or type(total) is not int or count < 0 or total <= 0:
        return True
    exact_threshold = decimal_value(threshold)
    if exact_threshold is None or exact_threshold < 0:
        return True
    numerator, denominator = exact_threshold.as_integer_ratio()
    return count * denominator > total * numerator


def replay_continuation_train(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *,
    required_observed_fills: int,
    horizon_ms: int,
    train_start_ms: int | None,
    train_end_ms: int | None,
    direction_multiplier: int = 1,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Rejoue une variante sur la seule fenêtre TRAIN fournie."""

    valid_required = _strict_positive_int(required_observed_fills)
    valid_horizon = _strict_positive_int(horizon_ms)
    valid_direction = (
        direction_multiplier
        if type(direction_multiplier) is int and direction_multiplier in (-1, 1)
        else None
    )
    valid_start = None if train_start_ms is None else _strict_positive_int(train_start_ms)
    valid_end = None if train_end_ms is None else _strict_positive_int(train_end_ms)
    if (
        valid_required is None
        or valid_horizon is None
        or valid_direction is None
        or (train_start_ms is not None and valid_start is None)
        or (train_end_ms is not None and valid_end is None)
    ):
        return [], {
            "selection": {"INVALID_REPLAY_PARAMETERS": 1},
            "replay": {"metaorders_considered": 0, "completed_positions": 0},
            "train_start_ms": train_start_ms,
            "train_end_ms": train_end_ms,
            "direction_multiplier": None,
        }
    continuations, selection_audit = select_observed_continuations(
        metaorders,
        required_observed_fills=valid_required,
    )
    if (
        valid_start is None
        or valid_end is None
        or valid_end < valid_start
    ):
        return [], {
            "selection": selection_audit,
            "replay": {
                "metaorders_considered": 0,
                "completed_positions": 0,
                "INVALID_OR_MISSING_TRAIN_BOUNDS": len(continuations),
            },
            "train_start_ms": train_start_ms,
            "train_end_ms": train_end_ms,
            "direction_multiplier": valid_direction,
        }
    trades, replay_audit = replay_metaorders(
        continuations,
        books_by_coin,
        horizon_ms=valid_horizon,
        start_ms=valid_start,
        end_ms=valid_end,
        direction_multiplier=valid_direction,
        require_causal_observation=True,
    )
    annotated = [
        {
            **trade,
            "mechanism": MECHANISM,
            "walk_forward_segment": "train",
            "required_observed_fills": valid_required,
            "continuation_horizon_ms": valid_horizon,
            "sizing_policy": "FIXED_PAPER_NOTIONAL_USD",
            "paper_read_only": True,
            "real_execution": False,
        }
        for trade in trades
    ]
    return annotated, {
        "selection": selection_audit,
        "replay": replay_audit,
        "train_start_ms": train_start_ms,
        "train_end_ms": train_end_ms,
        "direction_multiplier": valid_direction,
    }


def assess_train_variant(
    trades: Sequence[Mapping[str, Any]],
    placebo_trades: Sequence[Mapping[str, Any]],
    *,
    trial_count: int,
    max_coin_share: float | None = None,
    max_vault_share: float | None = None,
    max_top_positive_share: float | None = None,
    net_value_key: str = "net_pnl_usd",
) -> dict[str, Any]:
    """Applique les garde-fous économiques et statistiques pré-déclarés.

    #6 — Les limites de concentration sont CHERCHABLES : par défaut (``None``) on
    garde les constantes gelées (comportement v21 strictement identique), mais un
    candidat peut proposer sa propre limite. Le garde reste actif (jamais désactivé) ;
    c'est la rigueur LCB/placebo/multiplicité qui tranche si une stratégie concentrée
    est vraiment meilleure. Permet à l'alpha de niche de concourir sans trou anti-overfit.
    """
    _max_coin = MAX_COIN_TRADE_SHARE if max_coin_share is None else float(max_coin_share)
    _max_vault = MAX_VAULT_TRADE_SHARE if max_vault_share is None else float(max_vault_share)
    _max_top = MAX_TOP_POSITIVE_SHARE if max_top_positive_share is None else float(max_top_positive_share)

    rows = [dict(row) for row in trades]
    placebo_rows = [dict(row) for row in placebo_trades]
    economic = summarize(rows)
    placebo = summarize(placebo_rows)
    statistics = summarize_train_rows(
        rows,
        value_key=net_value_key,
        timestamp_key="entry_ts_ms",
        trial_count=int(trial_count),
        family_alpha=FAMILY_ALPHA,
    )
    execution_statistics = (
        statistics
        if net_value_key == "net_pnl_usd"
        else summarize_train_rows(
            rows,
            value_key="net_pnl_usd",
            timestamp_key="entry_ts_ms",
            trial_count=int(trial_count),
            family_alpha=FAMILY_ALPHA,
        )
    )
    placebo_statistics = (
        None
        if net_value_key == "net_pnl_usd"
        else summarize_train_rows(
            placebo_rows,
            value_key=net_value_key,
            timestamp_key="entry_ts_ms",
            trial_count=int(trial_count),
            family_alpha=FAMILY_ALPHA,
        )
    )
    coin_count = max(
        Counter(str(row.get("coin") or "UNKNOWN") for row in rows).values(),
        default=0,
    )
    vault_count = max(
        Counter(str(row.get("vault") or "UNKNOWN") for row in rows).values(),
        default=0,
    )
    denominator = max(1, len(rows))
    coin_share = coin_count / denominator
    vault_share = vault_count / denominator
    net = decimal_value(statistics.get("net_pnl_usd_exact_decimal"))
    placebo_net = decimal_value(
        placebo_statistics.get("net_pnl_usd_exact_decimal")
        if placebo_statistics is not None
        else placebo.get("net_pnl_usd_exact_decimal")
    )
    total_lcb = decimal_value(statistics.get("total_lcb_usd_exact_decimal"))
    reasons: list[str] = []
    if statistics.get("sample_count") != len(rows):
        reasons.append("SCORING_VALUE_INCOMPLETE")
    if (
        placebo_statistics is not None
        and placebo_statistics.get("sample_count") != len(placebo_rows)
    ):
        reasons.append("PLACEBO_SCORING_VALUE_INCOMPLETE")
    if len(rows) < MIN_TRAIN_TRADES:
        reasons.append("INSUFFICIENT_TRAIN_TRADES")
    if int(statistics.get("distinct_days") or 0) < MIN_DISTINCT_DAYS:
        reasons.append("INSUFFICIENT_DISTINCT_DAYS")
    if net is None or net <= 0:
        reasons.append("TRAIN_NET_NOT_POSITIVE")
    if not profit_factor_above_one(statistics):
        reasons.append("TRAIN_PROFIT_FACTOR_NOT_ABOVE_ONE")
    if (
        statistics.get("lcb_status") != "MEASURED"
        or total_lcb is None
        or total_lcb <= 0
    ):
        reasons.append("MULTIPLICITY_ADJUSTED_LCB_NOT_POSITIVE")
    if not top_positive_share_within_limit(statistics, _max_top):
        reasons.append("TOP_POSITIVE_TRADE_CONCENTRATION_TOO_HIGH")
    if _share_exceeds(coin_count, len(rows), _max_coin):
        reasons.append("COIN_TRADE_CONCENTRATION_TOO_HIGH")
    if _share_exceeds(vault_count, len(rows), _max_vault):
        reasons.append("VAULT_TRADE_CONCENTRATION_TOO_HIGH")
    if placebo_net is None or net is None or net <= placebo_net:
        reasons.append("PLACEBO_NOT_BEATEN")
    if economic.get("LIQUIDATABLE_NET") is not True:
        reasons.append("LIQUIDATABLE_NET_NOT_PROVEN")
    if economic.get("economic_reconciliation_ok") is not True:
        reasons.append("ECONOMIC_RECONCILIATION_FAILED")
    return {
        "eligible": not reasons,
        "reasons": reasons,
        "statistics": statistics,
        "execution_statistics": execution_statistics,
        "economic_summary": economic,
        "realized_drawdown": summarize_realized_drawdown(
            rows,
            value_key="net_pnl_usd",
            settlement_timestamp_key="exit_ts_ms",
            initial_equity_usd=PAPER_EQUITY_USD,
        ),
        "placebo_summary": placebo,
        "placebo_statistics": placebo_statistics,
        "scoring_value_key": net_value_key,
        "largest_coin_trade_share": coin_share,
        "largest_vault_trade_share": vault_share,
    }


def explore_copy_vault_v4_train(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *,
    input_audit: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Explore la famille finie N fills x horizons sans ouvrir les heldouts."""

    ordered = sorted(
        [dict(row) for row in metaorders],
        key=lambda row: (int(row.get("signal_ts_ms") or 0), str(row.get("metaorder_id") or "")),
    )
    grid = [
        (required, int(horizon))
        for required in REQUIRED_OBSERVED_FILLS
        for horizon in HORIZONS_MS
    ]
    trial_count = len(grid)
    variants: list[dict[str, Any]] = []
    continuation_cache: dict[int, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
    for required, horizon in grid:
        if required not in continuation_cache:
            continuation_cache[required] = select_observed_continuations(
                ordered,
                required_observed_fills=required,
            )
        continuations, selection_audit = continuation_cache[required]
        purge_ms = COPY_DELAY_MS + int(horizon) + MAX_TARGET_LAG_MS
        bounds = temporal_bounds(continuations, purge_ms=purge_ms)
        train_start_ms = _strict_positive_int(bounds.get("train_start_ms"))
        train_end_ms = _strict_positive_int(bounds.get("train_end_ms"))
        valid_train_bounds = bool(
            train_start_ms is not None
            and train_end_ms is not None
            and train_end_ms >= train_start_ms
        )
        if valid_train_bounds:
            trades, replay_audit = replay_metaorders(
                continuations,
                books_by_coin,
                horizon_ms=horizon,
                start_ms=train_start_ms,
                end_ms=train_end_ms,
                require_causal_observation=True,
            )
            placebo_trades, placebo_audit = replay_metaorders(
                continuations,
                books_by_coin,
                horizon_ms=horizon,
                start_ms=train_start_ms,
                end_ms=train_end_ms,
                direction_multiplier=-1,
                require_causal_observation=True,
            )
        else:
            replay_audit = {
                "metaorders_considered": 0,
                "completed_positions": 0,
                "INVALID_OR_MISSING_TRAIN_BOUNDS": len(continuations),
            }
            placebo_audit = dict(replay_audit)
            trades = []
            placebo_trades = []
        annotated = [
            {
                **trade,
                "mechanism": MECHANISM,
                "walk_forward_segment": "train",
                "required_observed_fills": required,
                "continuation_horizon_ms": horizon,
                "sizing_policy": "FIXED_PAPER_NOTIONAL_USD",
            }
            for trade in trades
        ]
        assessment = assess_train_variant(
            annotated,
            placebo_trades,
            trial_count=trial_count,
        )
        variants.append(
            {
                "required_observed_fills": required,
                "horizon_ms": horizon,
                "bounds": bounds,
                "selection_audit": selection_audit,
                "replay_audit": replay_audit,
                "placebo_replay_audit": placebo_audit,
                **assessment,
            }
        )

    eligible_rows = [row for row in variants if row["eligible"]]
    selected, selection_resolution = select_unambiguous_lcb_candidate(eligible_rows)
    diagnostic_best = max(
        variants,
        key=lambda row: exact_net_rank_value(row["statistics"] or {}),
        default=None,
    )
    freeze_candidate = (
        {
            "mechanism": MECHANISM,
            "required_observed_fills": selected["required_observed_fills"],
            "horizon_ms": selected["horizon_ms"],
            "copy_delay_ms": COPY_DELAY_MS,
            "notional_usd": NOTIONAL_USD,
            "sizing_policy": "FIXED_PAPER_NOTIONAL_USD",
            "nav_required": False,
            "causal_observation_required": True,
            "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        }
        if selected
        else None
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "mechanism": MECHANISM,
        "status": "TRAIN_ELIGIBLE_TO_FREEZE" if selected else "NO_ROBUST_TRAIN_CANDIDATE",
        "selection_eligible": selected is not None,
        "physical_freeze_allowed": selected is not None,
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        "heldout_evaluated": False,
        "input_metaorders": len(ordered),
        "input_audit": dict(input_audit or {}),
        "fixed_grid": {
            "required_observed_fills": list(REQUIRED_OBSERVED_FILLS),
            "horizons_ms": [int(value) for value in HORIZONS_MS],
            "trial_count": trial_count,
        },
        "cost_contract": {
            "notional_usd": NOTIONAL_USD,
            "sizing_policy": "FIXED_PAPER_NOTIONAL_USD",
            "nav_required": False,
            "executable_bbo_entry_exit": True,
            "canonical_fees_spread_latency_capacity": True,
            "liquidatable_net_required": True,
        },
        "selected": selected,
        "selection_numeric_resolution": selection_resolution,
        "diagnostic_best_train_variant": diagnostic_best,
        "freeze_candidate": freeze_candidate,
        "freeze_candidate_sha256": stable_hash(freeze_candidate) if freeze_candidate else None,
        "variants": variants,
        "paper_read_only": True,
        "real_execution": False,
    }


__all__ = [
    "MECHANISM",
    "SCHEMA_VERSION",
    "assess_train_variant",
    "explore_copy_vault_v4_train",
    "replay_continuation_train",
]
