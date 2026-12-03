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
from hl_observer.backtesting.copy_vault_book_index import index_des_carnets, liste_des_carnets
from hl_observer.backtesting.copy_vault_execution_math import (
    _book_side,
    _walk_base_quantity,
)
from hl_observer.backtesting.copy_vault_protocol import (
    COPY_DELAY_MS,  # noqa: F401 -- re-exported for the freeze verifier's lazy import
    MAX_GROSS_EXPOSURE_USD,
    MAX_REFERENCE_LAG_MS,  # noqa: F401 -- re-exported for the freeze verifier's lazy import
    MAX_TARGET_LAG_MS,  # noqa: F401 -- re-exported for the freeze verifier's lazy import
    PAPER_EQUITY_USD,
    PAPER_LEVERAGE,
)
from hl_observer.backtesting.copy_vault_v4_train import assess_train_variant
from hl_observer.backtesting.train_statistics import (
    UTC_DAY_MS,
    summarize_complete_utc_days,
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
    trigger_book: Mapping[str, Any] | None = None
    trigger: str | None = None
    for book in books[start:end]:
        net_bps = _executable_net_bps(trade, book)
        if net_bps is None:
            continue
        if net_bps <= -abs(stop_loss_bps):
            trigger_book = book
            trigger = "EXECUTABLE_NET_STOP"
            break
        if net_bps >= abs(take_profit_bps):
            trigger_book = book
            trigger = "EXECUTABLE_NET_TAKE_PROFIT"
            break
    if trigger_book is None:
        return {
            **dict(trade),
            "risk_exit_policy": "FIRST_EXECUTABLE_NET_STOP_OR_TAKE_PROFIT",
            "risk_stop_loss_bps": float(stop_loss_bps),
            "risk_take_profit_bps": float(take_profit_bps),
            "risk_exit_trigger": "LIFECYCLE_FALLBACK",
        }, "LIFECYCLE_FALLBACK"

    direction_multiplier = (
        1 if int(trade["direction"]) == int(metaorder["direction"]) else -1
    )
    dynamic_horizon = int(trigger_book["ts_ms"]) - entry_ms
    adjusted, reason = cv.execute_metaorder(
        metaorder,
        books,
        horizon_ms=dynamic_horizon,
        direction_multiplier=direction_multiplier,
        copy_delay_ms=copy_delay_ms,
        max_reference_lag_ms=int(max_reference_lag_ms),
        max_target_lag_ms=FROZEN_MAX_TARGET_LAG_MS,
        notional_usd=float(trade["notional_usd"]),
        require_causal_books=True,
    )
    if adjusted is None:
        return {
            **dict(trade),
            "risk_exit_policy": "FIRST_EXECUTABLE_NET_STOP_OR_TAKE_PROFIT",
            "risk_stop_loss_bps": float(stop_loss_bps),
            "risk_take_profit_bps": float(take_profit_bps),
            "risk_exit_trigger": "RECONSTRUCTION_REFUSED_FALLBACK",
            "risk_exit_reconstruction_reason": reason,
        }, "RECONSTRUCTION_REFUSED_FALLBACK"
    return {
        **adjusted,
        "risk_exit_policy": "FIRST_EXECUTABLE_NET_STOP_OR_TAKE_PROFIT",
        "risk_stop_loss_bps": float(stop_loss_bps),
        "risk_take_profit_bps": float(take_profit_bps),
        "risk_exit_trigger": str(trigger),
    }, str(trigger)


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
    if capital_scenario_usd is not None:
        try:
            capital_scenario_usd = float(capital_scenario_usd)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("COPY_V21_CAPITAL_SCENARIO_INVALID") from exc
        if not math.isfinite(capital_scenario_usd) or capital_scenario_usd <= 0.0:
            raise ValueError("COPY_V21_CAPITAL_SCENARIO_INVALID")
        sizing_scale = capital_scenario_usd / float(PAPER_EQUITY_USD)
    else:
        sizing_scale = 1.0
    # Le levier est fixe dans le contrat paper. Un gel ou candidat qui demande
    # davantage doit être refusé, jamais évalué avec une exposition supérieure.
    raw_paper_leverage = params.get("paper_leverage", PAPER_LEVERAGE)
    if isinstance(raw_paper_leverage, bool):
        raise ValueError("COPY_V21_PAPER_LEVERAGE_OUTSIDE_CONTRACT")
    try:
        paper_leverage = float(raw_paper_leverage)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("COPY_V21_PAPER_LEVERAGE_OUTSIDE_CONTRACT") from exc
    if not math.isfinite(paper_leverage) or paper_leverage != PAPER_LEVERAGE:
        raise ValueError("COPY_V21_PAPER_LEVERAGE_OUTSIDE_CONTRACT")
    gross_exposure_limit = (
        float(capital_scenario_usd)
        if capital_scenario_usd is not None
        else float(MAX_GROSS_EXPOSURE_USD)
    )
    scenario_params = dict(params)
    profit_ceiling_active = (
        float(params["daily_profit_lock_usd"]) < NO_PROFIT_CEILING_USD
    )
    scenario_params["core_notional_usd"] = float(params["core_notional_usd"]) * sizing_scale
    scenario_params["probe_notional_usd"] = float(params["probe_notional_usd"]) * sizing_scale
    scenario_params["daily_profit_lock_usd"] = float(params["daily_profit_lock_usd"]) * sizing_scale
    if params.get("daily_loss_cap_usd") is not None:
        try:
            scenario_params["daily_loss_cap_usd"] = float(params["daily_loss_cap_usd"]) * sizing_scale
        except (TypeError, ValueError, OverflowError):
            scenario_params["daily_loss_cap_usd"] = None
    audit: dict[str, int] = defaultdict(int)
    trades: list[dict[str, Any]] = []
    placebos: list[dict[str, Any]] = []
    vault_day: dict[tuple[str, int], int] = defaultdict(int)
    coin_day: dict[tuple[str, int], int] = defaultdict(int)
    portfolio = cv.PaperPortfolioLedger(
        starting_equity_usd=(
            capital_scenario_usd
            if capital_scenario_usd is not None
            else PAPER_EQUITY_USD
        ),
        gross_exposure_limit_usd=gross_exposure_limit,
        max_open_positions=int(scenario_params["max_open_positions"]),
    )
    # Index d'horodatages par coin, calculé une seule fois (réutilisé par
    # `_apply_risk_exit`). Pur, ne change aucun résultat.
    ts_by_coin: dict[str, list[int]] = {}

    for metaorder in sorted(
        candidates,
        key=lambda row: (int(row["signal_ts_ms"]), str(row["metaorder_id"])),
    ):
        signal_ms = int(metaorder["signal_ts_ms"])
        day = signal_ms // 86_400_000
        vault_key = (str(metaorder["vault"]), day)
        coin_key = (str(metaorder["coin"]), day)
        if vault_day[vault_key] >= int(scenario_params["vault_daily_limit"]):
            audit["VAULT_DAILY_BUDGET_REJECTED"] += 1
            continue
        if coin_day[coin_key] >= int(scenario_params["coin_daily_limit"]):
            audit["COIN_DAILY_BUDGET_REJECTED"] += 1
            continue
        # UN SEUL ORDRE EN VOL (2/12/2026) : tant que l'entree precedente n'est pas EXAMINEE par le registre (admise ou
        # refusee faute de capital) a signal + delai, on n'envoie pas. Causal ; avant, UNE inversion vidait le segment.
        horloge_ms = portfolio.last_entry_ts_ms
        if horloge_ms is not None and signal_ms + int(execution_delay_ms) < horloge_ms:
            audit["ORDER_IN_FLIGHT_REJECTED"] += 1
            continue
        realized_today = sum(
            float(trade["net_pnl_usd"])
            for trade in trades
            if int(trade["exit_ts_ms"]) <= signal_ms
            and int(trade["exit_ts_ms"]) // 86_400_000 == day
        )
        # Plafond de perte journalière : une fois -X USD réalisés dans la journée,
        # on cesse d'ouvrir (écrête les pires jours). Causal : ne compte que les
        # trades déjà clôturés au plus tard au signal.
        loss_cap = scenario_params.get("daily_loss_cap_usd")
        if loss_cap is not None:
            try:
                loss_cap_value = float(loss_cap)
            except (TypeError, ValueError, OverflowError):
                loss_cap_value = None
            if (
                loss_cap_value is not None
                and math.isfinite(loss_cap_value)
                and loss_cap_value > 0.0
                and realized_today <= -loss_cap_value
            ):
                audit["DAILY_LOSS_CAP_REJECTED"] += 1
                continue
        locked = profit_ceiling_active and realized_today >= float(
            scenario_params["daily_profit_lock_usd"]
        )
        notional_usd = (
            float(scenario_params["probe_notional_usd"])
            if locked
            else float(scenario_params["core_notional_usd"])
        )
        # Sizing ciblé-volatilité (optionnel) : réduit la taille quand la
        # volatilité réalisée causale récente dépasse la cible (et inversement),
        # borné [0.5, 1.5]. Homogénéise le PnL quotidien -> σ plus bas.
        vol_target = scenario_params.get("vol_target_move_frac")
        if vol_target is not None:
            try:
                vol_target_value = float(vol_target)
            except (TypeError, ValueError, OverflowError):
                vol_target_value = 0.0
            if math.isfinite(vol_target_value) and vol_target_value > 0.0:
                realized = _causal_realized_move_frac(
                    books_by_coin.get(str(metaorder["coin"]), []), signal_ms
                )
                if realized is not None and realized > 0.0:
                    vol_scale = max(0.5, min(1.5, vol_target_value / realized))
                    notional_usd = notional_usd * vol_scale
        if not math.isfinite(notional_usd) or notional_usd <= 0.0:
            audit["PAPER_GROSS_EXPOSURE_REJECTED"] += 1
            continue
        sizing_state = "POST_LOCK_NEW_VAULT_PROBE" if locked else "PRE_LOCK_DEPTH_CAPPED_CORE"
        _coin_name = str(metaorder["coin"])
        _coin_books = books_by_coin.get(_coin_name, [])
        books = liste_des_carnets(_coin_books)     # la liste elle-même : son index sert à tous les candidats
        _coin_ts = ts_by_coin.get(_coin_name)
        if _coin_ts is None:
            _coin_ts = [int(row["ts_ms"]) for row in _coin_books]
            ts_by_coin[_coin_name] = _coin_ts
        actual, actual_reason = cv.execute_metaorder(
            metaorder,
            books,
            horizon_ms=int(scenario_params["horizon_ms"]),
            direction_multiplier=1,
            copy_delay_ms=execution_delay_ms,
            max_reference_lag_ms=int(max_reference_lag_ms),
            max_target_lag_ms=FROZEN_MAX_TARGET_LAG_MS,
            notional_usd=notional_usd,
            fee_bps=fee_bps,
            require_causal_books=True,
        )
        placebo, placebo_reason = cv.execute_metaorder(
            metaorder,
            books,
            horizon_ms=int(scenario_params["horizon_ms"]),
            direction_multiplier=-1,
            copy_delay_ms=execution_delay_ms,
            max_reference_lag_ms=int(max_reference_lag_ms),
            max_target_lag_ms=FROZEN_MAX_TARGET_LAG_MS,
            notional_usd=notional_usd,
            fee_bps=fee_bps,
            require_causal_books=True,
        )
        if actual is None or placebo is None:
            if actual is None:
                audit[f"ACTUAL_PROVENANCE_REFUSAL_{actual_reason}"] += 1
            if placebo is None:
                audit[f"PLACEBO_PROVENANCE_REFUSAL_{placebo_reason}"] += 1
            audit["INCOMPLETE_EPISODE_REJECTED"] += 1
            continue

        actual, actual_trigger = _apply_risk_exit(
            actual,
            metaorder,
            books,
            stop_loss_bps=float(scenario_params["stop_loss_bps"]),
            take_profit_bps=float(scenario_params["take_profit_bps"]),
            horizon_ms=int(scenario_params["horizon_ms"]),
            copy_delay_ms=execution_delay_ms,
            book_timestamps=_coin_ts,
            max_reference_lag_ms=int(max_reference_lag_ms),
        )
        placebo, placebo_trigger = _apply_risk_exit(
            placebo,
            metaorder,
            books,
            stop_loss_bps=float(scenario_params["stop_loss_bps"]),
            take_profit_bps=float(scenario_params["take_profit_bps"]),
            horizon_ms=int(scenario_params["horizon_ms"]),
            copy_delay_ms=execution_delay_ms,
            book_timestamps=_coin_ts,
            max_reference_lag_ms=int(max_reference_lag_ms),
        )
        common = {
            "mechanism": "copy_v21_entry_capacity_daily_lock",
            "walk_forward_segment": segment,
            "signal_action": _first_action(metaorder),
            "first_fill_leader_notional_usd": _first_fill_notional_usd(metaorder),
            "signed_reference_depth_imbalance": float(metaorder["signed_reference_depth_imbalance"]),
            "reference_two_sided_capacity_usd": float(metaorder["reference_two_sided_capacity_usd"]),
            "sizing_state": sizing_state,
            "realized_daily_pnl_before_entry_usd": realized_today,
            "daily_profit_lock_usd": float(scenario_params["daily_profit_lock_usd"]),
            "daily_profit_lock_active": profit_ceiling_active,
            "risk_exit_trigger": actual_trigger,
            "placebo_risk_exit_trigger": placebo_trigger,
            "frozen_policy": True,
            "retuned_on_heldout": False,
            "paper_read_only": True,
            "real_execution": False,
        }
        if capital_scenario_usd is not None:
            common.update({
                "economic_scope": "DIAGNOSTIC_ONLY",
                "economically_proven": False,
                "capital_scenario_usd": capital_scenario_usd,
                "capital_scenario_sizing_scale": sizing_scale,
            })
        entry_ms = actual.get("entry_ts_ms")
        exit_ms = actual.get("exit_ts_ms")
        if (
            type(entry_ms) is not int
            or type(exit_ms) is not int
            or entry_ms <= 0
            or exit_ms <= entry_ms
        ):
            audit["PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"] += 1
            continue
        cost_values = [
            cv.decimal_value(actual.get(key))
            for key in (
                "fees_usd",
                "spread_cost_usd",
                "slippage_cost_usd",
                "latency_cost_usd",
            )
        ]
        gross_pnl = cv.decimal_value(actual.get("gross_pnl_usd"))
        reported_net_pnl = cv.decimal_value(actual.get("net_pnl_usd"))
        if (
            gross_pnl is None
            or reported_net_pnl is None
            or any(value is None or value < 0 for value in cost_values)
        ):
            audit["PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"] += 1
            continue
        expected_net_pnl = cv.decimal_sum(
            (gross_pnl, *(value.copy_negate() for value in cost_values if value is not None))
        )
        pnl_discrepancy = (
            cv.decimal_difference(expected_net_pnl, reported_net_pnl)
            if expected_net_pnl is not None
            else None
        )
        reserved_cost = cv.decimal_value(
            actual.get("entry_fee_reserve_usd_exact_decimal")
        )
        reported_reserve = cv.decimal_value(actual.get("entry_fee_reserve_usd"))
        reserve_discrepancy = (
            cv.decimal_difference(reserved_cost, reported_reserve)
            if reserved_cost is not None and reported_reserve is not None
            else None
        )
        if (
            expected_net_pnl is None
            or pnl_discrepancy is None
            or pnl_discrepancy.copy_abs() > cv.USD_RECONCILIATION_ABS_TOLERANCE
            or reserved_cost is None
            or reserved_cost < 0
            or reported_reserve is None
            or reserve_discrepancy is None
            or reserve_discrepancy.copy_abs() > cv.USD_RECONCILIATION_ABS_TOLERANCE
        ):
            audit["PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"] += 1
            continue
        admission = portfolio.admit(
            entry_ts_ms=entry_ms,
            exit_ts_ms=exit_ms,
            notional_usd=actual.get("notional_usd"),
            reserved_cost_usd=reserved_cost,
            net_pnl_usd=actual.get("net_pnl_usd"),
        )
        if admission.get("allowed") is not True:
            reason = str(admission.get("reason") or "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE")
            if reason == "PAPER_GROSS_EXPOSURE_REJECTED":
                audit["PAPER_GROSS_EXPOSURE_REJECTED"] += 1
            elif reason == "PAPER_COST_RESERVE_REJECTED":
                audit["PAPER_COST_RESERVE_REJECTED"] += 1
            elif reason == "PORTFOLIO_CAPACITY_REJECTED":
                audit["PORTFOLIO_CAPACITY_REJECTED"] += 1
            elif reason == "NON_MONOTONIC_ENTRY_ORDER":
                audit["PORTFOLIO_ENTRY_ORDER_UNMEASURABLE"] += 1
            else:
                audit["PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"] += 1
            if reason in {
                "NON_MONOTONIC_ENTRY_ORDER",
                "OPEN_EXPOSURE_EXCEEDS_REMAINING_EQUITY",
                "OPEN_COST_RESERVES_EXCEED_REMAINING_EQUITY",
                "PAPER_ACCOUNT_INSOLVENT",
                "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE",
            }:
                return [], [], dict(audit)
            continue
        common.update({
            "paper_equity_usd": float(admission["equity_usd"]),
            "paper_equity_before_entry_usd": float(admission["equity_usd"]),
            "active_notional_before_trade_usd": float(admission["active_notional_usd"]),
            "active_notional_before_entry_usd": float(admission["active_notional_usd"]),
            "active_notional_before_trade_usd_exact_decimal": format(
                admission["active_notional_usd"], "f"
            ),
            "active_cost_reserve_before_entry_usd": float(
                admission["active_cost_reserve_usd"]
            ),
            "active_cost_reserve_before_trade_usd": float(
                admission["active_cost_reserve_usd"]
            ),
            "active_cost_reserve_before_trade_usd_exact_decimal": format(
                admission["active_cost_reserve_usd"], "f"
            ),
            "paper_cost_reserve_usd": float(admission["reserved_cost_usd"]),
            "paper_cost_reserve_usd_exact_decimal": format(
                admission["reserved_cost_usd"], "f"
            ),
            "paper_capital_committed_before_entry_usd": float(
                admission["committed_capital_usd"]
            ),
            "paper_capital_committed_after_admission_usd": float(
                admission["committed_capital_usd"]
            ),
            "paper_capital_committed_after_admission_usd_exact_decimal": format(
                admission["committed_capital_usd"], "f"
            ),
            "available_notional_before_entry_usd": float(admission["available_notional_usd"]),
            "financeable_under_paper_policy": True,
        })
        trades.append({**actual, **common})
        placebos.append({**placebo, **common})
        vault_day[vault_key] += 1
        coin_day[coin_key] += 1
        audit["ADMITTED_CLOSED_POSITION"] += 1

    finalization = portfolio.finalize()
    if finalization.get("valid") is not True:
        reason = str(finalization.get("reason") or "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE")
        audit["PAPER_PORTFOLIO_FINALIZATION_REJECTED"] += 1
        audit[f"PAPER_PORTFOLIO_FINALIZATION_{reason}"] += 1
        return [], [], dict(audit)
    try:
        final_equity = float(finalization["ending_equity_usd"])
    except (OverflowError, TypeError, ValueError):
        audit["PAPER_PORTFOLIO_FINAL_EQUITY_NOT_SERIALIZABLE"] += 1
        return [], [], dict(audit)
    if not math.isfinite(final_equity):
        audit["PAPER_PORTFOLIO_FINAL_EQUITY_NOT_SERIALIZABLE"] += 1
        return [], [], dict(audit)
    final_equity_exact = format(finalization["ending_equity_usd"], "f")
    for trade in trades:
        trade["paper_portfolio_final_equity_usd"] = final_equity
        trade["paper_portfolio_final_equity_usd_exact_decimal"] = final_equity_exact
    for trade in placebos:
        trade["paper_portfolio_final_equity_usd"] = final_equity
        trade["paper_portfolio_final_equity_usd_exact_decimal"] = final_equity_exact

    return trades, placebos, dict(audit)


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
    try:
        frozen_profit_lock_usd = float(params["daily_profit_lock_usd"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("COPY_V21_DAILY_PROFIT_LOCK_INVALID") from exc
    if not math.isfinite(frozen_profit_lock_usd) or frozen_profit_lock_usd <= 0.0:
        raise ValueError("COPY_V21_DAILY_PROFIT_LOCK_INVALID")
    # The immutable freeze is validated with its original hash above.  Apply the
    # current no-profit-ceiling rule to a private evaluation copy; never rewrite
    # the freeze or its recorded provenance.
    effective_params = dict(params)
    effective_params["daily_profit_lock_usd"] = NO_PROFIT_CEILING_USD
    # #5 — fenêtre causale (lag) cherchable : absente des params (v21 incumbent)
    # -> constante gelée -> comportement strictement identique.
    _reference_lag_ms = int(params.get("reference_lag_ms", FROZEN_MAX_REFERENCE_LAG_MS))
    candidates, candidate_audit = _segment_candidates(
        metaorders,
        books_by_coin,
        start_ms=start_ms,
        end_ms=end_ms,
        minimum_leader_fill_notional_usd=float(params["minimum_leader_fill_notional_usd"]),
        signed_depth_imbalance_minimum=float(params["signed_depth_imbalance_minimum"]),
        max_reference_lag_ms=_reference_lag_ms,
        prepared_cache=prepared_cache,
    )
    trades, placebos, replay_audit = _settle(
        candidates,
        books_by_coin,
        segment=segment,
        params=effective_params,
        capital_scenario_usd=capital_scenario_usd,
        execution_delay_ms=execution_delay_ms,
        fee_bps=fee_bps,
        max_reference_lag_ms=_reference_lag_ms,
    )
    funding_receipt = _funding_receipt(trades, taux_funding_par_coin)
    placebo_funding_receipt = _funding_receipt(
        placebos, taux_funding_par_coin
    )
    scored_trades, funding_error = _attach_funding_net(
        trades, funding_receipt
    )
    scored_placebos, placebo_funding_error = _attach_funding_net(
        placebos, placebo_funding_receipt
    )
    funding_estimate_only = (
        funding_receipt.get("status") == "ESTIMATED"
        or placebo_funding_receipt.get("status") == "ESTIMATED"
    )
    scoring_value_key = (
        "net_after_funding_estimate_usd"
        if funding_estimate_only
        else "net_after_funding_usd"
    )
    assessment = assess_train_variant(
        scored_trades,
        scored_placebos,
        trial_count=int(params["bonferroni_trial_count"]),
        # #6 — limites de concentration cherchables : absentes des params (cas v21
        # incumbent) -> None -> constantes gelées -> comportement strictement identique.
        max_coin_share=params.get("max_coin_trade_share"),
        max_vault_share=params.get("max_vault_trade_share"),
        max_top_positive_share=params.get("max_top_positive_share"),
        net_value_key=scoring_value_key,
    )
    daily_mean = _mean_daily(assessment["statistics"])
    fully_covered_days = None
    if complete_utc_day_starts_ms is not None:
        first_full_day = ((int(start_ms) + UTC_DAY_MS - 1) // UTC_DAY_MS) * UTC_DAY_MS
        fully_covered_days = []
        for day in complete_utc_day_starts_ms:
            if (
                isinstance(day, (int, float))
                and not isinstance(day, bool)
                and math.isfinite(day)
                and int(day) == day
                and (
                    int(day) < first_full_day
                    or (
                    end_ms is not None
                    and int(day) + UTC_DAY_MS - 1 > int(end_ms)
                    )
                )
            ):
                continue
            fully_covered_days.append(day)
    calendar_stats = summarize_complete_utc_days(
        scored_trades,
        value_key=scoring_value_key,
        timestamp_key="exit_ts_ms",
        complete_day_starts_ms=fully_covered_days,
    )
    calendar_stats["valuation_status"] = (
        "ESTIMATE_ONLY" if funding_estimate_only else "SETTLED_OR_NO_CROSSING"
    )
    reasons = list(assessment["reasons"])
    def _has_financeability_receipt(trade: Mapping[str, Any]) -> bool:
        exact_equity = cv.decimal_value(
            trade.get("paper_portfolio_final_equity_usd_exact_decimal")
        )
        raw_equity = trade.get("paper_portfolio_final_equity_usd")
        try:
            serialized_equity = float(raw_equity)
        except (OverflowError, TypeError, ValueError):
            return False
        return bool(
            trade.get("financeable_under_paper_policy") is True
            and exact_equity is not None
            and exact_equity > 0
            and isinstance(raw_equity, (int, float))
            and not isinstance(raw_equity, bool)
            and math.isfinite(serialized_equity)
        )

    # This ledger version settles execution PnL. A funding crossing is not
    # admitted as fully financeable here: the current funding evidence is either
    # estimate-only or is attached after portfolio admission, so it cannot alter
    # capital retrospectively and still be claimed as an exact entry-time budget.
    funding_accounted_for_capital = (
        funding_receipt.get("status") == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
        and funding_error is None
    )
    final_equities = [
        cv.decimal_value(
            trade.get("paper_portfolio_final_equity_usd_exact_decimal")
        )
        for trade in scored_trades
    ]
    final_equity_consistent = bool(final_equities) and all(
        value is not None and value == final_equities[0]
        for value in final_equities
    )
    segment_starting_equity = cv.decimal_value(
        capital_scenario_usd
        if capital_scenario_usd is not None
        else PAPER_EQUITY_USD
    )
    scored_net_values = [
        cv.decimal_value(trade.get("net_after_funding_usd_exact_decimal"))
        for trade in scored_trades
    ]
    expected_final_equity = (
        cv.decimal_sum((segment_starting_equity, *scored_net_values))
        if segment_starting_equity is not None
        and all(value is not None for value in scored_net_values)
        else None
    )
    final_equity_discrepancy = (
        cv.decimal_difference(final_equities[0], expected_final_equity)
        if final_equity_consistent and expected_final_equity is not None
        else None
    )
    final_equity_reconciled = (
        final_equity_discrepancy is not None
        and final_equity_discrepancy.copy_abs()
        <= cv.USD_RECONCILIATION_ABS_TOLERANCE
    )
    serialized_final_equity = None
    if final_equity_consistent and final_equities[0] is not None:
        try:
            serialized_final_equity = float(final_equities[0])
        except (OverflowError, TypeError, ValueError):
            serialized_final_equity = None
        if serialized_final_equity is not None and not math.isfinite(serialized_final_equity):
            serialized_final_equity = None
    portfolio_financeability_ok = (
        bool(scored_trades)
        and funding_accounted_for_capital
        and final_equity_reconciled
        and all(
            _has_financeability_receipt(trade) for trade in scored_trades
        )
    )
    if replay_audit.get("PAPER_PORTFOLIO_FINALIZATION_REJECTED", 0) > 0:
        reasons.append("PAPER_PORTFOLIO_FINALIZATION_REJECTED")
    if scored_trades and not portfolio_financeability_ok:
        reasons.append("PAPER_PORTFOLIO_FINANCEABILITY_UNPROVEN")
    if scored_trades and not funding_accounted_for_capital:
        reasons.append("PAPER_CAPITAL_FUNDING_NOT_IN_LEDGER")
    if calendar_stats.get("status") != "MEASURABLE":
        reasons.append("CALENDAR_PNL_UNMEASURABLE")
    if funding_error is not None:
        reasons.append("FUNDING_PNL_UNMEASURABLE")
    if placebo_funding_error is not None:
        reasons.append("PLACEBO_FUNDING_PNL_UNMEASURABLE")
    if funding_receipt.get("status") == "ESTIMATED":
        reasons.append("FUNDING_SETTLEMENT_ORACLE_UNAVAILABLE")
    if placebo_funding_receipt.get("status") == "ESTIMATED":
        reasons.append("PLACEBO_FUNDING_SETTLEMENT_ORACLE_UNAVAILABLE")
    if funding_receipt["status"] not in {
        "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
        "MEASURED",
        "ESTIMATED",
    }:
        reasons.append("FUNDING_PNL_UNMEASURABLE")
    if placebo_funding_receipt["status"] not in {
        "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
        "MEASURED",
        "ESTIMATED",
    }:
        reasons.append("PLACEBO_FUNDING_PNL_UNMEASURABLE")
    # Per-trade funding is retained on the scored rows; the internal receipt list is
    # intentionally omitted from the aggregate receipt to avoid duplicating large arrays.
    funding_receipt = {
        key: value for key, value in funding_receipt.items()
        if key != "trade_receipts"
    }
    placebo_funding_receipt = {
        key: value for key, value in placebo_funding_receipt.items()
        if key != "trade_receipts"
    }
    return {
        **assessment,
        "segment": segment,
        "status": "PASS" if not reasons else "FAIL",
        "eligible": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
        "start_ms": int(start_ms),
        "end_ms": int(end_ms) if end_ms is not None else None,
        "candidate_count": len(candidates),
        "candidate_audit": candidate_audit,
        "replay_audit": replay_audit,
        "portfolio_financeability_ok": portfolio_financeability_ok,
        "paper_final_equity_reconciled": final_equity_reconciled,
        "paper_final_equity_usd": serialized_final_equity,
        "paper_final_equity_usd_exact_decimal": (
            format(final_equities[0], "f")
            if final_equity_consistent and final_equities[0] is not None
            else None
        ),
        "funding_accounted_for_portfolio_capital": funding_accounted_for_capital,
        "daily_mean_net_pnl_usd": (
            None if funding_estimate_only else calendar_stats["calendar_day_mean_net_pnl_usd"]
        ),
        "daily_mean_net_pnl_estimate_usd": (
            calendar_stats["calendar_day_mean_net_pnl_usd"]
            if funding_estimate_only
            else None
        ),
        "daily_mean_net_pnl_status": (
            "ESTIMATE_ONLY" if funding_estimate_only else calendar_stats.get("status")
        ),
        "active_day_mean_net_pnl_usd": None if funding_estimate_only else daily_mean,
        "active_day_mean_net_pnl_estimate_usd": daily_mean if funding_estimate_only else None,
        "daily_mean_net_pnl_scope": "COMPLETE_UTC_CALENDAR_DAYS",
        "calendar_day_statistics": calendar_stats,
        "trades": scored_trades,
        "placebos": scored_placebos,
        "heldout_evaluated": True,
        "retuned_on_heldout": False,
        "daily_profit_ceiling_policy": "NEUTRALIZED_AT_EVALUATION_V1",
        "frozen_daily_profit_lock_usd": frozen_profit_lock_usd,
        "effective_daily_profit_lock_base_usd": effective_params[
            "daily_profit_lock_usd"
        ],
        "effective_parameters_sha256": parameter_hash(effective_params),
        "paper_read_only": True,
        "real_execution": False,
        "carry_pnl_usd": funding_receipt["carry_pnl_usd"],
        "estimated_carry_pnl_usd": funding_receipt.get("estimated_carry_pnl_usd"),
        "funding_receipt": funding_receipt,
        "placebo_carry_pnl_usd": placebo_funding_receipt.get("carry_pnl_usd"),
        "placebo_estimated_carry_pnl_usd": placebo_funding_receipt.get(
            "estimated_carry_pnl_usd"
        ),
        "placebo_funding_receipt": placebo_funding_receipt,
        "execution_only_statistics": assessment.get(
            "execution_statistics", assessment.get("statistics")
        ),
        "scoring_value_key": scoring_value_key,
        "economic_valuation_status": (
            "ESTIMATE_ONLY" if funding_estimate_only else "MEASURED_OR_NO_SETTLEMENT"
        ),
        "settlement_valuation_basis": (
            "ENTRY_NOTIONAL_RATE_PROXY"
            if funding_estimate_only
            else "NO_SETTLEMENT_CROSSED_OR_EXACT_SETTLEMENT"
        ),
        "economic_scope": "DIAGNOSTIC_ONLY" if capital_scenario_usd is not None else "FROZEN_POLICY_EVALUATION",
        "economically_proven": False if capital_scenario_usd is not None else None,
    }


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
