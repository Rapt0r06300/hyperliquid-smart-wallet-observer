"""Frozen Copy-Vault V21 validation/OOS/forward evaluator.

The policy is immutable after the physical freeze.  This module never tunes on
held-out rows and never exposes a real execution surface.  Validation is opened
first; OOS is opened only if validation passes; physical forward is opened only
if OOS passes.  All fills remain PAPER/READ-ONLY and use recorded causal L2.
"""
from __future__ import annotations

import bisect
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from hl_observer.backtesting import copy_vault_executable as cv
from hl_observer.backtesting import copy_vault_funding_realise as _FUNDING_REEL
from hl_observer.backtesting.copy_vault_book_index import (
    index_des_carnets,
)
from hl_observer.backtesting.copy_vault_book_index import (
    liste_des_carnets as liste_des_carnets,
)
from hl_observer.backtesting.copy_vault_execution_math import (
    _book_side,
    _walk_base_quantity,
)
from hl_observer.backtesting.copy_vault_protocol import (
    COPY_DELAY_MS,  # noqa: F401 -- re-exported for the freeze verifier's lazy import
    MAX_REFERENCE_LAG_MS,  # noqa: F401 -- re-exported for the freeze verifier's lazy import
    MAX_TARGET_LAG_MS,  # noqa: F401 -- re-exported for the freeze verifier's lazy import
    PAPER_EQUITY_USD,
)
from hl_observer.backtesting.copy_vault_protocol import (
    MAX_GROSS_EXPOSURE_USD as MAX_GROSS_EXPOSURE_USD,
)
from hl_observer.backtesting.copy_vault_protocol import (
    PAPER_LEVERAGE as PAPER_LEVERAGE,
)
from hl_observer.backtesting.copy_vault_v4_train import (
    assess_train_variant as assess_train_variant,
)
from hl_observer.backtesting.train_statistics import (
    UTC_DAY_MS as UTC_DAY_MS,
)
from hl_observer.backtesting.train_statistics import (
    summarize_complete_utc_days as summarize_complete_utc_days,
)
from hl_observer.config.frais_venues import frais_taker_bps
from hl_observer.economics.numeric import decimal_sum, decimal_value, float_not_above
from hl_observer.funding.funding_times import next_funding_time_ms
from hl_observer.normalization.l2_book import (
    normalize_l2_levels,
    validate_l2_book_sides,
)
from hl_observer.simulation.economic_freeze_registry import parameter_hash

SCHEMA_VERSION = "hypersmart.copy_vault_v21_frozen_evaluation.v5"
PROTOCOL = "copy_v21_entry_capacity_daily_lock_v1"
REFERENCE_DAILY_OBJECTIVE_USD = 5.0
# Legacy frozen fields remain hash-verifiable; this protocol sentinel tells the
# replay to disable the retired ceiling rather than merely raise its threshold.
NO_PROFIT_CEILING_USD = 1_000_000.0
FROZEN_COPY_DELAY_MS = 60_000
FROZEN_MAX_REFERENCE_LAG_MS = 30_000
FROZEN_MAX_TARGET_LAG_MS = 30_000
CAPACITY_SCENARIOS_USD = (10.0, 50.0, 100.0, 200.0, 400.0, 1_000.0, 2_000.0, 5_000.0, 10_000.0)
REQUIRED_FUNDING_SEGMENTS = ("validation", "oos", "forward")


def _strict_positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _first_action(metaorder: Mapping[str, Any]) -> str:
    members = list(metaorder.get("member_events") or ())
    if members and isinstance(members[0], Mapping):
        return str(members[0].get("action") or "").strip().upper()
    return str(metaorder.get("action") or "").strip().upper()


def _first_fill_notional_usd(metaorder: Mapping[str, Any]) -> float | None:
    members = list(metaorder.get("member_events") or ())
    if not members or not isinstance(members[0], Mapping):
        return None
    if isinstance(members[0].get("taille_usd"), bool):
        return None
    try:
        value = float(members[0]["taille_usd"])
    except (TypeError, ValueError, OverflowError):
        return None
    except KeyError:
        return None
    return value if math.isfinite(value) and value > 0.0 else None


def _reference_depth_features(
    metaorder: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    max_reference_lag_ms: int = FROZEN_MAX_REFERENCE_LAG_MS,
) -> tuple[float, float] | None:
    if not rows:
        return None
    timestamps = index_des_carnets(rows).horodatages_de_reference()   # entiers > 0 et triés, sinon None
    signal_ms = _strict_positive_int(metaorder.get("signal_ts_ms"))
    if timestamps is None or signal_ms is None:
        return None
    index = bisect.bisect_right(timestamps, signal_ms) - 1
    # #5 — fenêtre causale (lag L2) cherchable. Reste STRICTEMENT causale (dernier
    # snapshot <= signal) ; un lag plus grand admet un carnet de référence plus ancien
    # quand le L2 frais manque, au lieu de jeter le fill. Défaut = constante gelée.
    if index < 0 or signal_ms - timestamps[index] > int(max_reference_lag_ms):
        return None
    row = rows[index]
    if row.get("causal_observation") is not True:
        return None
    bids = normalize_l2_levels(row.get("bids5"), side="bid")
    asks = normalize_l2_levels(row.get("asks5"), side="ask")
    if bids is None or asks is None:
        return None
    if ("bid" in row) != ("ask" in row):
        return None
    if "bid" in row and validate_l2_book_sides(
        row.get("bids5"), row.get("asks5"), bid=row.get("bid"), ask=row.get("ask")
    )[1] is not None:
        return None
    bid_usd = sum(price * quantity for price, quantity in bids)
    ask_usd = sum(price * quantity for price, quantity in asks)
    total = bid_usd + ask_usd
    direction = metaorder.get("direction")
    two_sided_capacity = min(bid_usd, ask_usd)
    if (
        total <= 0.0
        or two_sided_capacity <= 0.0
        or isinstance(direction, bool)
        or direction not in (-1, 1)
    ):
        return None
    return direction * (bid_usd - ask_usd) / total, two_sided_capacity


def _executable_net_bps(
    trade: Mapping[str, Any],
    book: Mapping[str, Any],
) -> float | None:
    direction = int(trade["direction"])
    top = float(book["bid"] if direction > 0 else book["ask"])
    levels = _book_side(
        book,
        "bids5" if direction > 0 else "asks5",
        expected_best=top,
        descending=direction > 0,
    )
    if levels is None:
        return None
    exit_price = _walk_base_quantity(levels, float(trade["quantity"]))
    if exit_price is None:
        return None
    quantity = float(trade["quantity"])
    entry_price = float(trade["entry_price"])
    fee_bps = frais_taker_bps("HYPERLIQUID")
    fees = (
        abs(quantity * entry_price) + abs(quantity * exit_price)
    ) * fee_bps / 10_000.0
    net = quantity * direction * (exit_price - entry_price) - fees
    notional = float(trade["notional_usd"])
    return net / notional * 10_000.0 if notional > 0.0 else None


def _apply_risk_exit(
    trade: Mapping[str, Any],
    metaorder: Mapping[str, Any],
    books: list[dict[str, Any]],
    *,
    stop_loss_bps: float,
    take_profit_bps: float,
    horizon_ms: int,
    copy_delay_ms: int = FROZEN_COPY_DELAY_MS,
    book_timestamps: list[int] | None = None,
    max_reference_lag_ms: int = FROZEN_MAX_REFERENCE_LAG_MS,
) -> tuple[dict[str, Any], str]:
    entry_ms = int(trade["entry_ts_ms"])
    fallback_exit_ms = int(trade["exit_ts_ms"])
    # Les horodatages du carnet ne dépendent que de ``books`` (invariants entre les
    # 2 appels actual/placebo et entre metaorders d'un même coin). On réutilise la
    # liste pré-calculée si elle correspond (même longueur) -> valeurs/ordre et donc
    # indices bisect strictement identiques ; sinon on reconstruit (fallback sûr).
    if book_timestamps is not None and len(book_timestamps) == len(books):
        timestamps = book_timestamps
    else:
        timestamps = [int(row["ts_ms"]) for row in books]
    start = bisect.bisect_right(timestamps, entry_ms)
    end = bisect.bisect_right(timestamps, fallback_exit_ms)
    trigger: str | None = None
    trigger_ts_ms: int | None = None
    trigger_count = 0
    attempts: list[dict[str, Any]] = []
    for book in books[start:end]:
        net_bps = _executable_net_bps(trade, book)
        if trigger is None:
            if net_bps is None:
                continue
            if net_bps <= -abs(stop_loss_bps):
                trigger = "EXECUTABLE_NET_STOP"
            elif net_bps >= abs(take_profit_bps):
                trigger = "EXECUTABLE_NET_TAKE_PROFIT"
            else:
                continue
            trigger_ts_ms = int(book["ts_ms"])
            trigger_count += 1
        elif trigger == "EXECUTABLE_NET_TAKE_PROFIT":
            # A refused take-profit is a resting target: retry only while the
            # observed executable net still meets it. A stop, once triggered,
            # remains pending and is retried at every later observed book.
            if net_bps is None or net_bps < abs(take_profit_bps):
                trigger = None
                trigger_ts_ms = None
                continue

        dynamic_horizon = int(book["ts_ms"]) - entry_ms
        adjusted, reason = cv.execute_metaorder(
            metaorder,
            books,
            horizon_ms=dynamic_horizon,
            direction_multiplier=(
                1 if int(trade["direction"]) == int(metaorder["direction"]) else -1
            ),
            copy_delay_ms=copy_delay_ms,
            max_reference_lag_ms=int(max_reference_lag_ms),
            max_target_lag_ms=FROZEN_MAX_TARGET_LAG_MS,
            notional_usd=float(trade["notional_usd"]),
            require_causal_books=True,
        )
        attempt = {
            "trigger": trigger,
            "trigger_ts_ms": trigger_ts_ms,
            "attempt_ts_ms": int(book["ts_ms"]),
            "reason": str(reason),
        }
        attempts.append(attempt)
        if adjusted is not None:
            return {
                **adjusted,
                "risk_exit_policy": "FIRST_EXECUTABLE_NET_STOP_OR_TAKE_PROFIT",
                "risk_stop_loss_bps": float(stop_loss_bps),
                "risk_take_profit_bps": float(take_profit_bps),
                "risk_exit_trigger": str(trigger),
                "risk_exit_attempts": attempts,
                "risk_exit_retry_count": len(attempts) - 1,
                "risk_exit_trigger_count": trigger_count,
            }, str(trigger)

    if not attempts:
        return {
            **dict(trade),
            "risk_exit_policy": "FIRST_EXECUTABLE_NET_STOP_OR_TAKE_PROFIT",
            "risk_stop_loss_bps": float(stop_loss_bps),
            "risk_take_profit_bps": float(take_profit_bps),
            "risk_exit_trigger": "LIFECYCLE_FALLBACK",
        }, "LIFECYCLE_FALLBACK"
    return {
        **dict(trade),
        "risk_exit_policy": "FIRST_EXECUTABLE_NET_STOP_OR_TAKE_PROFIT",
        "risk_stop_loss_bps": float(stop_loss_bps),
        "risk_take_profit_bps": float(take_profit_bps),
        "risk_exit_trigger": "RECONSTRUCTION_REFUSED_FALLBACK",
        "risk_exit_reconstruction_reason": attempts[-1]["reason"],
        "risk_exit_attempts": attempts,
        "risk_exit_retry_count": len(attempts) - 1,
        "risk_exit_trigger_count": trigger_count,
        "risk_exit_pending_at_fallback": trigger == "EXECUTABLE_NET_STOP",
    }, "RECONSTRUCTION_REFUSED_FALLBACK"


def _mean_daily(statistics: Mapping[str, Any]) -> float | None:
    values = [float(value) for value in (statistics.get("daily_net_pnl_usd") or ())]
    return sum(values) / len(values) if values else None


def _reference_objective_status(*segments: Mapping[str, Any]) -> str:
    if any(
        not isinstance(segment.get("funding_receipt"), Mapping)
        or segment["funding_receipt"].get("status")
        not in {"MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "MEASURED"}
        for segment in segments
    ):
        return "UNMEASURABLE"
    daily_means: list[Decimal] = []
    for segment in segments:
        calendar_stats = segment.get("calendar_day_statistics")
        if (
            not isinstance(calendar_stats, Mapping)
            or calendar_stats.get("status") != "MEASURABLE"
        ):
            return "UNMEASURABLE"
        exact_mean = decimal_value(
            calendar_stats.get("calendar_day_mean_net_pnl_usd_exact_decimal")
        )
        if exact_mean is None:
            return "UNMEASURABLE"
        daily_means.append(exact_mean)
    if not daily_means:
        return "UNMEASURABLE"
    return (
        "ATTEINT"
        if all(
            value >= Decimal(str(REFERENCE_DAILY_OBJECTIVE_USD))
            for value in daily_means
        )
        else "NON_ATTEINT"
    )


def _funding_receipt(
    trades: Sequence[Mapping[str, Any]],
    taux_funding_par_coin: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """
Build a funding receipt, distinguishing exact zero from estimate-only crossings.

With no crossed settlement, the verified hourly schedule can prove zero carry. With crossed settlements, observed rates multiplied by entry notional are only a proxy because the settlement-time position quantity and oracle price are not joined. Those receipts are ESTIMATED for diagnostics and cannot satisfy an economic proof; incomplete coverage remains UNMEASURABLE.
    """

    trade_count = len(trades)
    franchissements = 0
    bornes_ambigues: list[dict[str, int | bool]] = []
    for index, trade in enumerate(trades):
        if not isinstance(trade, Mapping):
            return {
                "status": "UNMEASURABLE",
                "carry_pnl_usd": None,
                "trade_count": trade_count,
                "settlement_crossing_count": None,
                "settlement_interval_hours": 1,
                "reason": "FUNDING_TRADE_TIMESTAMPS_UNMEASURABLE",
                "trade_index": index,
            }
        entry_raw = trade.get("entry_ts_ms")
        exit_raw = trade.get("exit_ts_ms")
        if (
            isinstance(entry_raw, bool)
            or not isinstance(entry_raw, int)
            or isinstance(exit_raw, bool)
            or not isinstance(exit_raw, int)
            or entry_raw < 0
            or exit_raw <= entry_raw
        ):
            return {
                "status": "UNMEASURABLE",
                "carry_pnl_usd": None,
                "trade_count": trade_count,
                "settlement_crossing_count": None,
                "settlement_interval_hours": 1,
                "reason": "FUNDING_TRADE_TIMESTAMPS_UNMEASURABLE",
                "trade_index": index,
            }
        # Subtract one millisecond so an entry exactly at settlement remains
        # ambiguous and is counted as crossing the boundary.
        try:
            first_possible_funding_ms = next_funding_time_ms(
                entry_raw - 1,
                interval_hours=1,
            )
            last_possible_funding_ms = next_funding_time_ms(
                exit_raw - 1,
                interval_hours=1,
            )
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            return {
                "status": "UNMEASURABLE",
                "carry_pnl_usd": None,
                "trade_count": trade_count,
                "settlement_crossing_count": None,
                "settlement_interval_hours": 1,
                "reason": "FUNDING_SETTLEMENT_RULE_UNMEASURABLE",
                "rule_error_type": type(exc).__name__,
                "trade_index": index,
            }
        if (
            isinstance(first_possible_funding_ms, bool)
            or not isinstance(first_possible_funding_ms, int)
            or first_possible_funding_ms <= entry_raw - 1
        ):
            return {
                "status": "UNMEASURABLE",
                "carry_pnl_usd": None,
                "trade_count": trade_count,
                "settlement_crossing_count": None,
                "settlement_interval_hours": 1,
                "reason": "FUNDING_SETTLEMENT_RULE_UNMEASURABLE",
                "trade_index": index,
            }
        entree_ambigue = first_possible_funding_ms == entry_raw
        sortie_ambigue = last_possible_funding_ms == exit_raw
        if entree_ambigue or sortie_ambigue:
            bornes_ambigues.append({
                "trade_index": index,
                "entry_boundary": entree_ambigue,
                "exit_boundary": sortie_ambigue,
            })
        if first_possible_funding_ms <= exit_raw:
            settlement_ms = first_possible_funding_ms
            while settlement_ms <= exit_raw:
                franchissements += 1
                settlement_ms += 3_600_000
    if bornes_ambigues:
        return {
            "status": "UNMEASURABLE",
            "carry_pnl_usd": None,
            "trade_count": trade_count,
            "settlement_crossing_count": franchissements,
            "settlement_interval_hours": 1,
            "reason": "FUNDING_BOUNDARY_UNPRICED",
            "ambiguous_boundary_trade_count": len(bornes_ambigues),
            "ambiguous_boundary_trades": bornes_ambigues,
        }
    if franchissements and taux_funding_par_coin is None:
        # No rate/oracle input means the settlement cannot be costed.
        return {
            "status": "UNMEASURABLE",
            "carry_pnl_usd": None,
            "trade_count": trade_count,
            "settlement_crossing_count": franchissements,
            "settlement_interval_hours": 1,
            "reason": "ACCEPTED_TRADE_CROSSES_FUNDING_BOUNDARY",
        }
    if franchissements:
        # Rates can support a proxy estimate only. Preserve the full crossed-settlement count
        # even when one rate is missing, so downstream proof admission sees the exposure.
        mesure = _FUNDING_REEL.funding_des_trades(trades, taux_funding_par_coin)
        return {
            **mesure,
            "trade_count": trade_count,
            "settlement_interval_hours": 1,
            "settlement_crossing_count": franchissements,
            "reason": mesure.get("reason")
            or (
                "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"
                if mesure.get("status") == "ESTIMATED"
                else "FUNDING_RATE_NOT_OBSERVED_AT_CROSSED_BOUNDARY"
            ),
        }
    mesure_zero = _FUNDING_REEL.funding_des_trades(
        trades, taux_funding_par_coin or {}
    )
    if mesure_zero.get("status") != "MEASURED":
        return {
            **mesure_zero,
            "trade_count": trade_count,
            "settlement_interval_hours": 1,
            "reason": mesure_zero.get("reason") or "FUNDING_PNL_UNMEASURABLE",
        }
    return {
        **mesure_zero,
        "status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
        "carry_pnl_usd": 0.0,
        "carry_pnl_usd_exact_decimal": "0",
        "trade_count": trade_count,
        "settlement_crossing_count": 0,
        "settlement_interval_hours": 1,
        "reason": "NO_EXECUTED_POSITIONS" if trade_count == 0 else "NO_SETTLEMENT_CROSSED",
    }


def _attach_funding_net(
    trades: Sequence[Mapping[str, Any]], receipt: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], str | None]:
    """Attach exact settled net, or separately labelled proxy diagnostics."""
    estimate_only = receipt.get("status") == "ESTIMATED"
    empty_score = [
        {
            **dict(trade),
            "net_after_funding_usd": None,
            "net_after_funding_usd_exact_decimal": None,
            "funding_estimate_usd": None,
            "funding_estimate_usd_exact_decimal": None,
            "net_after_funding_estimate_usd": None,
            "net_after_funding_estimate_usd_exact_decimal": None,
        }
        for trade in trades
    ]
    if receipt.get("status") not in {
        "MEASURED",
        "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
        "ESTIMATED",
    }:
        return empty_score, str(
            receipt.get("reason") or "FUNDING_RECEIPT_UNMEASURABLE"
        )
    rows = receipt.get("trade_receipts")
    if (
        not isinstance(rows, Sequence)
        or isinstance(rows, (str, bytes, bytearray))
        or len(rows) != len(trades)
    ):
        return empty_score, "FUNDING_TRADE_RECEIPTS_INCOMPLETE"
    adjusted: list[dict[str, Any]] = []
    for index, (trade, funding) in enumerate(zip(trades, rows, strict=True)):
        if not isinstance(funding, Mapping) or funding.get("status") not in {
            "MEASURED", "ESTIMATED"
        }:
            return empty_score, "FUNDING_TRADE_UNMEASURABLE"
        if funding.get("trade_index") != index:
            return empty_score, "FUNDING_TRADE_RECEIPT_ORDER_MISMATCH"
        trade_id = trade.get("trade_id")
        if trade_id is not None and funding.get("trade_id") != trade_id:
            return empty_score, "FUNDING_TRADE_RECEIPT_ID_MISMATCH"
        execution_net = decimal_value(
            trade.get("net_pnl_usd_exact_decimal")
            if trade.get("net_pnl_usd_exact_decimal") is not None
            else trade.get("net_pnl_usd")
        )
        carry = decimal_value(
            funding.get("estimated_carry_pnl_usd_exact_decimal")
            if estimate_only and funding.get("status") == "ESTIMATED"
            else funding.get("carry_pnl_usd_exact_decimal")
        )
        after_funding = (
            decimal_sum((execution_net, carry))
            if execution_net is not None and carry is not None
            else None
        )
        after_float = (
            float_not_above(after_funding) if after_funding is not None else None
        )
        carry_float = float_not_above(carry) if carry is not None else None
        if after_funding is None or after_float is None or carry_float is None:
            return empty_score, "FUNDING_ADJUSTED_NET_INVALID"
        if estimate_only:
            adjusted.append(
                {
                    **dict(trade),
                    "funding_pnl_usd": None,
                    "funding_pnl_usd_exact_decimal": None,
                    "funding_estimate_usd": carry_float,
                    "funding_estimate_usd_exact_decimal": format(carry, "f"),
                    "net_after_funding_usd": None,
                    "net_after_funding_usd_exact_decimal": None,
                    "net_after_funding_estimate_usd": after_float,
                    "net_after_funding_estimate_usd_exact_decimal": format(after_funding, "f"),
                }
            )
        else:
            adjusted.append(
                {
                    **dict(trade),
                    "funding_pnl_usd": carry_float,
                    "funding_pnl_usd_exact_decimal": format(carry, "f"),
                    "net_after_funding_usd": after_float,
                    "net_after_funding_usd_exact_decimal": format(after_funding, "f"),
                    "funding_estimate_usd": None,
                    "funding_estimate_usd_exact_decimal": None,
                    "net_after_funding_estimate_usd": None,
                    "net_after_funding_estimate_usd_exact_decimal": None,
                }
            )
    return adjusted, None


def _not_evaluated_funding_receipt(reason: str) -> dict[str, Any]:
    return {
        "status": "NOT_EVALUATED",
        "carry_pnl_usd": None,
        "trade_count": None,
        "settlement_crossing_count": None,
        "settlement_interval_hours": 1,
        "reason": reason,
    }


def _aggregate_funding_receipt(
    segments: Mapping[str, Mapping[str, Any]],
    taux_funding_par_coin: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    receipts: dict[str, dict[str, Any]] = {}
    for name in REQUIRED_FUNDING_SEGMENTS:
        segment = segments.get(name)
        if not isinstance(segment, Mapping):
            receipts[name] = _not_evaluated_funding_receipt(
                "REQUIRED_SEGMENT_MISSING"
            )
            continue
        if segment.get("heldout_evaluated") is not True:
            receipts[name] = _not_evaluated_funding_receipt(
                "SEGMENT_NOT_EVALUATED"
            )
            continue

        calendar_stats = segment.get("calendar_day_statistics")
        if (
            not isinstance(calendar_stats, Mapping)
            or calendar_stats.get("status") != "MEASURABLE"
        ):
            receipts[name] = {
                "status": "UNMEASURABLE",
                "carry_pnl_usd": None,
                "trade_count": None,
                "settlement_crossing_count": None,
                "settlement_interval_hours": 1,
                "reason": "SEGMENT_COVERAGE_UNMEASURABLE",
            }
            continue

        raw = segment.get("funding_receipt")
        if not isinstance(raw, Mapping):
            receipts[name] = {
                "status": "UNMEASURABLE",
                "carry_pnl_usd": None,
                "trade_count": None,
                "settlement_crossing_count": None,
                "settlement_interval_hours": 1,
                "reason": "SEGMENT_FUNDING_RECEIPT_MISSING",
            }
            continue

        receipt = dict(raw)
        if receipt.get("status") in {
            "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
            "MEASURED",
            "ESTIMATED",
        }:
            trades = segment.get("trades")
            if not isinstance(trades, Sequence) or isinstance(
                trades, (str, bytes, bytearray)
            ):
                receipt = {
                    **receipt,
                    "status": "UNMEASURABLE",
                    "carry_pnl_usd": None,
                    "reason": "SEGMENT_TRADES_MISSING_FOR_FUNDING_PROOF",
                }
            else:
                verified = _funding_receipt(trades, taux_funding_par_coin)
                top_level_carry = segment.get("carry_pnl_usd")
                if (
                    verified.get("status") != receipt.get("status")
                    or receipt.get("carry_pnl_usd") != verified.get("carry_pnl_usd")
                    or receipt.get("trade_count") != verified.get("trade_count")
                    or receipt.get("settlement_crossing_count")
                    != verified.get("settlement_crossing_count")
                    or top_level_carry != verified.get("carry_pnl_usd")
                    or receipt.get("estimated_carry_pnl_usd")
                    != verified.get("estimated_carry_pnl_usd")
                    or (
                        receipt.get("carry_pnl_usd_exact_decimal") is not None
                        and receipt.get("carry_pnl_usd_exact_decimal")
                        != verified.get("carry_pnl_usd_exact_decimal")
                    )
                    or (
                        receipt.get("estimated_carry_pnl_usd_exact_decimal") is not None
                        and receipt.get("estimated_carry_pnl_usd_exact_decimal")
                        != verified.get("estimated_carry_pnl_usd_exact_decimal")
                    )
                ):
                    receipt = {
                        **verified,
                        "status": "UNMEASURABLE",
                        "carry_pnl_usd": None,
                        "reason": (
                            verified.get("reason")
                            if verified.get("status") == "UNMEASURABLE"
                            else "SEGMENT_FUNDING_RECEIPT_INCONSISTENT"
                        ),
                    }
        receipts[name] = receipt

    measured_receipts = all(
        receipt.get("status")
        in {"MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "MEASURED"}
        and isinstance(receipt.get("carry_pnl_usd"), (int, float))
        and not isinstance(receipt.get("carry_pnl_usd"), bool)
        and math.isfinite(float(receipt["carry_pnl_usd"]))
        for receipt in receipts.values()
    )
    if measured_receipts:
        carry_pnl_usd = sum(
            float(receipt["carry_pnl_usd"]) for receipt in receipts.values()
        )
        status = (
            "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
            if carry_pnl_usd == 0.0
            and all(
                receipt.get("status") == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
                for receipt in receipts.values()
            )
            else "MEASURED"
        )
        return {
            "status": status,
            "carry_pnl_usd": carry_pnl_usd,
            "segments": receipts,
            "reason": (
                "ALL_REQUIRED_SEGMENTS_PROVED_NO_SETTLEMENT_CROSSED"
                if status == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
                else "ALL_REQUIRED_SEGMENTS_HAVE_MEASURED_FUNDING_PNL"
            ),
        }
    if any(receipt.get("status") == "UNMEASURABLE" for receipt in receipts.values()):
        status = "UNMEASURABLE"
        reason = "AT_LEAST_ONE_SEGMENT_FUNDING_UNMEASURABLE"
    elif any(receipt.get("status") == "ESTIMATED" for receipt in receipts.values()):
        status = "UNMEASURABLE"
        reason = "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"
    else:
        status = "NOT_EVALUATED"
        reason = "AT_LEAST_ONE_REQUIRED_SEGMENT_NOT_EVALUATED"
    return {
        "status": status,
        "carry_pnl_usd": None,
        "segments": receipts,
        "reason": reason,
    }


# La verification du gel vit dans `copy_vault_v21_verification_du_gel` depuis le 19/11/2026 :
# ce fichier depassait son plafond d'architecture (1 561 > 1 516) apres l'ajout de la mesure
# de funding, et la reponse juste est de sortir du code, pas de relever le plafond. L'import
# est DIFFERE la-bas, pas ici : ce module expose les constantes dont elle a besoin.
from hl_observer.backtesting.copy_vault_v21_verification_du_gel import (  # noqa: E402
    verifier_le_gel as _verified_freeze,
)


def _prepare_segment_rows(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    start_ms: int,
    end_ms: int | None,
    max_reference_lag_ms: int = FROZEN_MAX_REFERENCE_LAG_MS,
) -> tuple[list[tuple[dict[str, Any], float, float | None]], dict[str, int]]:
    """Partie INVARIANTE d'un segment (indépendante des 2 paramètres de filtre).

    Calcule, par metaorder du segment, les features de profondeur causale et le
    notional du 1er fill leader. Mémoïsable car ne dépend que de
    (metaorders, books, bornes) — pas des params cherchés. Accélère chaque essai
    sans changer le moindre résultat (le filtrage param reste dans
    `_segment_candidates`, dans le même ordre -> audit identique).
    """
    audit: dict[str, int] = defaultdict(int)
    prepared: list[tuple[dict[str, Any], float, float | None]] = []
    for raw in metaorders:
        signal_ms = _strict_positive_int(raw.get("signal_ts_ms"))
        if signal_ms is None:
            audit["SIGNAL_TIMESTAMP_UNMEASURABLE"] += 1
            continue
        if signal_ms < start_ms or (end_ms is not None and signal_ms > end_ms):
            continue
        audit["SIGNALS_IN_SEGMENT"] += 1
        row = dict(raw)
        coin = str(row.get("coin") or "")
        if _first_action(row) != "ADD":
            audit["NON_ADD_REJECTED"] += 1
            continue
        books = books_by_coin.get(coin, [])
        features = _reference_depth_features(row, books, max_reference_lag_ms=max_reference_lag_ms)
        if features is None:
            audit["REFERENCE_DEPTH_FEATURE_UNMEASURABLE"] += 1
            continue
        row["signed_reference_depth_imbalance"] = features[0]
        row["reference_two_sided_capacity_usd"] = features[1]
        first_notional = _first_fill_notional_usd(row)
        if first_notional is not None:
            row["first_fill_leader_notional_usd"] = first_notional
        prepared.append((row, features[0], first_notional))
    return prepared, dict(audit)


def _segment_candidates(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *,
    start_ms: int,
    end_ms: int | None,
    minimum_leader_fill_notional_usd: float,
    signed_depth_imbalance_minimum: float,
    max_reference_lag_ms: int = FROZEN_MAX_REFERENCE_LAG_MS,
    prepared_cache: dict[Any, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    # Partie invariante (features/notional) : calculée une fois puis réutilisée
    # via le cache fourni par l'appelant (le labo, qui en contrôle la durée de
    # vie : un cache par corpus chargé). Résultats strictement identiques.
    # #5 — la fenêtre causale (lag) change les lignes préparées : la clé de cache
    # L'INCLUT donc (sinon deux lags partageraient par erreur le même cache).
    if prepared_cache is not None:
        key = (start_ms, end_ms, int(max_reference_lag_ms))
        cached = prepared_cache.get(key)
        if cached is None:
            cached = _prepare_segment_rows(
                metaorders, books_by_coin, start_ms, end_ms, int(max_reference_lag_ms)
            )
            prepared_cache[key] = cached
        prepared, base_audit = cached
    else:
        prepared, base_audit = _prepare_segment_rows(
            metaorders, books_by_coin, start_ms, end_ms, int(max_reference_lag_ms)
        )
    audit: dict[str, int] = defaultdict(int)
    for name, count in base_audit.items():
        audit[name] += count
    candidates: list[dict[str, Any]] = []
    for row, imbalance, first_notional in prepared:
        if float(imbalance) < float(signed_depth_imbalance_minimum):
            audit["DEPTH_IMBALANCE_REJECTED"] += 1
            continue
        if first_notional is None:
            audit["LEADER_FILL_NOTIONAL_UNMEASURABLE"] += 1
            continue
        if first_notional < float(minimum_leader_fill_notional_usd):
            audit["LEADER_FILL_NOTIONAL_REJECTED"] += 1
            continue
        # Copie fraîche par essai (comme l'original faisait `dict(raw)`) : le
        # settle ne doit jamais muter la ligne mémoïsée partagée entre essais.
        candidates.append(dict(row))
        audit["FIXED_POLICY_CANDIDATE"] += 1
    return candidates, dict(audit)


_VOL_LOOKBACK_MS = 3_600_000  # fenêtre causale de 1 h pour la volatilité réalisée


def _causal_realized_move_frac(
    books: Sequence[Mapping[str, Any]], signal_ms: int | None,
    lookback_ms: int = _VOL_LOOKBACK_MS,
) -> float | None:
    """Volatilité réalisée *causale* : écart-type des variations relatives du mid
    sur les carnets observés dans [signal-lookback, signal]. Aucun look-ahead
    (ne lit que des carnets au plus tard au signal)."""
    if not isinstance(signal_ms, int):
        return None
    mids: list[float] = []
    for row in books:
        ts = row.get("ts_ms")
        if not isinstance(ts, int) or ts > signal_ms or ts < signal_ms - lookback_ms:
            continue
        try:
            bid = float(row["bid"])
            ask = float(row["ask"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(bid) and math.isfinite(ask) and bid > 0.0 and ask > bid:
            mids.append((bid + ask) / 2.0)
    if len(mids) < 5:
        return None
    rets = [
        (mids[i] - mids[i - 1]) / mids[i - 1]
        for i in range(1, len(mids))
        if mids[i - 1] > 0.0
    ]
    if len(rets) < 4:
        return None
    mean = sum(rets) / len(rets)
    variance = sum((value - mean) ** 2 for value in rets) / (len(rets) - 1)
    if not math.isfinite(variance) or variance < 0.0:
        return None
    return math.sqrt(variance)


def _settle(
    candidates: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *,
    segment: str,
    params: Mapping[str, Any],
    capital_scenario_usd: float | None = None,
    execution_delay_ms: int = FROZEN_COPY_DELAY_MS,
    fee_bps: float | None = None,
    max_reference_lag_ms: int = FROZEN_MAX_REFERENCE_LAG_MS,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    from hl_observer.backtesting.copy_vault_v21_settlement import _settle as _implementation
    return _implementation(candidates, books_by_coin, segment=segment, params=params, capital_scenario_usd=capital_scenario_usd, execution_delay_ms=execution_delay_ms, fee_bps=fee_bps, max_reference_lag_ms=max_reference_lag_ms)


def _evaluate_segment(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *,
    segment: str,
    start_ms: int,
    end_ms: int | None,
    params: Mapping[str, Any],
    capital_scenario_usd: float | None = None,
    execution_delay_ms: int = FROZEN_COPY_DELAY_MS,
    fee_bps: float | None = None,
    complete_utc_day_starts_ms: Sequence[object] | None = None,
    prepared_cache: dict[Any, Any] | None = None,
    taux_funding_par_coin: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from hl_observer.backtesting.copy_vault_v21_settlement import _evaluate_segment as _implementation
    result = _implementation(metaorders, books_by_coin, segment=segment, start_ms=start_ms, end_ms=end_ms, params=params, capital_scenario_usd=capital_scenario_usd, execution_delay_ms=execution_delay_ms, fee_bps=fee_bps, complete_utc_day_starts_ms=complete_utc_day_starts_ms, prepared_cache=prepared_cache, taux_funding_par_coin=taux_funding_par_coin)
    # Une paire écartée après examen de sa sortie peut libérer artificiellement
    # du capital pour une entrée suivante. Le portefeuille restant est descriptif.
    audit = result.get("replay_audit")
    incomplete = audit.get("INCOMPLETE_EPISODE_REJECTED", 0) if isinstance(audit, Mapping) else None
    coverage_known = type(incomplete) is int and incomplete >= 0
    result["paired_episode_coverage"] = {
        "status": "COMPLETE_FOR_EVALUATED_PAIRS" if coverage_known and incomplete == 0 else "UNPROVEN",
        "incomplete_pairs": incomplete if coverage_known else None,
    }
    if not coverage_known or incomplete:
        result["eligible"] = False
        result["status"] = "FAIL"
        result["reasons"] = list(dict.fromkeys([
            *result.get("reasons", []), "PORTFOLIO_EPISODE_COVERAGE_UNPROVEN",
        ]))
        result["exploratory_partial_portfolio"] = {
            key: result.get(key) for key in (
                "paper_final_equity_usd", "paper_final_equity_usd_exact_decimal",
                "daily_mean_net_pnl_usd", "active_day_mean_net_pnl_usd", "calendar_day_statistics",
                "daily_mean_net_pnl_estimate_usd", "active_day_mean_net_pnl_estimate_usd",
            )
        }
        result["portfolio_financeability_ok"] = False
        result["paper_final_equity_reconciled"] = False
        result["paper_final_equity_usd"] = None
        result["paper_final_equity_usd_exact_decimal"] = None
        result["daily_mean_net_pnl_usd"] = None
        result["active_day_mean_net_pnl_usd"] = None
        result["daily_mean_net_pnl_estimate_usd"] = None
        result["active_day_mean_net_pnl_estimate_usd"] = None
        result["daily_mean_net_pnl_status"] = "UNMEASURABLE"
        result["calendar_day_statistics"] = {"status": "UNMEASURABLE"}
    return result


def evaluate_frozen_v21_segment(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    freeze_payload: Mapping[str, Any],
    *,
    segment: str,
    capital_scenario_usd: float | None = None,
    complete_utc_day_starts_ms: Sequence[object] | None = None,
    prepared_cache: dict[Any, Any] | None = None,
    taux_funding_par_coin: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Reproduce one named segment with the immutable V21 policy.

    ``prepared_cache`` (optionnel) : dict fourni par l'appelant pour mémoïser la
    partie invariante de l'appariement d'entrée entre essais partageant le MÊME
    corpus (metaorders/books). Accélère sans changer le moindre résultat.
    """
    freeze = _verified_freeze(freeze_payload)
    params = dict(freeze["parameters"])
    bounds = dict(params.get("bounds") or {})
    selected = str(segment).strip().lower()
    if selected == "train":
        start_ms = int(bounds["train_start_ms"])
        end_ms: int | None = int(bounds["train_end_ms"])
    elif selected == "validation":
        start_ms = int(bounds["validation_start_ms"])
        end_ms = int(bounds["validation_end_ms"])
    elif selected == "oos":
        start_ms = int(bounds["oos_start_ms"])
        end_ms = int(bounds["oos_end_ms"])
    elif selected == "forward":
        start_ms = int(freeze["frozen_at_ms"]) + 1
        end_ms = None
    else:
        raise ValueError(f"unsupported COPY_V21 segment: {segment!r}")
    return _evaluate_segment(
        metaorders,
        books_by_coin,
        segment=selected,
        start_ms=start_ms,
        end_ms=end_ms,
        params=params,
        capital_scenario_usd=capital_scenario_usd,
        complete_utc_day_starts_ms=complete_utc_day_starts_ms,
        prepared_cache=prepared_cache,
        taux_funding_par_coin=taux_funding_par_coin,
    )


def evaluate_capacity_scenarios(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    freeze_payload: Mapping[str, Any],
    *,
    segment: str = "oos",
    capital_scenarios_usd: Sequence[float] = CAPACITY_SCENARIOS_USD,
) -> dict[str, Any]:
    """Replay the same frozen sizing rule across predeclared hypothetical capital caps."""
    scenarios = [float(value) for value in capital_scenarios_usd]
    if (
        not scenarios
        or any(not math.isfinite(value) or value <= 0.0 for value in scenarios)
        or len(set(scenarios)) != len(scenarios)
    ):
        raise ValueError("COPY_V21_CAPITAL_SCENARIOS_INVALID")
    rows = [
        evaluate_frozen_v21_segment(
            metaorders,
            books_by_coin,
            freeze_payload,
            segment=segment,
            capital_scenario_usd=capital,
        )
        for capital in scenarios
    ]
    return {
        "schema_version": "hypersmart.copy_vault_capacity_diagnostic.v1",
        "segment": str(segment).strip().lower(),
        "scope": "DIAGNOSTIC_ONLY",
        "economic_proof": False,
        "promotion_eligible": False,
        "capital_scenarios_usd": scenarios,
        "sizing_policy": "FROZEN_NOTIONAL_AND_DAILY_LOCK_SCALED_PROPORTIONALLY_TO_CAPITAL",
        "exposure_limit_policy": "GROSS_EXPOSURE_CAPPED_AT_SCENARIO_CAPITAL_NO_LEVERAGE_ASSUMED",
        "instrument_minimum_and_lot_rules": "NOT_EVALUATED_BY_THIS_DIAGNOSTIC",
        "promotion_blocker": "CAPACITY_SCENARIO_IS_NOT_ECONOMIC_PROOF",
        "scenarios": rows,
        "paper_read_only": True,
        "real_execution": False,
    }


def _stress_books(
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *,
    spread_multiplier: float = 1.0,
    depth_multiplier: float = 1.0,
) -> dict[str, list[dict[str, Any]]]:
    if (
        not math.isfinite(float(spread_multiplier))
        or float(spread_multiplier) < 1.0
        or not math.isfinite(float(depth_multiplier))
        or not 0.0 < float(depth_multiplier) <= 1.0
    ):
        raise ValueError("COPY_V21_STRESS_MULTIPLIER_INVALID")
    stressed: dict[str, list[dict[str, Any]]] = {}
    for coin, books in books_by_coin.items():
        stressed_rows: list[dict[str, Any]] = []
        for raw in books:
            row = dict(raw)
            bids = list(row.get("bids5") or ())
            asks = list(row.get("asks5") or ())
            if not bids or not asks:
                stressed_rows.append(row)
                continue
            try:
                best_bid = float(bids[0][0])
                best_ask = float(asks[0][0])
                mid = (best_bid + best_ask) / 2.0
                if (
                    not math.isfinite(mid)
                    or mid <= 0.0
                    or best_ask <= best_bid
                ):
                    raise ValueError

                def transform(levels, *, is_bid: bool, midpoint: float):
                    output = []
                    for level in levels:
                        price, quantity = float(level[0]), float(level[1])
                        if (
                            not math.isfinite(price)
                            or price <= 0.0
                            or not math.isfinite(quantity)
                            or quantity <= 0.0
                        ):
                            raise ValueError
                        stressed_price = (
                            midpoint - (midpoint - price) * float(spread_multiplier)
                            if is_bid
                            else midpoint + (price - midpoint) * float(spread_multiplier)
                        )
                        output.append(
                            [stressed_price, quantity * float(depth_multiplier), *list(level[2:])]
                        )
                    return output

                row["bids5"] = transform(bids, is_bid=True, midpoint=mid)
                row["asks5"] = transform(asks, is_bid=False, midpoint=mid)
                row["bid"] = row["bids5"][0][0]
                row["ask"] = row["asks5"][0][0]
            except (IndexError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError("COPY_V21_STRESS_BOOK_INVALID") from exc
            stressed_rows.append(row)
        stressed[str(coin)] = stressed_rows
    return stressed


def evaluate_stress_matrix(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    freeze_payload: Mapping[str, Any],
    *,
    segment: str = "forward",
) -> dict[str, Any]:
    """Run fixed, labelled stresses through the same V21 execution path."""
    freeze = _verified_freeze(freeze_payload)
    canonical_fee_bps = float(frais_taker_bps("HYPERLIQUID"))
    scenarios: list[dict[str, Any]] = []
    definitions = [
        ("BASELINE_REFERENCE", {}, FROZEN_COPY_DELAY_MS, None),
        ("FEE_X2", {}, FROZEN_COPY_DELAY_MS, canonical_fee_bps * 2.0),
        ("SPREAD_X2", {"spread_multiplier": 2.0}, FROZEN_COPY_DELAY_MS, None),
        ("SPREAD_X3", {"spread_multiplier": 3.0}, FROZEN_COPY_DELAY_MS, None),
        ("DEPTH_50_PERCENT", {"depth_multiplier": 0.5}, FROZEN_COPY_DELAY_MS, None),
        ("DEPTH_25_PERCENT", {"depth_multiplier": 0.25}, FROZEN_COPY_DELAY_MS, None),
    ]
    definitions.extend(
        (
            f"EXTRA_DELAY_{int(extra_ms)}MS",
            {},
            FROZEN_COPY_DELAY_MS + int(extra_ms),
            None,
        )
        for extra_ms in (100, 500, 1_000, 5_000, 30_000, 60_000, 300_000)
    )
    for name, book_stress, delay_ms, stressed_fee_bps in definitions:
        stressed_books = (
            _stress_books(books_by_coin, **book_stress)
            if book_stress
            else books_by_coin
        )
        result = _evaluate_segment(
            metaorders,
            stressed_books,
            segment=f"{segment}_{name.lower()}",
            start_ms=_segment_start_ms(freeze, segment),
            end_ms=_segment_end_ms(freeze, segment),
            params=freeze["parameters"],
            capital_scenario_usd=float(PAPER_EQUITY_USD),
            execution_delay_ms=delay_ms,
            fee_bps=stressed_fee_bps,
        )
        scenarios.append(
            {
                "scenario": name,
                "scope": "DIAGNOSTIC_ONLY",
                "execution_delay_ms": delay_ms,
                "fee_bps": stressed_fee_bps,
                "spread_multiplier": book_stress.get("spread_multiplier", 1.0),
                "depth_multiplier": book_stress.get("depth_multiplier", 1.0),
                "result": result,
            }
        )
    return {
        "schema_version": "hypersmart.copy_vault_stress_diagnostic.v1",
        "segment": str(segment).strip().lower(),
        "scope": "DIAGNOSTIC_ONLY",
        "economic_proof": False,
        "promotion_eligible": False,
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
        "not_evaluated": {
            "funding_adverse": "UNMEASURABLE_FUNDING_ROWS_NOT_WIRED",
            "bull_bear_sideways_regimes": "UNMEASURABLE_REGIME_LABELS_NOT_PROVEN",
            "missing_leader_data": "NOT_SIMULATED_WITHOUT_MEASURED_OBSERVATION_GAPS",
            "partial_fills": "NOT_MODELED_BY_CURRENT_ALL_OR_NONE_EXECUTOR",
            "missing_venue": "NOT_APPLICABLE_SINGLE_VENUE_COPY_VAULT",
            "instrument_minimums_and_lot_rules": "NOT_EVALUATED",
        },
        "paper_read_only": True,
        "real_execution": False,
    }


def _segment_start_ms(freeze: Mapping[str, Any], segment: str) -> int:
    params = dict(freeze["parameters"])
    bounds = dict(params["bounds"])
    name = str(segment).strip().lower()
    if name == "train":
        return int(bounds["train_start_ms"])
    if name == "validation":
        return int(bounds["validation_start_ms"])
    if name == "oos":
        return int(bounds["oos_start_ms"])
    if name == "forward":
        return int(freeze["frozen_at_ms"]) + 1
    raise ValueError(f"unsupported COPY_V21 segment: {segment!r}")


def _segment_end_ms(freeze: Mapping[str, Any], segment: str) -> int | None:
    bounds = dict(freeze["parameters"]["bounds"])
    name = str(segment).strip().lower()
    if name == "train":
        return int(bounds["train_end_ms"])
    if name == "validation":
        return int(bounds["validation_end_ms"])
    if name == "oos":
        return int(bounds["oos_end_ms"])
    if name == "forward":
        return None
    raise ValueError(f"unsupported COPY_V21 segment: {segment!r}")


def evaluate_frozen_v21(
    metaorders: Sequence[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    freeze_payload: Mapping[str, Any],
    *,
    input_audit: Mapping[str, Any] | None = None,
    taux_funding_par_coin: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    freeze = _verified_freeze(freeze_payload)
    params = dict(freeze["parameters"])
    effective_parameters = dict(params)
    effective_parameters["daily_profit_lock_usd"] = NO_PROFIT_CEILING_USD
    bounds = dict(params.get("bounds") or {})

    validation = _evaluate_segment(
        metaorders,
        books_by_coin,
        segment="validation",
        start_ms=int(bounds["validation_start_ms"]),
        end_ms=int(bounds["validation_end_ms"]),
        params=params,
        complete_utc_day_starts_ms=(input_audit or {}).get("complete_utc_day_starts_ms"),
        taux_funding_par_coin=taux_funding_par_coin,
    )
    if validation["eligible"]:
        oos = _evaluate_segment(
            metaorders,
            books_by_coin,
            segment="oos",
            start_ms=int(bounds["oos_start_ms"]),
            end_ms=int(bounds["oos_end_ms"]),
            params=params,
            complete_utc_day_starts_ms=(input_audit or {}).get("complete_utc_day_starts_ms"),
            taux_funding_par_coin=taux_funding_par_coin,
        )
    else:
        oos = {
            "segment": "oos",
            "status": "BLOCKED_BY_VALIDATION",
            "eligible": False,
            "heldout_evaluated": False,
            "retuned_on_heldout": False,
            "paper_read_only": True,
            "real_execution": False,
            "carry_pnl_usd": None,
            "funding_receipt": _not_evaluated_funding_receipt("BLOCKED_BY_VALIDATION"),
        }

    if validation["eligible"] and oos.get("eligible") is True:
        forward = _evaluate_segment(
            metaorders,
            books_by_coin,
            segment="forward",
            start_ms=int(freeze["frozen_at_ms"]) + 1,
            end_ms=None,
            params=params,
            complete_utc_day_starts_ms=(input_audit or {}).get("complete_utc_day_starts_ms"),
            taux_funding_par_coin=taux_funding_par_coin,
        )
    else:
        forward = {
            "segment": "forward",
            "status": "BLOCKED_BY_OOS",
            "eligible": False,
            "heldout_evaluated": False,
            "retuned_on_heldout": False,
            "paper_read_only": True,
            "real_execution": False,
            "carry_pnl_usd": None,
            "funding_receipt": _not_evaluated_funding_receipt("BLOCKED_BY_OOS"),
        }

    funding_receipt = _aggregate_funding_receipt(
        {"validation": validation, "oos": oos, "forward": forward},
        taux_funding_par_coin=taux_funding_par_coin,
    )
    def _uses_crossed_funding(segment: Mapping[str, Any]) -> bool:
        receipt = segment.get("funding_receipt")
        if not isinstance(receipt, Mapping):
            return False
        crossings = receipt.get("settlement_crossing_count")
        return (
            isinstance(crossings, int)
            and not isinstance(crossings, bool)
            and crossings > 0
        )

    funding_used = any(
        _uses_crossed_funding(segment)
        for segment in (validation, oos, forward)
    )
    funding_estimate_used = any(
        isinstance(segment.get("funding_receipt"), Mapping)
        and segment["funding_receipt"].get("status") == "ESTIMATED"
        for segment in (validation, oos, forward)
    )
    funding_audit = (input_audit or {}).get("funding")
    source_proof_allowed = (
        funding_audit.get("economic_proof_allowed") is True
        if isinstance(funding_audit, Mapping)
        else False
    )
    funding_evidence_admissible = (
        (source_proof_allowed or not funding_used) and not funding_estimate_used
    )
    proven = bool(
        validation.get("eligible") is True
        and oos.get("eligible") is True
        and forward.get("eligible") is True
        and funding_receipt.get("status")
        in {"MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "MEASURED"}
        and funding_evidence_admissible
    )
    capacity_diagnostic = (
        evaluate_capacity_scenarios(
            metaorders,
            books_by_coin,
            freeze_payload,
            segment="forward",
        )
        if forward.get("heldout_evaluated") is True
        else {
            "schema_version": "hypersmart.copy_vault_capacity_diagnostic.v1",
            "scope": "DIAGNOSTIC_ONLY",
            "economic_proof": False,
            "promotion_eligible": False,
            "status": "NOT_RUN_FORWARD_NOT_EVALUATED",
            "paper_read_only": True,
            "real_execution": False,
        }
    )
    stress_diagnostic = (
        evaluate_stress_matrix(
            metaorders,
            books_by_coin,
            freeze_payload,
            segment="forward",
        )
        if forward.get("eligible") is True
        else {
            "schema_version": "hypersmart.copy_vault_stress_diagnostic.v1",
            "scope": "DIAGNOSTIC_ONLY",
            "economic_proof": False,
            "promotion_eligible": False,
            "status": "NOT_RUN_FORWARD_NOT_ELIGIBLE",
            "paper_read_only": True,
            "real_execution": False,
        }
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "family": "copy_vault",
        "protocol": PROTOCOL,
        "reference_feature_policy": "LATEST_CAUSAL_RECEIVED_BOOK_AT_OR_BEFORE_SIGNAL_V1",
        "objective_net_usd_per_day": REFERENCE_DAILY_OBJECTIVE_USD,
        "objective_is_informational_reference_only": True,
        "objective_status": (
            _reference_objective_status(validation, oos, forward)
            if funding_evidence_admissible
            else "UNMEASURABLE"
        ),
        "economically_proven": proven,
        "funding_proof_admission": {
            "economic_proof_allowed": funding_evidence_admissible,
            "crossed_funding_used": funding_used,
            "funding_estimate_used": funding_estimate_used,
            "source_admission_status": (
                funding_audit.get("evidence_admission")
                if isinstance(funding_audit, Mapping)
                else "NOT_SPECIFIED"
            ),
            "reason": (
                None
                if funding_evidence_admissible
                else (
                    "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"
                    if funding_estimate_used
                    else "FUNDING_SOURCE_NOT_SAFE_REPLAY_ADMISSIBLE"
                )
            ),
        },
        "selection_scope": "IMMUTABLE_FROZEN_POLICY_SEQUENTIAL_HELDOUT",
        "heldout_used_for_retuning": False,
        "frozen_at_ms": int(freeze["frozen_at_ms"]),
        "parameters_sha256": str(freeze["parameters_sha256"]),
        "parameters": params,
        "effective_parameters_sha256": parameter_hash(effective_parameters),
        "evaluation_policy_overrides": {
            "daily_profit_ceiling_policy": "NEUTRALIZED_AT_EVALUATION_V1",
            "frozen_daily_profit_lock_usd": params["daily_profit_lock_usd"],
            "effective_daily_profit_lock_base_usd": NO_PROFIT_CEILING_USD,
        },
        "input_audit": dict(input_audit or {}),
        "validation": validation,
        "oos": oos,
        "forward": forward,
        "capacity_diagnostic": capacity_diagnostic,
        "stress_diagnostic": stress_diagnostic,
        "carry_pnl_usd": funding_receipt["carry_pnl_usd"],
        "funding_receipt": funding_receipt,
        "paper_read_only": True,
        "real_execution": False,
    }


__all__ = [
    "CAPACITY_SCENARIOS_USD",
    "NO_PROFIT_CEILING_USD",
    "PROTOCOL",
    "SCHEMA_VERSION",
    "evaluate_capacity_scenarios",
    "evaluate_frozen_v21",
    "evaluate_frozen_v21_segment",
    "evaluate_stress_matrix",
]
