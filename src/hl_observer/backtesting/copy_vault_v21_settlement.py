"""Frozen Copy-Vault segment evaluation and portfolio settlement."""

from __future__ import annotations

import bisect

from hl_observer.backtesting import copy_vault_v21_frozen as _core
from hl_observer.backtesting.copy_vault_v21_frozen import (
    FROZEN_COPY_DELAY_MS,
    FROZEN_MAX_REFERENCE_LAG_MS,
    FROZEN_MAX_TARGET_LAG_MS,
    MAX_GROSS_EXPOSURE_USD,
    NO_PROFIT_CEILING_USD,
    PAPER_EQUITY_USD,
    PAPER_LEVERAGE,
    UTC_DAY_MS,
    Any,
    Mapping,
    Sequence,
    _attach_funding_net,
    _causal_realized_move_frac,
    _first_action,
    _first_fill_notional_usd,
    _funding_receipt,
    _mean_daily,
    cv,
    defaultdict,
    liste_des_carnets,
    math,
    parameter_hash,
    summarize_complete_utc_days,
)
from hl_observer.collection.forward_poll_fills import is_local_forward_source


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
    starting_equity_usd = (
        float(capital_scenario_usd)
        if capital_scenario_usd is not None
        else float(PAPER_EQUITY_USD)
    )
    scenario_params = dict(params)
    profit_ceiling_active = (
        float(params["daily_profit_lock_usd"]) < NO_PROFIT_CEILING_USD
    )
    scenario_params["core_notional_usd"] = float(params["core_notional_usd"]) * sizing_scale
    scenario_params["probe_notional_usd"] = float(params["probe_notional_usd"]) * sizing_scale
    scenario_params["daily_profit_lock_usd"] = float(params["daily_profit_lock_usd"]) * sizing_scale
    raw_vol_target = scenario_params.get("vol_target_move_frac")
    vol_target_value: float | None = None
    if raw_vol_target is not None:
        if isinstance(raw_vol_target, bool):
            raise ValueError("COPY_V21_VOL_TARGET_INVALID")
        try:
            vol_target_value = float(raw_vol_target)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("COPY_V21_VOL_TARGET_INVALID") from exc
        if not math.isfinite(vol_target_value) or vol_target_value < 0.0:
            raise ValueError("COPY_V21_VOL_TARGET_INVALID")
    raw_daily_loss_cap = params.get("daily_loss_cap_usd")
    if raw_daily_loss_cap is not None:
        if isinstance(raw_daily_loss_cap, bool):
            raise ValueError("COPY_V21_DAILY_LOSS_CAP_INVALID")
        try:
            daily_loss_cap = float(raw_daily_loss_cap)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("COPY_V21_DAILY_LOSS_CAP_INVALID") from exc
        if not math.isfinite(daily_loss_cap) or daily_loss_cap <= 0.0:
            raise ValueError("COPY_V21_DAILY_LOSS_CAP_INVALID")
        scaled_daily_loss_cap = daily_loss_cap * sizing_scale
        if (
            not math.isfinite(scaled_daily_loss_cap)
            or scaled_daily_loss_cap <= 0.0
            or scaled_daily_loss_cap > starting_equity_usd
        ):
            raise ValueError("COPY_V21_DAILY_LOSS_CAP_OUTSIDE_EQUITY")
        scenario_params["daily_loss_cap_usd"] = scaled_daily_loss_cap
    else:
        # L'absence/None est la seule désactivation autorisée par le contrat.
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

    def realized_net_at(timestamp_ms: int, utc_day: int):
        """Exact execution net already closed by an observable UTC decision time."""
        values = []
        for prior_trade in trades:
            exit_ts_ms = prior_trade.get("exit_ts_ms")
            if type(exit_ts_ms) is not int or exit_ts_ms <= 0:
                return None
            if exit_ts_ms <= timestamp_ms and exit_ts_ms // UTC_DAY_MS == utc_day:
                net = cv.decimal_value(prior_trade.get("net_pnl_usd"))
                if net is None:
                    return None
                values.append(net)
        return cv.decimal_sum(values)

    def execute_with_pre_horizon_risk_seed(
        metaorder: Mapping[str, Any],
        books: list[dict[str, Any]],
        *,
        direction_multiplier: int,
        notional_usd: float,
    ) -> tuple[dict[str, Any] | None, str, bool, str | None]:
        """Recover a real early stop/target when only the fixed fallback is absent.

        The provisional close is never counted as a trade. It only supplies the
        already validated entry state to `_apply_risk_exit`; settlement accepts
        it only when that routine reconstructs an executable stop/target close.
        """
        common_execution = {
            "direction_multiplier": direction_multiplier,
            "copy_delay_ms": execution_delay_ms,
            "max_reference_lag_ms": int(max_reference_lag_ms),
            "max_target_lag_ms": FROZEN_MAX_TARGET_LAG_MS,
            "notional_usd": notional_usd,
            "fee_bps": fee_bps,
            "require_causal_books": True,
        }
        trade, reason = cv.execute_metaorder(
            metaorder,
            books,
            horizon_ms=int(scenario_params["horizon_ms"]),
            **common_execution,
        )
        if trade is not None or reason != "STALE_OR_MISSING_EXIT_BOOK":
            return trade, reason, False, None
        fixed_horizon_refusal = reason

        # Only the unambiguous missing fixed-horizon exit is recoverable here.
        # Invalid provenance, discontinuity, funding, or execution failures keep
        # their original fail-closed result.
        source_index = cv.index_des_carnets(books)
        continuous, continuity_refusal = source_index.continus()
        if continuity_refusal is not None:
            return None, continuity_refusal, False, fixed_horizon_refusal
        continuous_index = cv.index_des_carnets(continuous)
        timestamps = continuous_index.horodatages_exacts()
        if timestamps is None:
            return None, "INVALID_OBSERVED_BOOK", False, fixed_horizon_refusal
        signal_ts_ms = int(metaorder["signal_ts_ms"])
        reference, _ = cv._last_at_or_before(
            continuous,
            signal_ts_ms,
            int(max_reference_lag_ms),
            continuous_index,
        )
        if reference is None:
            return None, "STALE_OR_MISSING_REFERENCE_BOOK", False, fixed_horizon_refusal
        entry, _ = cv._first_at_or_after(
            continuous,
            signal_ts_ms + int(execution_delay_ms),
            FROZEN_MAX_TARGET_LAG_MS,
            continuous_index,
        )
        if entry is None:
            return None, "STALE_OR_MISSING_ENTRY_BOOK", False, fixed_horizon_refusal

        entry_ts_ms = int(entry["ts_ms"])
        horizon_end_ms = entry_ts_ms + int(scenario_params["horizon_ms"])
        start = bisect.bisect_right(timestamps, entry_ts_ms)
        stop = bisect.bisect_left(timestamps, horizon_end_ms)
        last_refusal = "NO_OBSERVED_PRE_HORIZON_EXIT_BOOK"
        for index in range(stop - 1, start - 1, -1):
            candidate_ts_ms = timestamps[index]
            if candidate_ts_ms <= entry_ts_ms:
                continue
            provisional, provisional_reason = cv.execute_metaorder(
                metaorder,
                books,
                horizon_ms=candidate_ts_ms - entry_ts_ms,
                **common_execution,
            )
            if provisional is not None:
                provisional["pre_horizon_risk_exit_seed"] = True
                provisional["configured_horizon_ms"] = int(
                    scenario_params["horizon_ms"]
                )
                return (
                    provisional,
                    "PRE_HORIZON_RISK_EXIT_SEED",
                    True,
                    fixed_horizon_refusal,
                )
            last_refusal = provisional_reason
            # Candidate failures can be specific to that exit book. Keep looking
            # backward; the executor revalidates the same causal entry each time.
        return None, last_refusal, False, fixed_horizon_refusal

    for metaorder in sorted(
        candidates,
        key=lambda row: (int(row["signal_ts_ms"]), str(row["metaorder_id"])),
    ):
        signal_ms = int(metaorder["signal_ts_ms"])
        day = signal_ms // UTC_DAY_MS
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
        realized_today_exact = realized_net_at(signal_ms, day)
        if realized_today_exact is None:
            audit["DAILY_PNL_UNMEASURABLE_REJECTED"] += 1
            continue
        realized_today = float(realized_today_exact)
        if not math.isfinite(realized_today):
            audit["DAILY_PNL_UNMEASURABLE_REJECTED"] += 1
            continue
        # Le plafond est contrôlé au signal puis à l'entrée simulée : une perte
        # qui se réalise pendant le délai de copie doit aussi bloquer l'entrée.
        loss_cap_value = scenario_params["daily_loss_cap_usd"]
        loss_cap_decimal = (
            cv.decimal_value(loss_cap_value)
            if loss_cap_value is not None
            else None
        )
        if loss_cap_value is not None and (
            loss_cap_decimal is None
            or realized_today_exact <= loss_cap_decimal.copy_negate()
        ):
            audit["DAILY_LOSS_CAP_REJECTED"] += 1
            continue
        profit_lock_decimal = cv.decimal_value(
            scenario_params["daily_profit_lock_usd"]
        )
        locked = profit_ceiling_active and (
            profit_lock_decimal is not None
            and realized_today_exact >= profit_lock_decimal
        )
        notional_usd = (
            float(scenario_params["probe_notional_usd"])
            if locked
            else float(scenario_params["core_notional_usd"])
        )
        # Expose la decision de sizing, y compris les cas ou la regle ne peut
        # pas s'appliquer. Une valeur inconnue n'est jamais presentee comme une
        # mesure nulle ; les compteurs distinguent signaux traites et admis.
        vol_target_base_notional_usd = notional_usd
        vol_target_realized: float | None = None
        vol_target_scale = 1.0
        if vol_target_value is None or vol_target_value == 0.0:
            vol_target_state = "DISABLED"
        else:
            vol_target_realized = _causal_realized_move_frac(
                books_by_coin.get(str(metaorder["coin"]), []), signal_ms
            )
            if vol_target_realized is None:
                vol_target_state = "INSUFFICIENT_OBSERVATIONS"
            elif (
                not math.isfinite(vol_target_realized)
                or vol_target_realized < 0.0
            ):
                audit["VOL_TARGET_INVALID_OBSERVATION_REJECTED"] += 1
                continue
            elif vol_target_realized == 0.0:
                vol_target_state = "MEASURED_ZERO"
            else:
                vol_target_scale = max(
                    0.5, min(1.5, vol_target_value / vol_target_realized)
                )
                notional_usd *= vol_target_scale
                vol_target_state = "APPLIED"
        audit[f"VOL_TARGET_SIZING_{vol_target_state}"] += 1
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
        (
            actual,
            actual_reason,
            actual_pre_horizon_seed,
            actual_horizon_refusal,
        ) = execute_with_pre_horizon_risk_seed(
            metaorder,
            books,
            direction_multiplier=1,
            notional_usd=notional_usd,
        )
        (
            placebo,
            placebo_reason,
            placebo_pre_horizon_seed,
            placebo_horizon_refusal,
        ) = execute_with_pre_horizon_risk_seed(
            metaorder,
            books,
            direction_multiplier=-1,
            notional_usd=notional_usd,
        )
        if actual_pre_horizon_seed:
            audit["ACTUAL_PRE_HORIZON_RISK_SEED_USED"] += 1
        elif actual_horizon_refusal is not None:
            audit["ACTUAL_FIXED_HORIZON_EXIT_UNAVAILABLE"] += 1
            if actual is None:
                audit[f"ACTUAL_PROVENANCE_REFUSAL_{actual_horizon_refusal}"] += 1
                audit[f"ACTUAL_PRE_HORIZON_SEED_REFUSAL_{actual_reason}"] += 1
        if placebo_pre_horizon_seed:
            audit["PLACEBO_PRE_HORIZON_RISK_SEED_USED"] += 1
        elif placebo_horizon_refusal is not None:
            audit["PLACEBO_FIXED_HORIZON_EXIT_UNAVAILABLE"] += 1
            if placebo is None:
                audit[f"PLACEBO_PROVENANCE_REFUSAL_{placebo_horizon_refusal}"] += 1
                audit[f"PLACEBO_PRE_HORIZON_SEED_REFUSAL_{placebo_reason}"] += 1
        if actual is None or placebo is None:
            if actual is None and actual_horizon_refusal is None:
                audit[f"ACTUAL_PROVENANCE_REFUSAL_{actual_reason}"] += 1
            if placebo is None and placebo_horizon_refusal is None:
                audit[f"PLACEBO_PROVENANCE_REFUSAL_{placebo_reason}"] += 1
            audit["INCOMPLETE_EPISODE_REJECTED"] += 1
            continue

        actual, actual_trigger = _core._apply_risk_exit(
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
        placebo, placebo_trigger = _core._apply_risk_exit(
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
        actual_early_close_valid = not actual_pre_horizon_seed or actual_trigger in {
            "EXECUTABLE_NET_STOP",
            "EXECUTABLE_NET_TAKE_PROFIT",
        }
        placebo_early_close_valid = not placebo_pre_horizon_seed or placebo_trigger in {
            "EXECUTABLE_NET_STOP",
            "EXECUTABLE_NET_TAKE_PROFIT",
        }
        if not actual_early_close_valid:
            audit[f"ACTUAL_PRE_HORIZON_CLOSE_UNRESOLVED_{actual_trigger}"] += 1
        if not placebo_early_close_valid:
            audit[f"PLACEBO_PRE_HORIZON_CLOSE_UNRESOLVED_{placebo_trigger}"] += 1
        if not actual_early_close_valid or not placebo_early_close_valid:
            # A valid side is retained only as diagnostic evidence; an incomplete
            # counterfactual pair never enters PnL or the portfolio ledger.
            audit["PAIRED_PRE_HORIZON_EPISODE_REJECTED"] += 1
            audit["INCOMPLETE_EPISODE_REJECTED"] += 1
            continue
        common = {
            "mechanism": "copy_v21_entry_capacity_daily_lock",
            "walk_forward_segment": segment,
            "signal_action": _first_action(metaorder),
            "first_fill_leader_notional_usd": _first_fill_notional_usd(metaorder),
            "signed_reference_depth_imbalance": float(metaorder["signed_reference_depth_imbalance"]),
            "reference_two_sided_capacity_usd": float(metaorder["reference_two_sided_capacity_usd"]),
            "sizing_state": sizing_state,
            "vol_target_sizing_state": vol_target_state,
            "vol_target_target_move_frac": vol_target_value,
            "vol_target_realized_move_frac": vol_target_realized,
            "vol_target_scale": vol_target_scale,
            "vol_target_base_notional_usd": vol_target_base_notional_usd,
            "vol_target_requested_notional_usd": notional_usd,
            "realized_daily_pnl_at_signal_usd": realized_today,
            "realized_daily_pnl_at_signal_exact_decimal": format(
                realized_today_exact, "f"
            ),
            "realized_daily_pnl_before_entry_usd": None,
            "daily_profit_lock_usd": float(scenario_params["daily_profit_lock_usd"]),
            "daily_profit_lock_active": profit_ceiling_active,
            "placebo_risk_exit_trigger": placebo_trigger,
            "actual_pre_horizon_risk_seed_used": actual_pre_horizon_seed,
            "placebo_pre_horizon_risk_seed_used": placebo_pre_horizon_seed,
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
        entry_utc_day = entry_ms // UTC_DAY_MS
        realized_at_entry_exact = realized_net_at(entry_ms, entry_utc_day)
        realized_at_entry = None
        if realized_at_entry_exact is not None:
            realized_at_entry = float(realized_at_entry_exact)
            if not math.isfinite(realized_at_entry):
                realized_at_entry = None
        if loss_cap_value is not None:
            if (
                loss_cap_decimal is None
                or realized_at_entry_exact is None
                or realized_at_entry is None
            ):
                audit["DAILY_LOSS_CAP_ENTRY_RECHECK_UNMEASURABLE_REJECTED"] += 1
                continue
            if realized_at_entry_exact <= loss_cap_decimal.copy_negate():
                audit["DAILY_LOSS_CAP_ENTRY_RECHECK_REJECTED"] += 1
                continue
        common["realized_daily_pnl_before_entry_usd"] = realized_at_entry
        common["realized_daily_pnl_before_entry_exact_decimal"] = (
            format(realized_at_entry_exact, "f")
            if realized_at_entry_exact is not None
            else None
        )
        common["daily_loss_cap_rechecked_at_entry"] = loss_cap_value is not None
        common["daily_loss_cap_entry_utc_day_start_ms"] = (
            entry_utc_day * UTC_DAY_MS
        )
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
        actual_admitted_notional = cv.decimal_value(actual.get("notional_usd"))
        if actual_admitted_notional is None or actual_admitted_notional <= 0:
            audit["VOL_TARGET_ADMITTED_SIZE_UNMEASURABLE"] += 1
            return [], [], dict(audit)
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
        trades.append({
            **actual,
            **common,
            "vol_target_admitted_notional_usd": float(actual_admitted_notional),
            "risk_exit_trigger": actual_trigger,
        })
        placebo_notional = cv.decimal_value(placebo.get("notional_usd"))
        placebos.append({
            **placebo,
            **common,
            "vol_target_counterfactual_notional_usd": (
                float(placebo_notional)
                if placebo_notional is not None and placebo_notional > 0
                else None
            ),
            "risk_exit_trigger": placebo_trigger,
        })
        vault_day[vault_key] += 1
        coin_day[coin_key] += 1
        audit["ADMITTED_CLOSED_POSITION"] += 1
        audit[f"VOL_TARGET_ADMITTED_{vol_target_state}"] += 1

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
    # Une date postérieure au gel peut aussi provenir d'un téléchargement.
    # Ne jamais la présenter comme une observation locale faite en direct.
    forward_source_rejections = 0
    segment_metaorders = metaorders
    if segment == "forward":
        segment_metaorders = []
        for row in metaorders:
            signal_ms = _core._strict_positive_int(row.get("signal_ts_ms"))
            if signal_ms is not None and signal_ms >= start_ms and (
                end_ms is None or signal_ms <= end_ms
            ) and not (
                row.get("causal_forward_eligible") is True
                and is_local_forward_source(row.get("signal_source"))
                and row.get("signal_time_basis") == "LOCAL_RECEIPT"
            ):
                forward_source_rejections += 1
                continue
            segment_metaorders.append(row)
    candidates, candidate_audit = _core._segment_candidates(
        segment_metaorders,
        books_by_coin,
        start_ms=start_ms,
        end_ms=end_ms,
        minimum_leader_fill_notional_usd=float(params["minimum_leader_fill_notional_usd"]),
        signed_depth_imbalance_minimum=float(params["signed_depth_imbalance_minimum"]),
        max_reference_lag_ms=_reference_lag_ms,
        prepared_cache=prepared_cache,
    )
    trades, placebos, replay_audit = _core._settle(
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
    assessment = _core.assess_train_variant(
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
    if forward_source_rejections:
        reasons.append("FORWARD_NON_LOCAL_SOURCE_PRESENT")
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
        "forward_source_rejections": forward_source_rejections,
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
