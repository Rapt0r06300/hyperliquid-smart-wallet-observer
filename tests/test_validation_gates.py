"""Contrat des gates de validation unifiées (paper-only, verdict de recherche)."""

from __future__ import annotations

from hl_observer.backtesting.validation_gates import (
    dataset_cutoff_gate,
    out_of_sample_gate,
    profit_factor,
    profit_factor_gate,
    regime_robustness_gate,
    run_validation_gates,
)


def _gate(report, name):
    return next(g for g in report["gates"] if g["gate"] == name)


def _strict_inputs(pnls=None):
    default_values = [1.5, -0.8] * 14 + [1.5, -0.8, 1.5, -0.8] * 20
    values = list(pnls if pnls is not None else default_values)
    day_ms = 86_400_000
    trades = []
    events = []
    dataset_rows = []
    train_ids = []
    oos_ids = []
    for index, pnl in enumerate(values):
        trade_id = f"trade-{index}"
        event_id = f"observation-{index}"
        timestamp = (
            1_000 + index
            if index < 28
            else ((index - 28) // 4 + 1) * day_ms + 1_000 + index
        )
        trade = {
            "trade_id": trade_id,
            "decision_ts_ms": timestamp,
            "net_pnl_usdc": pnl,
            "regime": "up" if index % 4 in {0, 1} else "down",
            "causal_event_ids": [event_id],
        }
        trades.append(trade)
        events.append(
            {
                "event_id": event_id,
                "trade_id": trade_id,
                "decision_ts_ms": timestamp,
                "data_ts_ms": timestamp - 1,
            }
        )
        dataset_rows.append({"published_at_ms": timestamp})
        (train_ids if index < 28 else oos_ids).append(trade_id)
    split_plan = {
        "train_trade_ids": train_ids,
        "oos_trade_ids": oos_ids,
        "freeze_ts_ms": day_ms - 1,
        "complete_oos_day_starts_ms": [day * day_ms for day in range(1, 21)],
        "oos_control_identity": "NO_TRADE_CONTROL",
        "oos_control_daily_net_pnl_usd": [0.1] * 20,
        "oos_trial_count": 432,
    }
    return trades, events, dataset_rows, split_plan


def test_robust_strategy_is_deploy_candidate():
    trades, events, dataset, split = _strict_inputs()
    r = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
        min_trades=30,
    )
    assert r["verdict"] == "DEPLOY_CANDIDATE"
    assert _gate(r, "profit_factor")["passed"] and _gate(r, "out_of_sample")["passed"]
    assert _gate(r, "regime_robustness")["passed"] and _gate(r, "monte_carlo_dd")["passed"]
    assert r["real_execution"] is False


def test_net_negative_rejected_by_profit_factor():
    trades = [1.0, -2.0] * 20            # PF 0.5 -> rejet
    r = run_validation_gates(trades, min_trades=30)
    assert r["verdict"] == "REJECT" and _gate(r, "profit_factor")["passed"] is False


def test_in_sample_only_rejected_by_oos():
    trades = [2.0] * 28 + [-1.0] * 12    # gagnant in-sample, perdant sur les 30% derniers
    r = run_validation_gates(trades, min_trades=30)
    assert _gate(r, "out_of_sample")["skipped"] is True
    assert r["verdict"] == "UNMEASURABLE"


def test_one_lucky_slice_rejected_by_regime():
    # tout le profit dans la 1re tranche, le reste plat/négatif -> pas robuste
    trades = [6.0] * 10 + [-0.05] * 30
    g = regime_robustness_gate(trades, [float(t) for t in trades])
    assert g["passed"] is False and g["top_slice_share"] > 0.7


def test_too_few_trades_rejected_by_sample_size():
    r = run_validation_gates([1.0, -0.5] * 5, min_trades=30)   # 10 trades
    assert _gate(r, "sample_size")["passed"] is False and r["verdict"] == "REJECT"


def test_profit_factor_helpers():
    assert profit_factor([2, -1, 2, -1]) == 2.0
    assert profit_factor([1, 2, 3]) == float("inf")            # aucune perte
    assert profit_factor([-1, -2]) == 0.0                       # aucun gain


def test_oos_gate_reports_both_windows():
    g = out_of_sample_gate([1.0] * 10)
    assert "pf_in_sample" in g and "pf_out_sample" in g and g["n_test"] == 3


def test_lookahead_skipped_without_events():
    r = run_validation_gates([1.5, -0.8] * 20)
    lk = _gate(r, "lookahead")
    assert lk.get("skipped") is True and lk["passed"] is False
    assert r["verdict"] == "UNMEASURABLE"


def test_lookahead_rejects_future_data_event():
    events = [{"decision_ts_ms": 1_000, "data_ts_ms": 1_001}]
    r = run_validation_gates([1.5, -0.8] * 20, events=events)
    lk = _gate(r, "lookahead")
    assert lk["passed"] is False
    assert lk["violation_count"] == 1
    assert r["verdict"] == "REJECT"
    assert r["real_execution"] is False


def test_dataset_cutoff_gate_rejects_post_cutoff_publication():
    assert dataset_cutoff_gate(
        [{"published_at_ms": 1_000}, {"published_at_ms": 2_000}],
        cutoff_ms=1_500,
    )["passed"] is False
    good = dataset_cutoff_gate(
        [{"published_at_ms": 1_000}, {"published_at_ms": 1_500}],
        cutoff_ms=1_500,
    )
    assert good["passed"] is True and good["post_cutoff_count"] == 0


def test_dataset_cutoff_gate_is_fail_closed_for_missing_timestamp():
    result = dataset_cutoff_gate([{"published_at_ms": None}], cutoff_ms=1_500)
    assert result["passed"] is False
    assert result["reason"] == "INVALID_DATASET_TIMESTAMP"


def test_one_causal_pair_cannot_cover_every_evaluated_trade():
    trades, events, dataset, split = _strict_inputs()
    report = run_validation_gates(
        trades,
        events=events[:1],
        dataset_rows=dataset,
        evaluation_cutoff_ms=20_000,
        split_plan=split,
    )
    causal = _gate(report, "lookahead")
    assert causal["passed"] is False
    assert causal["missing_trade_count"] == len(trades) - 1
    assert report["verdict"] == "REJECT"


def test_causal_evidence_requires_exact_unique_trade_and_event_identities():
    trades, events, dataset, split = _strict_inputs()
    duplicate = [*events[:-1], events[0]]
    report = run_validation_gates(
        trades,
        events=duplicate,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
    )
    causal = _gate(report, "lookahead")
    assert causal["passed"] is False
    assert causal["duplicate_event_count"] == 1
    assert causal["missing_trade_count"] == 1


def test_missing_frozen_split_is_unmeasurable_and_never_uses_row_order():
    trades, events, dataset, _split = _strict_inputs()
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
    )
    oos = _gate(report, "out_of_sample")
    assert oos["passed"] is False and oos["skipped"] is True
    assert report["verdict"] == "UNMEASURABLE"


def test_frozen_split_is_invariant_to_trade_row_order():
    trades, events, dataset, split = _strict_inputs()
    first = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
    )
    second = run_validation_gates(
        list(reversed(trades)),
        events=list(reversed(events)),
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
    )
    a = _gate(first, "out_of_sample")
    b = _gate(second, "out_of_sample")
    assert a["oos_trade_ids"] == b["oos_trade_ids"]
    assert a["net_oos"] == b["net_oos"]
    assert a["pf_out_sample"] == b["pf_out_sample"]


def test_frozen_split_rejects_trade_assigned_to_wrong_time_window():
    trades, events, dataset, split = _strict_inputs()
    split["oos_trade_ids"][0] = split["train_trade_ids"][0]
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
    )
    assert _gate(report, "out_of_sample")["passed"] is False
    assert report["verdict"] == "REJECT"


def test_flat_oos_is_not_a_positive_edge():
    values = [1.5, -0.8] * 14 + [1.0, -1.0] * 6
    trades, events, dataset, split = _strict_inputs(values)
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=20_000,
        split_plan=split,
    )
    oos = _gate(report, "out_of_sample")
    assert oos["net_oos"] == 0.0
    assert oos["passed"] is False
    assert oos["reason"] == "NON_POSITIVE_OOS_NET"


def test_profit_factor_without_losses_is_explicit_and_never_passes():
    gate = profit_factor_gate([1.0] * 40)
    assert gate["passed"] is False
    assert gate["status"] == "NO_LOSSES"
    assert gate["pf"] is None


def test_conflicting_net_pnl_aliases_fail_integrity_and_regime_reconciliation():
    rows = [
        {"net_pnl_usdc": 1.0, "net_pnl_usd": -1.0, "regime": "up"},
        {"net_pnl_usdc": 1.0, "net_pnl_usd": 1.0, "regime": "down"},
    ]
    report = run_validation_gates(rows, min_trades=1)
    integrity = _gate(report, "economic_integrity")
    regimes = _gate(report, "regime_robustness")
    assert integrity["passed"] is False
    assert integrity["invalid_rows"] == 1
    assert regimes["net_reconciles"] is False


def test_unknown_regime_rows_do_not_count_as_regime_diversity():
    rows = [
        {"net_pnl_usdc": 1.0, "regime": "up"}
        for _ in range(20)
    ] + [{"net_pnl_usdc": 10.0} for _ in range(20)]
    gate = regime_robustness_gate(rows, [1.0] * 20 + [10.0] * 20)
    assert gate["slices"] == 1
    assert gate["profitable_slices"] == 1
    assert gate["unlabeled_trade_count"] == 20
    assert gate["passed"] is False


def test_positive_oos_net_with_uncertain_daily_lcb_is_not_a_candidate():
    values = [1.5, -0.8] * 14
    for day in range(20):
        values.extend((10.0, 0.0, 0.0, 0.0) if day % 2 == 0 else (-9.0, 0.0, 0.0, 0.0))
    trades, events, dataset, split = _strict_inputs(values)
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
        min_trades=30,
    )
    oos = _gate(report, "out_of_sample")
    assert oos["net_oos"] == 10.0
    assert oos["oos_daily_lcb_usd"] <= 0.0
    assert oos["skipped"] is True
    assert oos["reason"] == "POSITIVE_OOS_EDGE_UNCERTAIN"
    assert report["verdict"] != "DEPLOY_CANDIDATE"


def test_positive_oos_requires_complete_days_and_paired_control():
    trades, events, dataset, split = _strict_inputs()
    del split["oos_control_daily_net_pnl_usd"]
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
        min_trades=30,
    )
    oos = _gate(report, "out_of_sample")
    assert oos["passed"] is False
    assert oos["skipped"] is True
    assert oos["reason"] == "COMPLETE_OOS_DAYS_OR_PAIRED_CONTROL_MISSING"
    assert report["verdict"] == "UNMEASURABLE"


def test_positive_oos_must_outperform_paired_control_with_positive_lcb():
    trades, events, dataset, split = _strict_inputs()
    split["oos_control_daily_net_pnl_usd"] = [2.0] * 20
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
        min_trades=30,
    )
    oos = _gate(report, "out_of_sample")
    assert oos["passed"] is False
    assert oos["paired_control_daily_lcb_usd"] < 0.0
    assert oos["reason"] == "POSITIVE_OOS_EDGE_UNCERTAIN"


def test_frozen_split_requires_ordered_complete_days_inside_evaluation_cutoff():
    trades, events, dataset, split = _strict_inputs()
    split["complete_oos_day_starts_ms"] = list(
        reversed(split["complete_oos_day_starts_ms"])
    )
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=21 * 86_400_000,
        split_plan=split,
    )
    oos = _gate(report, "out_of_sample")
    assert oos["passed"] is False and oos["skipped"] is True

    trades, events, dataset, split = _strict_inputs()
    report = run_validation_gates(
        trades,
        events=events,
        dataset_rows=dataset,
        evaluation_cutoff_ms=20 * 86_400_000,
        split_plan=split,
    )
    oos = _gate(report, "out_of_sample")
    assert oos["passed"] is False and oos["skipped"] is True
