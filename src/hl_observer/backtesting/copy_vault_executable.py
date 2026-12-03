"""Replay Copy-Vault causal et exécutable en PAPER sur carnets observés."""
from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Iterable, Mapping
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from typing import Any

from hl_observer.backtesting.copy_vault_book_index import (
    _first_at_or_after,
    _last_at_or_before,
    _strict_positive_timestamp,
    index_des_carnets,
    liste_des_carnets,
)
from hl_observer.backtesting.copy_vault_book_loader import load_observed_books
from hl_observer.backtesting.copy_vault_causal_selection import (
    cluster_metaorders,
    select_causal_protocol_inputs,
    select_observed_continuations,
)
from hl_observer.backtesting.copy_vault_evidence import temporal_evidence
from hl_observer.backtesting.copy_vault_execution_math import (
    _book_side,
    _walk_base_quantity,
    _walk_quote_notional,
)
from hl_observer.backtesting.copy_vault_funding_realise import (
    champs_de_portage,
    porte_de_funding,
)
from hl_observer.backtesting.copy_vault_protocol import (
    CHECKPOINT_COLLECTOR_PROTOCOL,
    COPY_DELAY_MS,
    HORIZONS_MS,
    MAX_GROSS_EXPOSURE_USD,
    MAX_OPEN_POSITIONS,
    MAX_REFERENCE_LAG_MS,
    MAX_TARGET_LAG_MS,
    METAORDER_GAP_MS,
    MIN_TRAIN_TRADES,
    NOTIONAL_USD,
    POST_FREEZE_PROOF_POLICY,
    PROTOCOL_NAME,
    TRAIN_ECONOMIC_GATE_VERSION,
    TRAIN_FRACTION,
    VALIDATION_FRACTION,
    canonical_metaorder_id,
    classify_live_entry_action,
    expected_open_direction,
    protocol_signature,
)
from hl_observer.economics.assumptions import (
    CostComponentReceipt,
    EconomicConfigError,
    EconomicRunMode,
    ZeroCostReason,
    is_certifiable_mode,
)
from hl_observer.economics.families import build_copy_vault_contract
from hl_observer.economics.numeric import (
    USD_RECONCILIATION_ABS_TOLERANCE,
    decimal_difference,
    decimal_sum,
    decimal_value,
    float_not_above,
    float_not_below,
)
from hl_observer.normalization.l2_book import validate_l2_book_sides
from hl_observer.simulation.economic_objective import STARTING_CAPITAL_USD

SCHEMA_VERSION = "hypersmart.copy_vault_executable.v1"


def causal_book_receipt(
    *, book_ts_ms: object, visible_ts_ms: object,
    decision_ts_ms: object, source_reception_ts_ms: object,
) -> dict[str, Any]:
    """Refuse a book that could not have been visible before the decision."""

    values = (book_ts_ms, visible_ts_ms, decision_ts_ms, source_reception_ts_ms)
    if any(type(value) is not int or value <= 0 for value in values):
        return {"allowed": False, "status": "UNMEASURABLE", "reason": "TIMESTAMP_INCOMPLETE"}
    allowed = bool(source_reception_ts_ms <= visible_ts_ms <= decision_ts_ms and book_ts_ms <= decision_ts_ms)
    return {"allowed": allowed, "status": "PROVEN" if allowed else "REJECTED", "reason": "OK" if allowed else "BOOK_NOT_CAUSAL"}


def _valid_observed_book_top(row: Mapping[str, Any]) -> bool:
    """Validate the common top-of-book fields before any economic arithmetic."""

    try:
        timestamp_raw = row["ts_ms"]
        if any(isinstance(row[name], bool) for name in ("bid", "ask", "capacity_usd")):
            return False
        timestamp = _strict_positive_timestamp(timestamp_raw)
        if timestamp is None:
            return False
        bid = float(row["bid"])
        ask = float(row["ask"])
        capacity = float(row["capacity_usd"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return bool(
        timestamp > 0
        and math.isfinite(bid)
        and math.isfinite(ask)
        and math.isfinite(capacity)
        and bid > 0.0
        and ask > bid
        and capacity > 0.0
    )


def _observed_book_epoch_rejection(
    rows: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    *,
    require_proven_identity: bool = False,
) -> str | None:
    connection_ids = [row.get("connection_id") for row in rows]
    if require_proven_identity and any(
        not isinstance(value, str) or not value for value in connection_ids
    ):
        return "L2_CONNECTION_IDENTITY_INCOMPLETE"
    if any(value is not None for value in connection_ids):
        if any(not isinstance(value, str) or not value for value in connection_ids):
            return "L2_CONNECTION_IDENTITY_INCOMPLETE"
        if len(set(connection_ids)) != 1:
            return "L2_CONNECTION_GAP_CROSSED"
    gap_epochs = [row.get("l2_gap_epoch") for row in rows]
    if require_proven_identity and any(
        type(value) is not int or value < 0 for value in gap_epochs
    ):
        return "L2_GAP_EPOCH_IDENTITY_INCOMPLETE"
    if any(value is not None for value in gap_epochs):
        if any(type(value) is not int or value < 0 for value in gap_epochs):
            return "L2_GAP_EPOCH_IDENTITY_INCOMPLETE"
        if len(set(gap_epochs)) != 1:
            return "L2_GAP_EPOCH_CROSSED"
    return None


def _exact_checkpoint_triplet(
    metaorder: Mapping[str, Any],
    books: list[dict[str, Any]],
    *,
    horizon_ms: int,
    copy_delay_ms: int,
    max_reference_lag_ms: int,
    max_target_lag_ms: int,
    require_explicit_receive_time: bool = False,
) -> tuple[
    tuple[dict[str, Any], dict[str, Any], dict[str, Any], int, int, int] | None,
    str | None,
]:
    """Select only checkpoints cryptographically bound to this metaorder."""
    metaorder_id = str(metaorder.get("metaorder_id") or "")
    matching = index_des_carnets(books).points_de_controle(metaorder_id)   # indexé une fois par liste
    if not matching:
        return None, None
    expected_stages = ("REFERENCE", "ENTRY", f"EXIT_{int(horizon_ms)}")
    expected_checkpoint_ids = (
        f"{metaorder_id}:REFERENCE",
        f"{metaorder_id}:ENTRY",
        f"{metaorder_id}:EXIT:{int(horizon_ms)}",
    )
    selected: list[dict[str, Any]] = []
    for stage, checkpoint_id in zip(expected_stages, expected_checkpoint_ids, strict=True):
        candidates = [row for row in matching if row.get("checkpoint_stage") == stage]
        if len(candidates) != 1:
            return None, (
                "AMBIGUOUS_EXACT_METAORDER_CHECKPOINT"
                if len(candidates) > 1
                else "MISSING_EXACT_METAORDER_CHECKPOINT"
            )
        if str(candidates[0].get("checkpoint_id") or "") != checkpoint_id:
            return None, "CHECKPOINT_ID_BINDING_MISMATCH"
        selected.append(candidates[0])
    reference, entry, exit_book = selected
    signal_ms = int(metaorder["signal_ts_ms"])
    expected_targets = (
        signal_ms,
        signal_ms + int(copy_delay_ms),
        int(entry["ts_ms"]) + int(horizon_ms),
    )
    lags: list[int] = []
    for index, (row, expected_target) in enumerate(zip(selected, expected_targets, strict=True)):
        if require_explicit_receive_time:
            received_at = row.get("received_at_ms")
            if type(received_at) is not int or received_at <= 0:
                return None, "MISSING_CHECKPOINT_RECEIVE_TIME"
            if received_at != row.get("ts_ms"):
                return None, "CHECKPOINT_RECEIVE_TIME_MISMATCH"
        target = int(row.get("checkpoint_target_ms") or 0)
        if target != expected_target:
            return None, "CHECKPOINT_TARGET_BINDING_MISMATCH"
        if index == 0:
            # The book's exchange clock may precede the signal even when the
            # observation arrived afterwards.  A reference must have been
            # available locally at signal time, including direct callers that
            # did not go through load_observed_books (which maps ts_ms to recv).
            received = row.get("received_at_ms", row["ts_ms"])
            if type(received) is not int or received > signal_ms or received < int(row["ts_ms"]):
                return None, "REFERENCE_NOT_AVAILABLE_AT_SIGNAL"
            lag = target - received
            allowed = max_reference_lag_ms
        else:
            lag = int(row["ts_ms"]) - target
            allowed = max_target_lag_ms
        if lag < 0 or lag > int(allowed):
            return None, "STALE_EXACT_METAORDER_CHECKPOINT"
        lags.append(lag)
    return (reference, entry, exit_book, lags[0], lags[1], lags[2]), None


def execute_metaorder(
    metaorder: Mapping[str, Any],
    books: list[dict[str, Any]],
    *,
    horizon_ms: int,
    direction_multiplier: int = 1,
    copy_delay_ms: int = COPY_DELAY_MS,
    max_reference_lag_ms: int = MAX_REFERENCE_LAG_MS,
    max_target_lag_ms: int = MAX_TARGET_LAG_MS,
    notional_usd: float = NOTIONAL_USD,
    fee_bps: float | None = None,
    require_causal_books: bool = False,
    economic_mode: EconomicRunMode | str = EconomicRunMode.EXPLORATORY,
    taux_funding: Mapping[str, Any] | None = None,
    couverture_funding_ms: tuple[int, int] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Execute one closed paper episode or return an explicit refusal code."""
    raw_execution_parameters = (
        notional_usd,
        copy_delay_ms,
        max_reference_lag_ms,
        max_target_lag_ms,
        horizon_ms,
        direction_multiplier,
    )
    if any(isinstance(value, bool) for value in raw_execution_parameters):
        return None, "INVALID_EXECUTION_PARAMETERS"
    try:
        numeric_limits = (
            float(notional_usd), float(copy_delay_ms), float(max_reference_lag_ms),
            float(max_target_lag_ms), float(horizon_ms),
        )
    except (TypeError, ValueError, OverflowError):
        return None, "INVALID_EXECUTION_PARAMETERS"
    if (
        not math.isfinite(numeric_limits[0]) or numeric_limits[0] <= 0.0
        or any(not math.isfinite(value) or value < 0.0 for value in numeric_limits[1:])
        or numeric_limits[4] <= 0.0
        or direction_multiplier not in (-1, 1)
    ):
        return None, "INVALID_EXECUTION_PARAMETERS"
    if any(isinstance(metaorder.get(key), bool) for key in ("signal_ts_ms", "direction")):
        return None, "INVALID_METAORDER"
    try:
        signal_ms = int(metaorder["signal_ts_ms"])
        meta_direction = int(metaorder["direction"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, "INVALID_METAORDER"
    if signal_ms < 0 or meta_direction not in (-1, 1):
        return None, "INVALID_METAORDER"
    contract = build_copy_vault_contract(
        mode=economic_mode,
        notional_usd=float(notional_usd),
        copy_delay_ms=float(copy_delay_ms),
        max_reference_lag_ms=float(max_reference_lag_ms),
        max_target_lag_ms=float(max_target_lag_ms),
    )
    if fee_bps is not None and is_certifiable_mode(economic_mode):
        raise EconomicConfigError(
            "fee_bps local interdit en mode certifiable; utiliser l'autorite de frais canonique",
            field="fee_bps",
        )
    canonical_fee_bps = float(
        contract.registry.get("fee.taker.hyperliquid.bps").value
    )
    rate_bps = canonical_fee_bps if fee_bps is None else float(fee_bps)
    if not math.isfinite(rate_bps) or rate_bps < 0.0:
        raise EconomicConfigError("fee_bps invalide", field="fee_bps")
    if not books:
        return None, "NO_OBSERVED_BOOK_FOR_COIN"
    signal_ms = int(metaorder["signal_ts_ms"])
    try:
        checkpoint_triplet, checkpoint_reason = _exact_checkpoint_triplet(
            metaorder,
            books,
            horizon_ms=int(horizon_ms),
            copy_delay_ms=int(copy_delay_ms),
            max_reference_lag_ms=int(max_reference_lag_ms),
            max_target_lag_ms=int(max_target_lag_ms),
            require_explicit_receive_time=is_certifiable_mode(economic_mode),
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, "INVALID_OBSERVED_BOOK"
    if checkpoint_reason is not None and (
        checkpoint_reason != "REFERENCE_NOT_AVAILABLE_AT_SIGNAL"
        or is_certifiable_mode(economic_mode)
    ):
        return None, checkpoint_reason
    if checkpoint_triplet is not None:
        reference, entry, exit_book, reference_lag, entry_lag, exit_lag = checkpoint_triplet
        book_binding_method = "EXACT_METAORDER_CHECKPOINTS"
    else:
        # Select the chronologically correct observation first.  Filtering out
        # non-causal rows here could silently jump to a later book and make a
        # forward episode look causal.  The explicit guard below must diagnose
        # and reject the selected triplet instead.
        continuous_books, continuous_refusal = index_des_carnets(books).continus()
        if not continuous_books and checkpoint_reason is not None:
            return None, checkpoint_reason
        if continuous_refusal is not None:   # mêmes refus, dans le même ordre, qu'un parcours complet
            return None, continuous_refusal
        continuous_index = index_des_carnets(continuous_books)
        reference, reference_lag = _last_at_or_before(
            continuous_books, signal_ms, max_reference_lag_ms, continuous_index
        )
        if reference is None:
            return None, "STALE_OR_MISSING_REFERENCE_BOOK"
        entry_target_ms = signal_ms + int(copy_delay_ms)
        entry, entry_lag = _first_at_or_after(
            continuous_books, entry_target_ms, max_target_lag_ms, continuous_index
        )
        if entry is None:
            return None, "STALE_OR_MISSING_ENTRY_BOOK"
        exit_target_ms = int(entry["ts_ms"]) + int(horizon_ms)
        exit_book, exit_lag = _first_at_or_after(
            continuous_books, exit_target_ms, max_target_lag_ms, continuous_index
        )
        if exit_book is None:
            return None, "STALE_OR_MISSING_EXIT_BOOK"
        book_binding_method = "CONTINUOUS_CAUSAL_BOOK"
    causal_books = all(
        row.get("causal_observation") is True
        for row in (reference, entry, exit_book)
    )
    if require_causal_books and not causal_books:
        return None, "NON_CAUSAL_FORWARD_BOOK"
    epoch_rejection = _observed_book_epoch_rejection(
        (reference, entry, exit_book),
        require_proven_identity=(
            require_causal_books
            and book_binding_method == "CONTINUOUS_CAUSAL_BOOK"
        ),
    )
    if epoch_rejection is not None:
        return None, epoch_rejection
    if not all(
        _valid_observed_book_top(row) for row in (reference, entry, exit_book)
    ):
        return None, "INVALID_OBSERVED_BOOK"
    for row in (reference, entry, exit_book):
        has_bids, has_asks = "bids5" in row, "asks5" in row
        if has_bids != has_asks:
            return None, "INVALID_OBSERVED_BOOK_L2"
        if has_bids:
            _, l2_reason = validate_l2_book_sides(
                row.get("bids5"), row.get("asks5"),
                bid=row.get("bid"), ask=row.get("ask"),
            )
            if l2_reason is not None:
                return None, "INVALID_OBSERVED_BOOK_L2"
    entry_ts_ms = int(entry["ts_ms"])
    checkpoint_writer_ids = {
        str(row.get("writer_run_id") or "").strip()
        for row in (reference, entry, exit_book)
        if str(row.get("writer_run_id") or "").strip()
    }
    checkpoint_clean_epochs = {
        int(row.get("clean_epoch_ms") or 0)
        for row in (reference, entry, exit_book)
        if int(row.get("clean_epoch_ms") or 0) > 0
    }
    checkpoint_writer_run_id = (
        next(iter(checkpoint_writer_ids))
        if book_binding_method == "EXACT_METAORDER_CHECKPOINTS"
        and len(checkpoint_writer_ids) == 1
        else None
    )
    checkpoint_clean_epoch_ms = (
        next(iter(checkpoint_clean_epochs))
        if book_binding_method == "EXACT_METAORDER_CHECKPOINTS"
        and len(checkpoint_clean_epochs) == 1
        else None
    )
    all_checkpoints_post_clean_epoch = bool(
        checkpoint_writer_run_id
        and checkpoint_clean_epoch_ms
        and all(
            int(row["ts_ms"]) >= checkpoint_clean_epoch_ms
            and str(row.get("writer_run_id") or "") == checkpoint_writer_run_id
            and int(row.get("clean_epoch_ms") or 0) == checkpoint_clean_epoch_ms
            for row in (reference, entry, exit_book)
        )
    )
    if min(float(entry["capacity_usd"]), float(exit_book["capacity_usd"])) < float(notional_usd):
        return None, "OBSERVED_TOP_CAPACITY_TOO_LOW"
    direction = meta_direction * int(direction_multiplier)
    if direction not in (-1, 1):
        return None, "INVALID_DIRECTION"
    # Tout règlement traversé est refusé tant que le cashflow ne peut pas être valorisé
    # avec quantité et oracle au point de règlement. Un taux seul n'ouvre pas la porte.
    carry, refus_funding = porte_de_funding(
        coin=str(entry.get("coin") or metaorder.get("coin") or ""),
        entree_ms=entry_ts_ms, sortie_ms=int(exit_book["ts_ms"]),
        notionnel_usd=float(notional_usd), direction=int(direction),
        taux_funding=taux_funding, couverture_ms=couverture_funding_ms,
    )
    if refus_funding is not None:
        return None, refus_funding
    reference_mid = (float(reference["bid"]) + float(reference["ask"])) / 2.0
    reference_spread_bps = (
        (float(reference["ask"]) - float(reference["bid"])) / reference_mid * 10_000.0
    )
    regime_id = (
        "REF_SPREAD_TIGHT_LE_10BPS"
        if reference_spread_bps <= 10.0
        else "REF_SPREAD_WIDE_GT_10BPS"
    )
    entry_mid = (float(entry["bid"]) + float(entry["ask"])) / 2.0
    exit_mid = (float(exit_book["bid"]) + float(exit_book["ask"])) / 2.0
    top_entry_exec = float(entry["ask"] if direction > 0 else entry["bid"])
    top_exit_exec = float(exit_book["bid"] if direction > 0 else exit_book["ask"])
    entry_levels = _book_side(
        entry,
        "asks5" if direction > 0 else "bids5",
        expected_best=top_entry_exec,
        descending=direction < 0,
    )
    exit_levels = _book_side(
        exit_book,
        "bids5" if direction > 0 else "asks5",
        expected_best=top_exit_exec,
        descending=direction > 0,
    )
    exact_l2_observed = entry_levels is not None and exit_levels is not None
    if is_certifiable_mode(economic_mode) and not exact_l2_observed:
        return None, "MISSING_EXACT_L2_LEVELS"
    if exact_l2_observed:
        entry_fill = _walk_quote_notional(entry_levels, float(notional_usd))
        if entry_fill is None:
            return None, "INSUFFICIENT_OBSERVED_ENTRY_DEPTH"
        entry_exec, quantity = entry_fill
        walked_exit = _walk_base_quantity(exit_levels, quantity)
        if walked_exit is None:
            return None, "INSUFFICIENT_OBSERVED_EXIT_DEPTH"
        exit_exec = walked_exit
    else:
        entry_exec = top_entry_exec
        exit_exec = top_exit_exec
        quantity = float(notional_usd) / entry_exec
    gross_from_reference = quantity * direction * (exit_mid - reference_mid)
    signed_latency_usd = quantity * direction * (entry_mid - reference_mid)
    latency = max(0.0, signed_latency_usd)
    latency_benefit = max(0.0, -signed_latency_usd)
    gross_pnl = gross_from_reference + latency_benefit
    top_executable_before_fees = quantity * direction * (
        top_exit_exec - top_entry_exec
    )
    executable_before_fees = quantity * direction * (exit_exec - entry_exec)
    delayed_mid_pnl = quantity * direction * (exit_mid - entry_mid)
    spread_cost = delayed_mid_pnl - top_executable_before_fees
    if spread_cost < -1e-8:
        return None, "NEGATIVE_SPREAD_COST_INVARIANT"
    spread_cost = max(0.0, spread_cost)
    slippage = top_executable_before_fees - executable_before_fees
    if slippage < -1e-8:
        return None, "NEGATIVE_SLIPPAGE_COST_INVARIANT"
    slippage = max(0.0, slippage)
    fees = (abs(quantity * entry_exec) + abs(quantity * exit_exec)) * rate_bps / 10_000.0
    entry_notional_decimal = decimal_value(abs(quantity * entry_exec))
    fee_rate_decimal = decimal_value(rate_bps)
    if entry_notional_decimal is None or fee_rate_decimal is None:
        return None, "ENTRY_FEE_RESERVE_UNMEASURABLE"
    with localcontext() as context:
        context.prec = 80
        context.rounding = ROUND_CEILING
        entry_fee_reserve = (
            entry_notional_decimal * fee_rate_decimal / Decimal(10_000)
        )
    entry_fee_reserve_float = float_not_below(entry_fee_reserve)
    entry_fee_basis_float = float_not_below(entry_notional_decimal)
    if (
        entry_fee_reserve_float is None
        or entry_fee_basis_float is None
        or not math.isfinite(entry_fee_reserve_float)
        or not math.isfinite(entry_fee_basis_float)
    ):
        return None, "ENTRY_FEE_RESERVE_UNMEASURABLE"
    net = gross_pnl - spread_cost - fees - slippage - latency
    expected = executable_before_fees - fees
    if not math.isclose(net, expected, abs_tol=1e-8):
        return None, "ECONOMIC_RECONCILIATION_FAILED"
    identity = {
        "metaorder_id": metaorder["metaorder_id"], "entry_ts_ms": entry["ts_ms"],
        "exit_ts_ms": exit_book["ts_ms"], "direction": direction, "horizon_ms": int(horizon_ms),
    }
    trade_id = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    signed_latency_move = direction * (entry_mid - reference_mid) / reference_mid * 10_000.0
    latency_zero_reason = (
        ZeroCostReason.NOT_APPLICABLE
        if latency == 0.0 and signed_latency_usd < 0.0
        else ZeroCostReason.MEASURED_ZERO
        if latency == 0.0
        else None
    )
    slippage_zero_reason = (
        ZeroCostReason.MEASURED_ZERO
        if exact_l2_observed and slippage == 0.0
        else ZeroCostReason.NOT_APPLICABLE
        if not exact_l2_observed
        else None
    )
    cost_component_receipts = {
        "fees": CostComponentReceipt(
            component="fees",
            amount_usd=fees,
            zero_reason=ZeroCostReason.MEASURED_ZERO if fees == 0.0 else None,
            formula_id="copy_vault.round_trip_fee.v1",
            reality_model_version=contract.reality_model_version,
            provenance_ids=("fee.taker.hyperliquid.bps", "copy_vault.paper_notional_usd"),
        ).as_dict(),
        "spread": CostComponentReceipt(
            component="spread",
            amount_usd=spread_cost,
            zero_reason=ZeroCostReason.MEASURED_ZERO if spread_cost == 0.0 else None,
            formula_id="copy_vault.executable_bid_ask_spread.v1",
            reality_model_version=contract.reality_model_version,
            provenance_ids=("entry_book.bid_ask", "exit_book.bid_ask"),
        ).as_dict(),
        "slippage": CostComponentReceipt(
            component="slippage",
            amount_usd=slippage,
            zero_reason=slippage_zero_reason,
            formula_id=(
                "copy_vault.observed_l2_vwap.v1"
                if exact_l2_observed
                else "copy_vault.legacy_top_only.v1"
            ),
            reality_model_version=contract.reality_model_version,
            provenance_ids=("entry_book.bids5_asks5", "exit_book.bids5_asks5"),
        ).as_dict(),
        "latency": CostComponentReceipt(
            component="latency",
            amount_usd=latency,
            zero_reason=latency_zero_reason,
            formula_id="copy_vault.adverse_latency.v1",
            reality_model_version=contract.reality_model_version,
            provenance_ids=("reference_ts_ms", "entry_ts_ms"),
        ).as_dict(),
    }
    economic_receipt = contract.receipt()
    if fee_bps is not None:
        economic_receipt["certification"] = {
            **dict(economic_receipt["certification"]),
            "ready": False,
            "assumption_snapshot_hash": None,
            "failures": [
                *list(economic_receipt["certification"].get("failures") or ()),
                {
                    "assumption_id": "fee.taker.hyperliquid.bps",
                    "reason": "EXPLORATORY_LOCAL_FEE_OVERRIDE",
                },
            ],
        }
    def _book_evidence(row: Mapping[str, Any], role: str) -> dict[str, Any] | None:
        dataset_id = row.get("source_dataset_id")
        shard_sha = row.get("source_shard_sha256")
        raw_sha = row.get("source_raw_sha256")
        if (
            not isinstance(dataset_id, str) or not dataset_id.strip()
            or not isinstance(shard_sha, str) or len(shard_sha) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in shard_sha)
            or not isinstance(raw_sha, str) or len(raw_sha) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in raw_sha)
        ):
            return None
        return {
            "role": role,
            "dataset_id": dataset_id.strip(),
            "shard_sha256": shard_sha.lower(),
            "raw_frame_sha256": raw_sha.lower(),
            "source_catalog_sha256": row.get("source_catalog_sha256"),
            "quality": row.get("source_quality_status"),
            "manifest_verified": row.get("source_manifest_verified") is True,
            "replay_compatible": row.get("source_replay_compatible") is True,
            "exchange_ts_ms": row.get("exchange_ts_ms"),
            "received_at_ms": row.get("received_at_ms"),
            "source": row.get("source"),
        }

    def _book_timing_is_verified(row: Mapping[str, Any]) -> bool:
        exchange_ts_ms = row.get("exchange_ts_ms")
        received_at_ms = row.get("received_at_ms")
        return bool(
            type(exchange_ts_ms) is int
            and exchange_ts_ms > 0
            and type(received_at_ms) is int
            and received_at_ms >= exchange_ts_ms
        )

    signal_member_ids = {
        str(value)
        for value in (metaorder.get("member_event_ids_at_signal") or ())
        if isinstance(value, (str, int)) and not isinstance(value, bool)
    }
    raw_leader_evidence = metaorder.get("source_evidence_refs")
    leader_fill_evidence_refs = [
        dict(row)
        for row in raw_leader_evidence
        if isinstance(row, Mapping)
        and (not signal_member_ids or str(row.get("event_id") or "") in signal_member_ids)
        and row.get("forward_evidence_allowed") is True
        and isinstance(row.get("event_ts_ms"), int)
        and not isinstance(row.get("event_ts_ms"), bool)
        and isinstance(row.get("received_at_ms"), int)
        and not isinstance(row.get("received_at_ms"), bool)
        and 0 < row["event_ts_ms"] <= row["received_at_ms"] <= signal_ms
    ] if isinstance(raw_leader_evidence, (list, tuple)) else []
    expected_signal_fills = metaorder.get("confirmation_fill_count")
    if type(expected_signal_fills) is not int or expected_signal_fills <= 0:
        expected_signal_fills = len(signal_member_ids) or int(metaorder.get("fill_count") or 0)
    leader_fill_evidence_missing_count = max(
        0, int(expected_signal_fills) - len(leader_fill_evidence_refs)
    )
    leader_fill_evidence_complete = bool(
        expected_signal_fills > 0
        and len(leader_fill_evidence_refs) == expected_signal_fills
        and len({row.get("source_catalog_sha256") for row in leader_fill_evidence_refs}) == 1
        and all(
            row.get("quality") == "SAFE"
            and row.get("manifest_verified") is True
            and row.get("replay_compatible") is True
            and isinstance(row.get("source_catalog_sha256"), str)
            and len(str(row.get("source_catalog_sha256"))) == 64
            and all(
                char in "0123456789abcdef"
                for char in str(row.get("source_catalog_sha256")).lower()
            )
            and row.get("forward_evidence_allowed") is True
            for row in leader_fill_evidence_refs
        )
    )

    execution_evidence_rows = [
        _book_evidence(reference, "REFERENCE"),
        _book_evidence(entry, "ENTRY"),
        _book_evidence(exit_book, "EXIT"),
    ]
    execution_evidence_refs = [row for row in execution_evidence_rows if row is not None]
    execution_book_safe_evidence_complete = bool(
        len(execution_evidence_refs) == 3
        and len({row.get("source_catalog_sha256") for row in execution_evidence_refs}) == 1
        and all(
            row.get("quality") == "SAFE"
            and row.get("manifest_verified") is True
            and row.get("replay_compatible") is True
            and isinstance(row.get("source_catalog_sha256"), str)
            and len(row["source_catalog_sha256"]) == 64
            and all(char in "0123456789abcdef" for char in row["source_catalog_sha256"].lower())
            and _book_timing_is_verified(row)
            for row in execution_evidence_refs
        )
    )
    execution_book_unverified_count = 3 - len(execution_evidence_refs) + sum(
        not (
            row.get("quality") == "SAFE"
            and row.get("manifest_verified") is True
            and row.get("replay_compatible") is True
            and isinstance(row.get("source_catalog_sha256"), str)
            and len(row["source_catalog_sha256"]) == 64
            and all(char in "0123456789abcdef" for char in row["source_catalog_sha256"].lower())
            and _book_timing_is_verified(row)
        )
        for row in execution_evidence_refs
    )
    return {
        "trade_id": trade_id,
        "metaorder_id": metaorder["metaorder_id"],
        "vault": metaorder["vault"],
        "leader_id": metaorder["vault"],
        "coin": metaorder["coin"],
        "direction": direction,
        "signal_ts_ms": signal_ms,
        "first_fill_ts_ms": int(metaorder.get("first_fill_ts_ms") or signal_ms),
        "signal_source": metaorder.get("signal_source") or "REST_BACKFILL",
        "confirmation_fill_count": metaorder.get("confirmation_fill_count"),
        "leader_notional_usd_at_signal": metaorder.get(
            "leader_notional_usd_at_signal"
        ),
        "confirmation_burst_ms": metaorder.get("confirmation_burst_ms"),
        "member_event_ids_at_signal": list(
            metaorder.get("member_event_ids_at_signal") or ()
        ),
        "leader_fill_evidence_refs": leader_fill_evidence_refs,
        "leader_fill_evidence_missing_count": leader_fill_evidence_missing_count,
        "leader_fill_evidence_status": (
            "SAFE_CAUSAL_COMPLETE" if leader_fill_evidence_complete
            else "INCOMPLETE_OR_UNVERIFIED"
        ),
        "causal_books_eligible": causal_books,
        "causal_forward_eligible": metaorder.get("causal_forward_eligible") is True and causal_books,
        "book_binding_method": book_binding_method,
        "checkpoint_writer_run_id": checkpoint_writer_run_id,
        "checkpoint_clean_epoch_ms": checkpoint_clean_epoch_ms,
        "all_checkpoints_post_clean_epoch": all_checkpoints_post_clean_epoch,
        "reference_ts_ms": reference["ts_ms"],
        "regime_id": regime_id,
        "regime_source": "REFERENCE_BOOK_PRE_SIGNAL",
        "regime_reference_ts_ms": int(reference["ts_ms"]),
        "regime_reference_spread_bps": round(reference_spread_bps, 8),
        "signal_reference_capacity_usd": float(reference["capacity_usd"]),
        "entry_ts_ms": entry["ts_ms"],
        "exit_ts_ms": exit_book["ts_ms"],
        "reference_lag_ms": reference_lag,
        "entry_target_lag_ms": entry_lag,
        "exit_target_lag_ms": exit_lag,
        "observed_latency_ms": int(entry["ts_ms"]) - signal_ms,
        "latency_move_signed_bps_diagnostic": round(signed_latency_move, 8),
        "latency_signed_usd": signed_latency_usd,
        "latency_benefit_in_gross_usd": latency_benefit,
        "latency_cost_method": "adverse_only;favourable_component_in_gross;exact_reconciliation",
        "entry_price": entry_exec,
        "exit_price": exit_exec,
        "entry_top_price": top_entry_exec,
        "exit_top_price": top_exit_exec,
        "exact_l2_vwap_observed": exact_l2_observed,
        "quantity": quantity,
        "notional_usd": float(notional_usd),
        "entry_capacity_usd": float(entry["capacity_usd"]),
        "exit_capacity_usd": float(exit_book["capacity_usd"]),
        "gross_pnl_usd": gross_pnl,
        "fees_usd": fees,
        "entry_fee_reserve_usd": entry_fee_reserve_float,
        "entry_fee_reserve_usd_exact_decimal": format(entry_fee_reserve, "f"),
        "entry_fee_reserve_basis_usd": entry_fee_basis_float,
        "entry_fee_reserve_basis_usd_exact_decimal": format(
            entry_notional_decimal, "f"
        ),
        "entry_fee_reserve_rate_bps": rate_bps,
        "entry_fee_reserve_formula_id": "copy_vault.entry_fee_reserved_before_admission.v1",
        "spread_cost_usd": spread_cost,
        "slippage_cost_usd": slippage,
        "latency_cost_usd": latency,
        "cost_component_receipts": cost_component_receipts,
        "slippage_zero_reason": (
            slippage_zero_reason.value if slippage_zero_reason is not None else None
        ),
        "latency_zero_reason": (
            latency_zero_reason.value if latency_zero_reason is not None else None
        ),
        "assumption_snapshot_hash": contract.registry.snapshot_hash(),
        "economic_contract": economic_receipt,
        "fee_provenance_source": (
            "CANONICAL_ECONOMIC_ASSUMPTION_REGISTRY"
            if fee_bps is None
            else "EXPLORATORY_EXPLICIT_NON_CERTIFIABLE_OVERRIDE"
        ),
        "net_pnl_usd": net,
        **champs_de_portage(net, carry),      # a COTE du net, jamais dedans
        "liquidatable_net": True,
        "paper_read_only": True,
        "real_execution": False,
        "entry_source_line": entry["source_line"],
        "exit_source_line": exit_book["source_line"],
        "execution_book_evidence_refs": execution_evidence_refs,
        "execution_book_evidence_missing_count": 3 - len(execution_evidence_refs),
        "execution_book_evidence_status": (
            "STRUCTURALLY_COMPLETE" if len(execution_evidence_refs) == 3 else "INCOMPLETE"
        ),
        "execution_book_safe_evidence_status": (
            "SAFE_CAUSAL_COMPLETE" if execution_book_safe_evidence_complete
            else "INCOMPLETE_OR_UNVERIFIED"
        ),
        "execution_book_unverified_count": execution_book_unverified_count,
    }, "LIQUIDATABLE_NET"


class PaperPortfolioLedger:
    """Causal x1 ledger reserving entry fees and settling all realized costs at exit."""

    def __init__(
        self,
        *,
        starting_equity_usd: object,
        gross_exposure_limit_usd: object,
        max_open_positions: int,
    ) -> None:
        starting_equity = decimal_value(starting_equity_usd)
        exposure_limit = decimal_value(gross_exposure_limit_usd)
        if (
            starting_equity is None
            or starting_equity <= 0
            or exposure_limit is None
            or exposure_limit <= 0
            or type(max_open_positions) is not int
            or max_open_positions <= 0
        ):
            raise ValueError("PAPER_PORTFOLIO_CONTRACT_INVALID")
        self._equity_usd = starting_equity
        self._exposure_limit_usd = exposure_limit
        self._max_open_positions = max_open_positions
        self._active: list[tuple[int, Decimal, Decimal, Decimal]] = []
        self._last_entry_ts_ms: int | None = None
        self._terminal_reason: str | None = None

    last_entry_ts_ms = property(lambda self: self._last_entry_ts_ms)  # derniere entree vue, admise ou non

    def admit(
        self,
        *,
        entry_ts_ms: object,
        exit_ts_ms: object,
        notional_usd: object,
        reserved_cost_usd: object,
        net_pnl_usd: object,
    ) -> dict[str, Any]:
        """Settle exits, then reserve entry notional plus its observable entry fee."""
        if self._terminal_reason is not None:
            return {"allowed": False, "reason": self._terminal_reason}
        if (
            type(entry_ts_ms) is not int
            or type(exit_ts_ms) is not int
            or entry_ts_ms <= 0
            or exit_ts_ms <= entry_ts_ms
        ):
            return {"allowed": False, "reason": "POSITION_TIMESTAMPS_UNMEASURABLE"}
        notional = decimal_value(notional_usd)
        reserved_cost = decimal_value(reserved_cost_usd)
        net_pnl = decimal_value(net_pnl_usd)
        if (
            notional is None
            or notional <= 0
            or reserved_cost is None
            or reserved_cost < 0
            or net_pnl is None
        ):
            return {"allowed": False, "reason": "POSITION_CAPITAL_UNMEASURABLE"}
        if self._last_entry_ts_ms is not None and entry_ts_ms < self._last_entry_ts_ms:
            return {"allowed": False, "reason": "NON_MONOTONIC_ENTRY_ORDER"}
        self._last_entry_ts_ms = entry_ts_ms

        still_open: list[tuple[int, Decimal, Decimal, Decimal]] = []
        for position_exit_ms, position_notional, position_reserve, position_net in self._active:
            if position_exit_ms <= entry_ts_ms:
                settled_equity = decimal_sum((self._equity_usd, position_net))
                if settled_equity is None:
                    self._terminal_reason = "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"
                    return {"allowed": False, "reason": self._terminal_reason}
                self._equity_usd = settled_equity
            else:
                still_open.append((position_exit_ms, position_notional, position_reserve, position_net))
        self._active = still_open

        active_notional = decimal_sum(notional for _, notional, _, _ in self._active)
        active_reserve = decimal_sum(reserve for _, _, reserve, _ in self._active)
        active_capital = (
            decimal_sum((active_notional, active_reserve))
            if active_notional is not None and active_reserve is not None
            else None
        )
        if active_notional is None or active_reserve is None or active_capital is None:
            self._terminal_reason = "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"
            return {"allowed": False, "reason": self._terminal_reason}
        effective_limit = min(self._exposure_limit_usd, self._equity_usd)
        if self._equity_usd <= 0:
            self._terminal_reason = "PAPER_ACCOUNT_INSOLVENT"
            return {"allowed": False, "reason": self._terminal_reason}
        if active_notional > effective_limit:
            self._terminal_reason = "OPEN_EXPOSURE_EXCEEDS_REMAINING_EQUITY"
            return {"allowed": False, "reason": self._terminal_reason}
        if active_capital > self._equity_usd:
            self._terminal_reason = "OPEN_COST_RESERVES_EXCEED_REMAINING_EQUITY"
            return {"allowed": False, "reason": self._terminal_reason}
        total_exposure = decimal_sum((active_notional, notional))
        if total_exposure is None:
            self._terminal_reason = "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"
            return {"allowed": False, "reason": self._terminal_reason}
        if total_exposure > effective_limit:
            return {
                "allowed": False,
                "reason": "PAPER_GROSS_EXPOSURE_REJECTED",
                "equity_usd": self._equity_usd,
                "active_notional_usd": active_notional,
                "available_notional_usd": decimal_difference(
                    min(self._equity_usd, self._exposure_limit_usd), active_notional
                ),
            }
        total_capital_required = decimal_sum(
            (active_capital, notional, reserved_cost)
        )
        if total_capital_required is None:
            self._terminal_reason = "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"
            return {"allowed": False, "reason": self._terminal_reason}
        if total_capital_required > self._equity_usd:
            return {
                "allowed": False,
                "reason": "PAPER_COST_RESERVE_REJECTED",
                "equity_usd": self._equity_usd,
                "active_notional_usd": active_notional,
                "active_cost_reserve_usd": active_reserve,
                "required_cost_reserve_usd": reserved_cost,
                "available_notional_usd": decimal_difference(
                    self._equity_usd, active_capital
                ),
            }
        if len(self._active) >= self._max_open_positions:
            return {"allowed": False, "reason": "PORTFOLIO_CAPACITY_REJECTED"}

        available_equity = decimal_difference(self._equity_usd, active_capital)
        available_gross = decimal_difference(self._exposure_limit_usd, active_notional)
        available_notional = (
            min(available_equity, available_gross)
            if available_equity is not None and available_gross is not None
            else None
        )
        if available_notional is None:
            self._terminal_reason = "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"
            return {"allowed": False, "reason": self._terminal_reason}
        self._active.append((exit_ts_ms, notional, reserved_cost, net_pnl))
        return {
            "allowed": True,
            "reason": "ADMITTED",
            "equity_usd": self._equity_usd,
            "active_notional_usd": active_notional,
            "active_cost_reserve_usd": active_reserve,
            "reserved_cost_usd": reserved_cost,
            "committed_capital_usd": total_capital_required,
            "available_notional_usd": available_notional,
            "total_exposure_usd": total_exposure,
        }

    def finalize(self) -> dict[str, Any]:
        """Settle the remaining event queue and detect losses that strand open risk."""
        if self._terminal_reason is not None:
            return {"valid": False, "reason": self._terminal_reason}
        while self._active:
            event_ms = min(exit_ms for exit_ms, _, _, _ in self._active)
            still_open: list[tuple[int, Decimal, Decimal, Decimal]] = []
            for exit_ms, notional, reserve, net_pnl in self._active:
                if exit_ms <= event_ms:
                    settled_equity = decimal_sum((self._equity_usd, net_pnl))
                    if settled_equity is None:
                        self._terminal_reason = "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"
                        return {"valid": False, "reason": self._terminal_reason}
                    self._equity_usd = settled_equity
                else:
                    still_open.append((exit_ms, notional, reserve, net_pnl))
            self._active = still_open
            if self._equity_usd <= 0:
                self._terminal_reason = "PAPER_ACCOUNT_INSOLVENT"
                return {"valid": False, "reason": self._terminal_reason}
            remaining_notional = decimal_sum(
                notional for _, notional, _, _ in self._active
            )
            remaining_reserve = decimal_sum(
                reserve for _, _, reserve, _ in self._active
            )
            remaining_capital = (
                decimal_sum((remaining_notional, remaining_reserve))
                if remaining_notional is not None and remaining_reserve is not None
                else None
            )
            if remaining_notional is None or remaining_reserve is None or remaining_capital is None:
                self._terminal_reason = "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE"
                return {"valid": False, "reason": self._terminal_reason}
            if remaining_notional > min(self._exposure_limit_usd, self._equity_usd):
                self._terminal_reason = "OPEN_EXPOSURE_EXCEEDS_REMAINING_EQUITY"
                return {"valid": False, "reason": self._terminal_reason}
            if remaining_capital > self._equity_usd:
                self._terminal_reason = "OPEN_COST_RESERVES_EXCEED_REMAINING_EQUITY"
                return {"valid": False, "reason": self._terminal_reason}
        return {
            "valid": True,
            "reason": "SETTLED",
            "ending_equity_usd": self._equity_usd,
        }


def replay_metaorders(
    metaorders: Iterable[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *, horizon_ms: int, start_ms: int | None = None, end_ms: int | None = None,
    direction_multiplier: int = 1, require_causal_observation: bool = False,
    economic_mode: EconomicRunMode | str = EconomicRunMode.EXPLORATORY,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    counters: dict[str, int] = {
        "metaorders_considered": 0, "completed_positions": 0, "portfolio_capacity_rejected": 0,
        "capital_margin_rejected": 0, "capital_accounting_unmeasurable": 0,
        "capital_finalization_rejected": 0, "capital_cost_reserve_rejected": 0,
    }
    portfolio = PaperPortfolioLedger(
        starting_equity_usd=STARTING_CAPITAL_USD,
        gross_exposure_limit_usd=MAX_GROSS_EXPOSURE_USD,
        max_open_positions=MAX_OPEN_POSITIONS,
    )
    trades: list[dict[str, Any]] = []
    seen: set[str] = set()
    candidates: list[tuple[int, dict[str, Any]]] = []
    for metaorder in sorted(metaorders, key=lambda row: int(row["signal_ts_ms"])):
        signal_ms = int(metaorder["signal_ts_ms"])
        if start_ms is not None and signal_ms < int(start_ms):
            continue
        if end_ms is not None and signal_ms > int(end_ms):
            continue
        counters["metaorders_considered"] += 1
        if require_causal_observation and metaorder.get("causal_forward_eligible") is not True:
            counters["NON_CAUSAL_FORWARD_SIGNAL"] = counters.get("NON_CAUSAL_FORWARD_SIGNAL", 0) + 1
            continue
        trade, reason = execute_metaorder(
            metaorder, liste_des_carnets(books_by_coin.get(str(metaorder["coin"]), [])),
            horizon_ms=int(horizon_ms), direction_multiplier=direction_multiplier,
            require_causal_books=require_causal_observation,
            economic_mode=economic_mode,
        )
        if trade is None:
            counters[reason] = counters.get(reason, 0) + 1
            continue
        candidates.append((signal_ms, trade))

    # Portfolio capital is consumed at the simulated fill, not at the leader signal.
    # Signals can arrive in order while their executable books become available in
    # another order (for example, across coins with different coverage gaps).
    def _entry_order_key(pair: tuple[int, dict[str, Any]]) -> tuple[int, int, int, str]:
        signal_ms, candidate = pair
        entry_ms = candidate.get("entry_ts_ms")
        if type(entry_ms) is int and entry_ms > 0:
            return 0, entry_ms, signal_ms, str(candidate.get("trade_id") or "")
        return 1, 0, signal_ms, str(candidate.get("trade_id") or "")

    candidates.sort(key=_entry_order_key)
    for _signal_ms, trade in candidates:
        trade_id = trade.get("trade_id")
        if not isinstance(trade_id, str) or not trade_id.strip():
            counters["capital_accounting_unmeasurable"] += 1
            continue
        if trade_id in seen:
            counters["DUPLICATE_TRADE_ID_REJECTED"] = counters.get("DUPLICATE_TRADE_ID_REJECTED", 0) + 1
            continue
        current_entry = trade.get("entry_ts_ms")
        current_exit = trade.get("exit_ts_ms")
        if (
            type(current_entry) is not int
            or type(current_exit) is not int
            or current_entry <= 0
            or current_exit <= current_entry
        ):
            counters["capital_accounting_unmeasurable"] += 1
            continue
        trade_notional_usd = decimal_value(trade.get("notional_usd"))
        reported_net_pnl_usd = decimal_value(trade.get("net_pnl_usd"))
        pnl_components = [
            decimal_value(trade.get("gross_pnl_usd")),
            *(
                decimal_value(trade.get(key))
                for key in (
                    "fees_usd", "spread_cost_usd", "slippage_cost_usd",
                    "latency_cost_usd",
                )
            ),
        ]
        if any(value is None for value in pnl_components):
            reconciled_net_pnl_usd = None
        else:
            gross, *costs = pnl_components
            reconciled_net_pnl_usd = decimal_sum(
                (gross, *(cost.copy_negate() for cost in costs))
            )
        pnl_discrepancy = (
            decimal_difference(reconciled_net_pnl_usd, reported_net_pnl_usd)
            if reconciled_net_pnl_usd is not None and reported_net_pnl_usd is not None
            else None
        )
        if (
            trade_notional_usd is None
            or trade_notional_usd <= 0
            or reconciled_net_pnl_usd is None
            or pnl_discrepancy is None
            or pnl_discrepancy.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE
            or any(value is not None and value < 0 for value in pnl_components[1:])
        ):
            counters["capital_accounting_unmeasurable"] += 1
            continue
        reserved_cost_usd = decimal_value(
            trade.get("entry_fee_reserve_usd_exact_decimal")
        )
        reported_reserve = decimal_value(trade.get("entry_fee_reserve_usd"))
        reserve_discrepancy = (
            decimal_difference(reserved_cost_usd, reported_reserve)
            if reserved_cost_usd is not None and reported_reserve is not None
            else None
        )
        if (
            reserved_cost_usd is None
            or reserved_cost_usd < 0
            or reported_reserve is None
            or reserve_discrepancy is None
            or reserve_discrepancy.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE
        ):
            counters["capital_accounting_unmeasurable"] += 1
            continue

        admission = portfolio.admit(
            entry_ts_ms=current_entry,
            exit_ts_ms=current_exit,
            notional_usd=trade_notional_usd,
            reserved_cost_usd=reserved_cost_usd,
            net_pnl_usd=reconciled_net_pnl_usd,
        )
        if admission.get("allowed") is not True:
            reason = str(admission.get("reason") or "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE")
            if reason == "PAPER_GROSS_EXPOSURE_REJECTED":
                counters["capital_margin_rejected"] += 1
            elif reason == "PAPER_COST_RESERVE_REJECTED":
                counters["capital_cost_reserve_rejected"] = (
                    counters.get("capital_cost_reserve_rejected", 0) + 1
                )
            elif reason == "PORTFOLIO_CAPACITY_REJECTED":
                counters["portfolio_capacity_rejected"] += 1
            else:
                counters["capital_accounting_unmeasurable"] += 1
            if reason in {
                "NON_MONOTONIC_ENTRY_ORDER",
                "OPEN_EXPOSURE_EXCEEDS_REMAINING_EQUITY",
                "OPEN_COST_RESERVES_EXCEED_REMAINING_EQUITY",
                "PAPER_ACCOUNT_INSOLVENT",
                "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE",
            }:
                for accepted_trade in trades:
                    accepted_trade["financeable_under_paper_policy"] = False
                break
            continue
        seen.add(trade["trade_id"])
        trade["financeable_under_paper_policy"] = True
        equity_before = admission["equity_usd"]
        active_before = admission["active_notional_usd"]
        available_before = admission["available_notional_usd"]
        trade["paper_equity_usd"] = float(equity_before)
        trade["settled_paper_equity_usd"] = float(equity_before)
        trade["active_notional_before_trade_usd"] = float(active_before)
        trade["active_notional_before_trade_usd_exact_decimal"] = format(
            admission["active_notional_usd"], "f"
        )
        trade["capital_available_for_notional_usd"] = float(available_before)
        trade["paper_cost_reserve_usd"] = float(admission["reserved_cost_usd"])
        trade["paper_cost_reserve_usd_exact_decimal"] = format(
            admission["reserved_cost_usd"], "f"
        )
        trade["active_cost_reserve_before_trade_usd"] = float(
            admission["active_cost_reserve_usd"]
        )
        trade["active_cost_reserve_before_trade_usd_exact_decimal"] = format(
            admission["active_cost_reserve_usd"], "f"
        )
        trade["paper_capital_committed_before_trade_usd"] = float(
            admission["committed_capital_usd"]
        )
        trade["paper_capital_committed_after_admission_usd"] = float(
            admission["committed_capital_usd"]
        )
        trade["paper_capital_committed_after_admission_usd_exact_decimal"] = format(
            admission["committed_capital_usd"], "f"
        )
        trades.append(trade)
        counters["completed_positions"] += 1
    finalization = portfolio.finalize()
    if finalization.get("valid") is not True:
        reason = str(finalization.get("reason") or "PAPER_CAPITAL_ACCOUNTING_UNMEASURABLE")
        counters["capital_finalization_rejected"] += 1
        counters["capital_accounting_unmeasurable"] += 1
        counters[f"capital_finalize_{reason.lower()}"] = (
            counters.get(f"capital_finalize_{reason.lower()}", 0) + 1
        )
        for accepted_trade in trades:
            accepted_trade["financeable_under_paper_policy"] = False
            accepted_trade["paper_portfolio_validation_reason"] = reason
    else:
        final_equity = finalization["ending_equity_usd"]
        final_equity_float = float_not_above(final_equity)
        if final_equity_float is None or not math.isfinite(final_equity_float):
            counters["capital_finalization_rejected"] += 1
            counters["capital_accounting_unmeasurable"] += 1
            for accepted_trade in trades:
                accepted_trade["financeable_under_paper_policy"] = False
                accepted_trade["paper_portfolio_validation_reason"] = (
                    "PAPER_FINAL_EQUITY_NOT_SERIALIZABLE"
                )
            return trades, counters
        for accepted_trade in trades:
            accepted_trade["paper_portfolio_final_equity_usd"] = final_equity_float
            accepted_trade["paper_portfolio_final_equity_usd_exact_decimal"] = format(
                final_equity, "f"
            )
    return trades, counters


def summarize(trades: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    rows = list(trades)
    ids = [str(row.get("trade_id") or "") for row in rows]
    duplicates = len(ids) - len(set(ids))
    if not rows:
        return {
            "positions_ouvertes": 0,
            "positions_fermees": 0,
            "sample_count": 0,
            "paper_capital_policy": {
                "equity_usd": float(STARTING_CAPITAL_USD),
                "max_gross_exposure_usd": float(MAX_GROSS_EXPOSURE_USD),
                "leverage": 1.0,
                "execution": "forbidden",
                "read_only": True,
            },
            "financeable_trade_count": 0,
            "non_financeable_trade_count": 0,
            "portfolio_financeability_ok": False,
            "paper_final_equity_usd": None,
            "paper_final_equity_usd_exact_decimal": None,
            "gross_pnl_usd": None,
            "fees_usd": None,
            "spread_cost_usd": None,
            "slippage_cost_usd": None,
            "latency_cost_usd": None,
            "net_pnl_usd": None,
            "net_pnl_usd_exact_decimal": None,
            "roi_pct": None,
            "max_drawdown_usd": None,
            "max_drawdown_usd_exact_decimal": None,
            "winning_trade_count": 0,
            "hit_rate": None,
            "profit_factor": None,
            "profit_factor_exact_decimal": None,
            "LIQUIDATABLE_NET": False,
            "duplicate_trade_ids": duplicates,
            "trade_ids_count": 0,
            "trade_ids_sha256": hashlib.sha256(b"").hexdigest(),
            "economic_reconciliation_ok": False,
        }
    fields = (
        "gross_pnl_usd",
        "fees_usd",
        "spread_cost_usd",
        "slippage_cost_usd",
        "latency_cost_usd",
        "net_pnl_usd",
    )
    totals = {key: decimal_sum(row[key] for row in rows) for key in fields}
    if any(value is None for value in totals.values()):
        raise ValueError("Copy-Vault summary contains invalid economic values")
    gross_total = totals["gross_pnl_usd"]
    fees_total = totals["fees_usd"]
    spread_total = totals["spread_cost_usd"]
    slippage_total = totals["slippage_cost_usd"]
    latency_total = totals["latency_cost_usd"]
    reported_net_total = totals["net_pnl_usd"]
    costs = (fees_total, spread_total, slippage_total, latency_total)
    recomputed_net_total = decimal_sum(
        (
            gross_total,
            fees_total.copy_negate(),
            spread_total.copy_negate(),
            slippage_total.copy_negate(),
            latency_total.copy_negate(),
        )
    )
    if recomputed_net_total is None:
        raise ValueError("Copy-Vault summary could not reconcile aggregate PnL")

    conservative_nets: list[Decimal] = []
    economic_reconciliation_ok = all(value >= 0 for value in costs)
    for row in rows:
        gross_value = decimal_value(row["gross_pnl_usd"])
        reported_net = decimal_value(row["net_pnl_usd"])
        cost_values = tuple(
            decimal_value(row[key])
            for key in ("fees_usd", "spread_cost_usd", "slippage_cost_usd", "latency_cost_usd")
        )
        if gross_value is None or reported_net is None or any(
            value is None for value in cost_values
        ):
            raise ValueError("Copy-Vault trade contains invalid economic values")
        recomputed_net = decimal_sum(
            (gross_value, *(value.copy_negate() for value in cost_values if value is not None))
        )
        if recomputed_net is None:
            raise ValueError("Copy-Vault trade could not reconcile net PnL")
        trade_discrepancy = decimal_difference(recomputed_net, reported_net)
        economic_reconciliation_ok = economic_reconciliation_ok and all(
            value >= 0 for value in cost_values
        ) and trade_discrepancy is not None and (
            trade_discrepancy.copy_abs() <= USD_RECONCILIATION_ABS_TOLERANCE
        )
        conservative_nets.append(min(recomputed_net, reported_net))
    net_total = decimal_sum(conservative_nets)
    if net_total is None:
        raise ValueError("Copy-Vault summary could not aggregate conservative PnL")
    total_discrepancy = decimal_difference(recomputed_net_total, reported_net_total)
    economic_reconciliation_ok = economic_reconciliation_ok and (
        total_discrepancy is not None
        and total_discrepancy.copy_abs() <= USD_RECONCILIATION_ABS_TOLERANCE
    )

    def _output_float(
        value: Decimal,
        *,
        round_down: bool = False,
        round_up: bool = False,
    ) -> float:
        if round_down and round_up:
            raise ValueError("Conflicting Copy-Vault conservative float directions")
        result = (
            float_not_above(value)
            if round_down
            else float_not_below(value)
            if round_up
            else float(value)
        )
        if result is None or not math.isfinite(result):
            raise ValueError("Copy-Vault summary aggregate is not a finite float")
        return result

    gross = _output_float(gross_total, round_down=True)
    fees = _output_float(fees_total, round_up=True)
    spread = _output_float(spread_total, round_up=True)
    slippage = _output_float(slippage_total, round_up=True)
    latency = _output_float(latency_total, round_up=True)
    net = _output_float(net_total, round_down=True)
    equity = peak = max_drawdown = Decimal(0)
    wins = 0
    positive_values: list[Decimal] = []
    negative_values: list[Decimal] = []
    paired_rows = sorted(
        zip(rows, conservative_nets, strict=True),
        key=lambda pair: int(pair[0]["exit_ts_ms"]),
    )
    for _row, pnl in paired_rows:
        next_equity = decimal_sum((equity, pnl))
        if next_equity is None:
            raise ValueError("Copy-Vault summary could not exactly aggregate equity")
        equity = next_equity
        peak = max(peak, equity)
        drawdown = decimal_difference(peak, equity)
        if drawdown is None:
            raise ValueError("Copy-Vault summary could not exactly aggregate drawdown")
        max_drawdown = max(max_drawdown, drawdown)
        if pnl > 0:
            wins += 1
            positive_values.append(pnl)
        elif pnl < 0:
            negative_values.append(pnl.copy_abs())
    gains = decimal_sum(positive_values) or Decimal(0)
    losses = decimal_sum(negative_values) or Decimal(0)
    with localcontext() as context:
        context.prec = 80
        context.rounding = ROUND_FLOOR
        roi = net_total / Decimal(str(STARTING_CAPITAL_USD)) * Decimal(100)
        profit_factor = gains / losses if losses > 0 else None
    def _has_financeability_receipt(row: Mapping[str, Any]) -> bool:
        if row.get("financeable_under_paper_policy") is not True:
            return False
        exact_final_equity = decimal_value(
            row.get("paper_portfolio_final_equity_usd_exact_decimal")
        )
        exact_cost_reserve = decimal_value(row.get("paper_cost_reserve_usd_exact_decimal"))
        exact_entry_fee_reserve = decimal_value(
            row.get("entry_fee_reserve_usd_exact_decimal")
        )
        exact_entry_fee_basis = decimal_value(
            row.get("entry_fee_reserve_basis_usd_exact_decimal")
        )
        entry_fee_rate_bps = decimal_value(row.get("entry_fee_reserve_rate_bps"))
        exact_active_notional = decimal_value(
            row.get("active_notional_before_trade_usd_exact_decimal")
        )
        exact_active_reserve = decimal_value(
            row.get("active_cost_reserve_before_trade_usd_exact_decimal")
        )
        exact_committed = decimal_value(
            row.get("paper_capital_committed_after_admission_usd_exact_decimal")
        )
        exact_equity_before = decimal_value(row.get("paper_equity_usd"))
        exact_notional = decimal_value(row.get("notional_usd"))
        float_final_equity = row.get("paper_portfolio_final_equity_usd")
        float_cost_reserve = row.get("paper_cost_reserve_usd")
        try:
            serialized_final_equity = float(float_final_equity)
            serialized_cost_reserve = float(float_cost_reserve)
        except (OverflowError, TypeError, ValueError):
            return False
        expected_committed = (
            decimal_sum((
                exact_active_notional,
                exact_active_reserve,
                exact_notional,
                exact_cost_reserve,
            ))
            if exact_active_notional is not None
            and exact_active_reserve is not None
            and exact_notional is not None
            and exact_cost_reserve is not None
            else None
        )
        committed_discrepancy = (
            decimal_difference(exact_committed, expected_committed)
            if exact_committed is not None and expected_committed is not None
            else None
        )
        expected_entry_fee_reserve = None
        if exact_entry_fee_basis is not None and entry_fee_rate_bps is not None:
            with localcontext() as context:
                context.prec = 80
                context.rounding = ROUND_CEILING
                expected_entry_fee_reserve = (
                    exact_entry_fee_basis * entry_fee_rate_bps / Decimal(10_000)
                )
        return bool(
            exact_final_equity is not None
            and exact_final_equity > 0
            and exact_cost_reserve is not None
            and exact_cost_reserve >= 0
            and exact_entry_fee_reserve is not None
            and exact_entry_fee_reserve == exact_cost_reserve
            and exact_entry_fee_basis is not None
            and exact_entry_fee_basis > 0
            and entry_fee_rate_bps is not None
            and entry_fee_rate_bps >= 0
            and row.get("entry_fee_reserve_formula_id")
            == "copy_vault.entry_fee_reserved_before_admission.v1"
            and expected_entry_fee_reserve is not None
            and expected_entry_fee_reserve == exact_entry_fee_reserve
            and exact_active_notional is not None
            and exact_active_notional >= 0
            and exact_active_reserve is not None
            and exact_active_reserve >= 0
            and exact_committed is not None
            and exact_equity_before is not None
            and exact_notional is not None
            and exact_notional > 0
            and expected_committed is not None
            and committed_discrepancy is not None
            and committed_discrepancy.copy_abs() <= USD_RECONCILIATION_ABS_TOLERANCE
            and exact_committed <= exact_equity_before
            and isinstance(float_final_equity, (int, float))
            and not isinstance(float_final_equity, bool)
            and math.isfinite(serialized_final_equity)
            and isinstance(float_cost_reserve, (int, float))
            and not isinstance(float_cost_reserve, bool)
            and math.isfinite(serialized_cost_reserve)
            and serialized_cost_reserve >= 0
        )

    financeable_count = sum(1 for row in rows if _has_financeability_receipt(row))
    non_financeable_count = len(rows) - financeable_count
    final_equities = [
        decimal_value(row.get("paper_portfolio_final_equity_usd_exact_decimal"))
        for row in rows
    ]
    final_equity_consistent = bool(final_equities) and all(
        value is not None and value == final_equities[0]
        for value in final_equities
    )
    expected_final_equity = decimal_sum(
        (Decimal(str(STARTING_CAPITAL_USD)), net_total)
    )
    final_equity_discrepancy = (
        decimal_difference(final_equities[0], expected_final_equity)
        if final_equity_consistent and expected_final_equity is not None
        else None
    )
    final_equity_reconciled = (
        final_equity_discrepancy is not None
        and final_equity_discrepancy.copy_abs() <= USD_RECONCILIATION_ABS_TOLERANCE
    )
    portfolio_financeability_ok = bool(
        rows
        and financeable_count == len(rows)
        and final_equity_consistent
        and final_equity_reconciled
    )
    reported_final_equity = final_equities[0] if final_equity_consistent else None
    serialized_final_equity = (
        float_not_above(reported_final_equity)
        if reported_final_equity is not None
        else None
    )
    return {
        "positions_ouvertes": len(rows), "positions_fermees": len(rows),
        "sample_count": len(rows),
        "paper_capital_policy": {
            "equity_usd": float(STARTING_CAPITAL_USD),
            "max_gross_exposure_usd": float(MAX_GROSS_EXPOSURE_USD),
            "leverage": 1.0,
            "execution": "forbidden",
            "read_only": True,
        },
        "financeable_trade_count": financeable_count,
        "non_financeable_trade_count": non_financeable_count,
        "portfolio_financeability_ok": portfolio_financeability_ok,
        "paper_final_equity_usd": serialized_final_equity,
        "paper_final_equity_usd_exact_decimal": (
            format(reported_final_equity, "f")
            if reported_final_equity is not None
            else None
        ),
        "gross_pnl_usd": gross, "fees_usd": fees,
        "spread_cost_usd": spread, "slippage_cost_usd": slippage,
        "latency_cost_usd": latency, "net_pnl_usd": net,
        "net_pnl_usd_exact_decimal": format(net_total, "f"),
        "roi_pct": _output_float(roi, round_down=True),
        "max_drawdown_usd": _output_float(max_drawdown, round_up=True),
        "max_drawdown_usd_exact_decimal": format(max_drawdown, "f"),
        "winning_trade_count": wins,
        "hit_rate": wins / len(rows) if rows else 0.0,
        "profit_factor": _output_float(profit_factor, round_down=True) if profit_factor is not None else None,
        "profit_factor_exact_decimal": (
            format(profit_factor, "f") if profit_factor is not None else None
        ),
        "LIQUIDATABLE_NET": bool(rows) and all(row.get("liquidatable_net") is True for row in rows),
        "duplicate_trade_ids": duplicates, "trade_ids_count": len(set(ids)),
        "trade_ids_sha256": hashlib.sha256("\n".join(sorted(set(ids))).encode("utf-8")).hexdigest(),
        "economic_reconciliation_ok": economic_reconciliation_ok,
    }


def temporal_bounds(
    metaorders: list[Mapping[str, Any]], *, purge_ms: int | None = None,
) -> dict[str, int | bool | None]:
    timestamps = sorted(int(row["signal_ts_ms"]) for row in metaorders)
    if len(timestamps) < 3:
        return {key: None for key in (
            "train_start_ms", "train_end_ms", "validation_start_ms", "validation_end_ms",
            "oos_start_ms", "oos_end_ms", "purge_ms",
        )}
    train_index = min(len(timestamps) - 2, max(0, int(len(timestamps) * TRAIN_FRACTION) - 1))
    validation_index = min(
        len(timestamps) - 1,
        max(train_index + 1, int(len(timestamps) * (TRAIN_FRACTION + VALIDATION_FRACTION)) - 1),
    )
    purge = max(HORIZONS_MS) if purge_ms is None else max(0, int(purge_ms))
    train_cut = timestamps[train_index]
    oos_cut = timestamps[validation_index]
    return {
        "train_start_ms": timestamps[0], "train_end_ms": train_cut - purge,
        "validation_start_ms": train_cut, "validation_end_ms": oos_cut - purge,
        "oos_start_ms": oos_cut, "oos_end_ms": timestamps[-1], "purge_ms": purge,
        "validation_empty_after_purge": oos_cut - purge < train_cut,
    }


def _temporal_purge_verified(bounds: Mapping[str, Any], *, horizon_ms: int) -> bool:
    """Return whether the frozen walk-forward bounds prove the required embargo."""

    keys = (
        "train_start_ms",
        "train_end_ms",
        "validation_start_ms",
        "validation_end_ms",
        "oos_start_ms",
        "oos_end_ms",
        "purge_ms",
    )
    values: dict[str, int] = {}
    for key in keys:
        value = bounds.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        values[key] = value
    required_purge_ms = COPY_DELAY_MS + horizon_ms + MAX_TARGET_LAG_MS
    return bool(
        values["purge_ms"] >= required_purge_ms
        and values["train_start_ms"] <= values["train_end_ms"]
        < values["validation_start_ms"] <= values["validation_end_ms"]
        < values["oos_start_ms"] <= values["oos_end_ms"]
    )


def calibrate_train_only(
    metaorders: list[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *, require_causal_observation: bool = False,
) -> dict[str, Any]:
    grid: list[dict[str, Any]] = []
    for horizon in HORIZONS_MS:
        purge_ms = COPY_DELAY_MS + int(horizon) + MAX_TARGET_LAG_MS
        bounds = temporal_bounds(metaorders, purge_ms=purge_ms)
        trades, diagnostics = replay_metaorders(
            metaorders, books_by_coin, horizon_ms=horizon,
            start_ms=bounds.get("train_start_ms"), end_ms=bounds.get("train_end_ms"),
            require_causal_observation=require_causal_observation,
        )
        summary = summarize(trades)
        profit_factor = summary.get("profit_factor")
        net_exact = decimal_value(summary.get("net_pnl_usd_exact_decimal"))
        profit_factor_exact = decimal_value(
            summary.get("profit_factor_exact_decimal")
        )
        closed_trade_count = summary.get("positions_fermees")
        winning_trade_count = summary.get("winning_trade_count")
        all_wins_without_loss_denominator = bool(
            isinstance(closed_trade_count, int)
            and not isinstance(closed_trade_count, bool)
            and isinstance(winning_trade_count, int)
            and not isinstance(winning_trade_count, bool)
            and closed_trade_count >= MIN_TRAIN_TRADES
            and winning_trade_count == closed_trade_count
            and net_exact is not None
            and net_exact > 0
            and profit_factor is None
        )
        economic_gate = bool(
            summary["positions_fermees"] >= MIN_TRAIN_TRADES
            and summary.get("portfolio_financeability_ok") is True
            and summary.get("LIQUIDATABLE_NET") is True
            and summary.get("economic_reconciliation_ok") is True
            and net_exact is not None
            and net_exact > 0
            and (all_wins_without_loss_denominator or (
                profit_factor_exact is not None
                and profit_factor_exact > Decimal(1)
            ))
        )
        grid.append({
            "horizon_ms": horizon, "bounds": bounds, "summary": summary,
            "diagnostics": diagnostics,
            "sample_eligible": summary["positions_fermees"] >= MIN_TRAIN_TRADES,
            "economic_gate": {
                "net_positive": net_exact is not None and net_exact > 0,
                "profit_factor_above_one": bool(
                    profit_factor_exact is not None
                    and profit_factor_exact > Decimal(1)
                ),
                "all_wins_without_loss_denominator": all_wins_without_loss_denominator,
                "liquidatable_net": summary.get("LIQUIDATABLE_NET") is True,
                "economic_reconciliation_ok": summary.get("economic_reconciliation_ok") is True,
                "portfolio_financeability_ok": summary.get("portfolio_financeability_ok") is True,
            },
            "eligible": economic_gate,
        })
    eligible = [row for row in grid if row["eligible"]]

    def exact_candidate_net(row: Mapping[str, Any]) -> Decimal:
        value = decimal_value(
            row["summary"].get("net_pnl_usd_exact_decimal")
        )
        if value is None:
            raise ValueError("Eligible Copy-Vault candidate has no exact net PnL")
        return value

    selected = max(
        eligible,
        key=lambda row: (
            exact_candidate_net(row),
            -int(row["horizon_ms"]),
        ),
        default=None,
    )
    selected_horizon = int(selected["horizon_ms"]) if selected else int(HORIZONS_MS[0])
    selected_bounds = dict(selected["bounds"]) if selected else dict(grid[0]["bounds"])
    has_sufficient_sample = any(row["sample_eligible"] for row in grid)
    return {
        "status": (
            "TRAIN_SELECTED" if selected else
            "KILL_TRAIN_NO_POSITIVE_RECONCILED_CANDIDATE" if has_sufficient_sample else
            "KILL_TRAIN_INSUFFICIENT_EXECUTABLE_EPISODES"
        ),
        "selection_eligible": selected is not None,
        "train_economic_gate": TRAIN_ECONOMIC_GATE_VERSION,
        "minimum_train_trades": MIN_TRAIN_TRADES,
        "selected_horizon_ms": selected_horizon,
        "bounds": selected_bounds, "grid": grid, "selection_scope": "TRAIN_ONLY",
        "causal_observation_required": bool(require_causal_observation),
    }


def evaluate_frozen(
    metaorders: list[Mapping[str, Any]],
    books_by_coin: Mapping[str, list[dict[str, Any]]],
    *,
    frozen_parameters: Mapping[str, Any],
    frozen_at_ms: int,
    evaluated_at_ms: int | None = None,
    economic_mode: EconomicRunMode | str = EconomicRunMode.EXPLORATORY,
) -> dict[str, Any]:
    contract = build_copy_vault_contract(
        mode=economic_mode,
        notional_usd=float(NOTIONAL_USD),
        copy_delay_ms=float(COPY_DELAY_MS),
        max_reference_lag_ms=float(MAX_REFERENCE_LAG_MS),
        max_target_lag_ms=float(MAX_TARGET_LAG_MS),
    )
    bounds = dict(frozen_parameters.get("walk_forward_bounds") or {})
    certifiable_mode = is_certifiable_mode(economic_mode)
    selected_horizon = frozen_parameters.get("selected_horizon_ms")
    if certifiable_mode and (
        isinstance(selected_horizon, bool)
        or not isinstance(selected_horizon, int)
        or selected_horizon not in HORIZONS_MS
    ):
        raise EconomicConfigError(
            "horizon certifiable absent ou hors du protocole gele",
            field="selected_horizon_ms",
        )
    horizon = int(selected_horizon or HORIZONS_MS[0])
    causal_all_segments = frozen_parameters.get("causal_observation_required_all_segments") is True
    if certifiable_mode and not causal_all_segments:
        raise EconomicConfigError(
            "la causalite observee est obligatoire sur tous les segments certifiables",
            field="causal_observation_required_all_segments",
        )
    purge_verified = _temporal_purge_verified(bounds, horizon_ms=horizon)
    proof_policy = str(frozen_parameters.get("post_freeze_proof_policy") or "")
    proof_window = None
    if proof_policy == POST_FREEZE_PROOF_POLICY:
        day_ms = 86_400_000
        evaluated_at = int(time.time() * 1000) if evaluated_at_ms is None else int(evaluated_at_ms)
        proof_start = ((int(frozen_at_ms) // day_ms) + 1) * day_ms
        completed_cutoff = (evaluated_at // day_ms) * day_ms
        complete_days = max(0, (completed_cutoff - proof_start) // day_ms)
        oos_end = min(proof_start + day_ms, completed_cutoff) - 1
        forward_start = proof_start + day_ms
        forward_end = completed_cutoff - 1
        segments = {
            "train": (bounds.get("train_start_ms"), bounds.get("train_end_ms")),
            "validation": (bounds.get("validation_start_ms"), bounds.get("validation_end_ms")),
            "oos": (proof_start, oos_end),
            "forward": (forward_start, forward_end),
        }
        proof_window = {
            "policy": proof_policy,
            "frozen_at_ms": int(frozen_at_ms),
            "evaluated_at_ms": evaluated_at,
            "proof_start_ms": proof_start,
            "completed_cutoff_exclusive_ms": completed_cutoff,
            "complete_days_available": complete_days,
            "oos_day_start_ms": proof_start,
            "oos_day_end_ms": oos_end,
            "forward_start_ms": forward_start,
            "forward_end_ms": forward_end,
        }
    else:
        segments = {
            "train": (bounds.get("train_start_ms"), bounds.get("train_end_ms")),
            "validation": (bounds.get("validation_start_ms"), bounds.get("validation_end_ms")),
            "oos": (bounds.get("oos_start_ms"), bounds.get("oos_end_ms")),
            "forward": (max(int(frozen_at_ms) + 1, int(bounds.get("oos_end_ms") or 0) + 1), None),
        }
    result: dict[str, Any] = {
        "horizon_ms": horizon,
        "bounds": bounds,
        "segments": {},
        "trades": {},
        "economic_contract": contract.receipt(),
        "assumption_snapshot_hash": contract.registry.snapshot_hash(),
        "causal_observation_required_all_segments": causal_all_segments,
        "temporal_purge_verified": purge_verified,
    }
    if proof_window is not None:
        result["proof_window"] = proof_window
    all_trades: list[dict[str, Any]] = []
    for name, (start_ms, end_ms) in segments.items():
        trades, diagnostics = replay_metaorders(
            metaorders, books_by_coin, horizon_ms=horizon, start_ms=start_ms, end_ms=end_ms,
            require_causal_observation=causal_all_segments or name == "forward",
            economic_mode=economic_mode,
        )
        result["segments"][name] = {"summary": summarize(trades), "diagnostics": diagnostics}
        result["trades"][name] = trades
        all_trades.extend(trades)
    result["combined_summary"] = summarize(all_trades)
    oos_start_ms, oos_end_ms = segments["oos"]
    inverted, inverted_diag = replay_metaorders(
        metaorders, books_by_coin, horizon_ms=horizon,
        start_ms=oos_start_ms, end_ms=oos_end_ms,
        direction_multiplier=-1, require_causal_observation=causal_all_segments,
        economic_mode=economic_mode,
    )
    result["placebo_inverted_oos"] = {
        "summary": summarize(inverted), "diagnostics": inverted_diag,
    }
    return result


__all__ = [
    "causal_book_receipt",
    "CHECKPOINT_COLLECTOR_PROTOCOL", "COPY_DELAY_MS", "HORIZONS_MS", "MAX_OPEN_POSITIONS",
    "MAX_TARGET_LAG_MS", "METAORDER_GAP_MS", "NOTIONAL_USD", "SCHEMA_VERSION",
    "calibrate_train_only", "canonical_metaorder_id", "classify_live_entry_action",
    "cluster_metaorders", "evaluate_frozen", "execute_metaorder", "expected_open_direction",
    "load_observed_books", "PROTOCOL_NAME", "protocol_signature", "replay_metaorders", "select_causal_protocol_inputs",
    "select_observed_continuations", "summarize", "temporal_bounds", "temporal_evidence",
]
