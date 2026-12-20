"""Causal observed-book selection and single-metaorder paper execution."""

from __future__ import annotations

from hl_observer.backtesting.copy_vault_executable import (
    COPY_DELAY_MS,
    MAX_REFERENCE_LAG_MS,
    MAX_TARGET_LAG_MS,
    NOTIONAL_USD,
    ROUND_CEILING,
    Any,
    CostComponentReceipt,
    Decimal,
    EconomicConfigError,
    EconomicRunMode,
    Mapping,
    ZeroCostReason,
    _book_side,
    _first_at_or_after,
    _last_at_or_before,
    _strict_positive_timestamp,
    _walk_base_quantity,
    _walk_quote_notional,
    build_copy_vault_contract,
    champs_de_portage,
    decimal_value,
    float_not_below,
    hashlib,
    index_des_carnets,
    is_certifiable_mode,
    json,
    localcontext,
    math,
    porte_de_funding,
    validate_l2_book_sides,
)


def causal_book_receipt(
    *, book_ts_ms: object, visible_ts_ms: object,
    decision_ts_ms: object, source_reception_ts_ms: object,
) -> dict[str, Any]:
    """Refuse a book that could not have been visible before the decision."""

    values = (book_ts_ms, visible_ts_ms, decision_ts_ms, source_reception_ts_ms)
    if any(type(value) is not int or value <= 0 for value in values):
        return {"allowed": False, "status": "UNMEASURABLE", "reason": "TIMESTAMP_INCOMPLETE"}
    allowed = bool(book_ts_ms <= source_reception_ts_ms <= visible_ts_ms <= decision_ts_ms)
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
    # Un raccord exploratoire conserve l'identité native sous ce champ. La
    # chaîne calculée ne prouve aucune continuité entre deux sockets.
    connection_ids = [row.get("connection_id_observee", row.get("connection_id")) for row in rows]
    if require_proven_identity and any(
        isinstance(value, str) and value.startswith("chaine:") for value in connection_ids
    ):
        return "L2_CONNECTION_IDENTITY_INCOMPLETE"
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



def _refus_horloge_carnet(row: Mapping[str, Any], *, role: str, signal_ms: int,
                           preuve_requise: bool) -> str | None:
    ts = _strict_positive_timestamp(row.get("ts_ms"))
    if ts is None:
        return "INVALID_OBSERVED_BOOK"
    if "received_at_ms" not in row:
        return f"MISSING_{role}_RECEIVE_TIME" if preuve_requise else None
    reception = _strict_positive_timestamp(row.get("received_at_ms"))
    horloge_marche = _strict_positive_timestamp(row.get("exchange_ts_ms", ts))
    if reception is None or horloge_marche is None or horloge_marche > reception:
        return f"INVALID_{role}_RECEIVE_TIME"
    if role == "REFERENCE":
        if not ts <= reception <= signal_ms:
            return "REFERENCE_NOT_AVAILABLE_AT_SIGNAL"
    elif ts != reception:
        # L'horloge de la sélection, du funding et du registre doit être celle de l'arrivée.
        # Réécrire seulement l'heure de clôture laisserait les autres contrôles incohérents.
        return f"{role}_BOOK_NOT_AT_RECEIVE_TIME"
    return None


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
    trio = (reference, entry, exit_book)
    if is_certifiable_mode(economic_mode) and any(
        "connection_id_observee" in row or str(row.get("connection_id") or "").startswith("chaine:")
        for row in trio
    ):
        return None, "L2_DERIVED_CONNECTION_NOT_CERTIFIABLE"
    # Le mode de preuve impose les observations causales même si un appelant
    # omet le drapeau utilisé pour les explorations.
    preuve_requise = is_certifiable_mode(economic_mode)
    coin = metaorder.get("coin")
    if preuve_requise and (not isinstance(coin, str) or not coin):
        return None, "OBSERVED_BOOK_MARKET_IDENTITY_INCOMPLETE"
    for role, row in zip(("REFERENCE", "ENTRY", "EXIT"), trio, strict=True):
        book_coin = row.get("coin")
        if preuve_requise and (not isinstance(book_coin, str) or not book_coin):
            return None, "OBSERVED_BOOK_MARKET_IDENTITY_INCOMPLETE"
        if coin and book_coin is not None and book_coin != coin:
            return None, "OBSERVED_BOOK_MARKET_MISMATCH"
        if refus := _refus_horloge_carnet(row, role=role, signal_ms=signal_ms,
                                         preuve_requise=preuve_requise):
            return None, refus
    causal_books = all(row.get("causal_observation") is True for row in trio)
    reception_prouvee = all(_strict_positive_timestamp(row.get("received_at_ms")) is not None
                            for row in trio)
    if (require_causal_books or preuve_requise) and not causal_books:
        return None, "NON_CAUSAL_FORWARD_BOOK"
    epoch_rejection = _observed_book_epoch_rejection(
        (reference, entry, exit_book),
        require_proven_identity=(
            (require_causal_books or preuve_requise)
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
    # `capacity_usd` summarizes only the best level. Keep it as the executable
    # bound when L2 is absent; when exact entry/exit levels exist, let the
    # quantity walks below prove full depth and price impact instead.
    if not exact_l2_observed and min(
        float(entry["capacity_usd"]), float(exit_book["capacity_usd"])
    ) < float(notional_usd):
        return None, "OBSERVED_TOP_CAPACITY_TOO_LOW"
    if is_certifiable_mode(economic_mode) and not exact_l2_observed:
        return None, "MISSING_EXACT_L2_LEVELS"
    entry_executable_quote_depth = None
    entry_executable_quote_depth_float = None
    exit_executable_base_depth = None
    exit_executable_base_depth_float = None
    if exact_l2_observed:
        with localcontext() as context:
            context.prec = 80
            entry_executable_quote_depth = Decimal(0)
            exit_executable_base_depth = Decimal(0)
            for price, size in entry_levels:
                price_decimal = decimal_value(price)
                size_decimal = decimal_value(size)
                if (
                    price_decimal is None
                    or size_decimal is None
                    or price_decimal <= 0
                    or size_decimal <= 0
                ):
                    return None, "L2_DEPTH_CAPACITY_UNMEASURABLE"
                entry_executable_quote_depth += price_decimal * size_decimal
            for _price, size in exit_levels:
                size_decimal = decimal_value(size)
                if size_decimal is None or size_decimal <= 0:
                    return None, "L2_DEPTH_CAPACITY_UNMEASURABLE"
                exit_executable_base_depth += size_decimal
        entry_executable_quote_depth_float = float_not_below(
            entry_executable_quote_depth
        )
        exit_executable_base_depth_float = float_not_below(
            exit_executable_base_depth
        )
        if (
            entry_executable_quote_depth_float is None
            or exit_executable_base_depth_float is None
            or not math.isfinite(entry_executable_quote_depth_float)
            or not math.isfinite(exit_executable_base_depth_float)
        ):
            return None, "L2_DEPTH_CAPACITY_UNMEASURABLE"
        entry_fill = _walk_quote_notional(entry_levels, float(notional_usd))
        if entry_fill is None:
            if float(entry["capacity_usd"]) < float(notional_usd):
                return None, "OBSERVED_TOP_CAPACITY_TOO_LOW"
            return None, "INSUFFICIENT_OBSERVED_ENTRY_DEPTH"
        entry_exec, quantity = entry_fill
        walked_exit = _walk_base_quantity(exit_levels, quantity)
        if walked_exit is None:
            if float(exit_book["capacity_usd"]) < float(notional_usd):
                return None, "OBSERVED_TOP_CAPACITY_TOO_LOW"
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
        "source_decision_ts_ms": signal_ms,
        "signal_time_basis": metaorder.get("signal_time_basis"),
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
        "causal_forward_eligible": (
            metaorder.get("causal_forward_eligible") is True and causal_books and reception_prouvee
        ),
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
        "entry_executable_quote_depth_usd": entry_executable_quote_depth_float,
        "entry_executable_quote_depth_exact_decimal": (
            format(entry_executable_quote_depth, "f")
            if entry_executable_quote_depth is not None
            else None
        ),
        "exit_executable_base_depth": exit_executable_base_depth_float,
        "exit_executable_base_depth_exact_decimal": (
            format(exit_executable_base_depth, "f")
            if exit_executable_base_depth is not None
            else None
        ),
        "gross_pnl_usd": gross_pnl,
        "entry_execution_style": "TAKER",
        "exit_execution_style": "TAKER",
        "execution_pricing_policy": (
            "OBSERVED_OPPOSITE_BOOK_LEVELS_VWAP" if exact_l2_observed else "OBSERVED_OPPOSITE_TOP_ONLY"
        ),
        "execution_fee_rate_bps": rate_bps,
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
