from __future__ import annotations

import copy
import json
from decimal import Decimal

import pytest

from hl_observer.backtesting import copy_vault_v21_frozen as V21
from hl_observer.backtesting.copy_vault_protocol import (
    MAX_GROSS_EXPOSURE_USD,
    PAPER_EQUITY_USD,
)
from hl_observer.simulation.economic_freeze_registry import parameter_hash


def _pnl_receipt(net_pnl_usd: float) -> dict[str, float | str]:
    return {
        "gross_pnl_usd": net_pnl_usd,
        "fees_usd": 0.0,
        "spread_cost_usd": 0.0,
        "slippage_cost_usd": 0.0,
        "latency_cost_usd": 0.0,
        "entry_fee_reserve_usd": 0.0,
        "net_pnl_usd": net_pnl_usd,
        "entry_fee_reserve_usd_exact_decimal": "0",
        "entry_fee_reserve_basis_usd": 1.0,
        "entry_fee_reserve_basis_usd_exact_decimal": "1",
        "entry_fee_reserve_rate_bps": 0.0,
        "entry_fee_reserve_formula_id": "copy_vault.entry_fee_reserved_before_admission.v1",
    }


def _freeze() -> dict:
    params = {
        "protocol": V21.PROTOCOL,
        "training_selection_eligible": True,
        "paper_read_only": True,
        "real_execution": False,
        "minimum_leader_fill_notional_usd": 100.0,
        "signed_depth_imbalance_minimum": 0.0,
        "core_notional_usd": MAX_GROSS_EXPOSURE_USD * 0.6,
        "probe_notional_usd": MAX_GROSS_EXPOSURE_USD * 0.3,
        "daily_profit_lock_usd": 4.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
        "horizon_ms": 3_600_000,
        "vault_daily_limit": 1,
        "coin_daily_limit": 1,
        "max_open_positions": 10,
        "bonferroni_trial_count": 432,
        "bounds": {
            "train_start_ms": 100,
            "train_end_ms": 900,
            "validation_start_ms": 1_000,
            "validation_end_ms": 2_000,
            "oos_start_ms": 3_000,
            "oos_end_ms": 4_000,
        },
    }
    return {
        "freeze": {
            "schema_version": "hypersmart.economic_parameter_freeze.v1",
            "campaign_id": "frozen",
            "family": "copy_vault",
            "frozen_at_ms": 5_000,
            "selected_before_final_evaluation": True,
            "parameters": params,
            "parameters_sha256": parameter_hash(params),
            "dataset_provenance": {},
        }
    }


def _segment(name: str, eligible: bool) -> dict:
    return {
        "segment": name,
        "status": "PASS" if eligible else "FAIL",
        "eligible": eligible,
        "heldout_evaluated": True,
        "retuned_on_heldout": False,
        "paper_read_only": True,
        "real_execution": False,
        "calendar_day_statistics": {"status": "MEASURABLE", "calendar_day_count": 1},
        "trades": [],
        "carry_pnl_usd": 0.0,
        "funding_receipt": {
            "status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
            "carry_pnl_usd": 0.0,
            "trade_count": 0,
            "settlement_crossing_count": 0,
        },
    }


def test_frozen_replay_neutralizes_legacy_profit_ceiling_without_rewriting_freeze(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freeze = _freeze()
    frozen_parameters = copy.deepcopy(freeze["freeze"]["parameters"])
    observed: dict[str, object] = {}

    monkeypatch.setattr(V21, "_segment_candidates", lambda *args, **kwargs: ([], {}))

    def settle(_candidates, _books, *, params, **_kwargs):
        observed.update(params)
        return [], [], {}

    monkeypatch.setattr(V21, "_settle", settle)
    monkeypatch.setattr(
        V21,
        "assess_train_variant",
        lambda *_args, **_kwargs: {
            "reasons": [],
            "statistics": {"daily_net_pnl_usd": []},
        },
    )

    result = V21.evaluate_frozen_v21_segment(
        [], {}, freeze, segment="train"
    )

    assert observed["daily_profit_lock_usd"] == V21.NO_PROFIT_CEILING_USD
    assert result["daily_profit_ceiling_policy"] == "NEUTRALIZED_AT_EVALUATION_V1"
    assert result["frozen_daily_profit_lock_usd"] == 4.0
    assert result["effective_daily_profit_lock_base_usd"] == V21.NO_PROFIT_CEILING_USD
    effective_parameters = copy.deepcopy(frozen_parameters)
    effective_parameters["daily_profit_lock_usd"] = V21.NO_PROFIT_CEILING_USD
    assert result["effective_parameters_sha256"] == parameter_hash(effective_parameters)
    assert freeze["freeze"]["parameters"] == frozen_parameters
    assert freeze["freeze"]["parameters_sha256"] == parameter_hash(frozen_parameters)


def test_reference_depth_uses_only_the_latest_book_received_by_signal_time() -> None:
    books = [
        {
            "ts_ms": 990,
            "causal_observation": True,
            "bids5": [[100.0, 2.0]],
            "asks5": [[101.0, 1.0]],
        },
        {
            "ts_ms": 1_001,
            "causal_observation": True,
            "bids5": [[100.0, 1.0]],
            "asks5": [[101.0, 2.0]],
        },
    ]

    candidates, audit = V21._segment_candidates(
        [
            {
                "signal_ts_ms": 1_000,
                "direction": 1,
                "coin": "BTC",
                "member_events": [{"action": "ADD", "taille_usd": 150.0}],
            }
        ],
        {"BTC": books},
        start_ms=900,
        end_ms=1_200,
        minimum_leader_fill_notional_usd=100.0,
        signed_depth_imbalance_minimum=-1.0,
    )

    assert len(candidates) == 1
    assert candidates[0]["signed_reference_depth_imbalance"] == pytest.approx(99.0 / 301.0)
    assert candidates[0]["reference_two_sided_capacity_usd"] == pytest.approx(101.0)
    assert audit["FIXED_POLICY_CANDIDATE"] == 1


def test_reference_depth_is_unmeasurable_without_a_pre_signal_book() -> None:
    future_only = [
        {
            "ts_ms": 1_001,
            "causal_observation": True,
            "bids5": [[100.0, 2.0]],
            "asks5": [[101.0, 1.0]],
        }
    ]

    candidates, audit = V21._segment_candidates(
        [
            {
                "signal_ts_ms": 1_000,
                "direction": 1,
                "coin": "BTC",
                "member_events": [{"action": "ADD", "taille_usd": 150.0}],
            }
        ],
        {"BTC": future_only},
        start_ms=900,
        end_ms=1_200,
        minimum_leader_fill_notional_usd=100.0,
        signed_depth_imbalance_minimum=-1.0,
    )

    assert candidates == []
    assert audit["REFERENCE_DEPTH_FEATURE_UNMEASURABLE"] == 1


def test_reference_depth_rejects_stale_or_noncausal_books() -> None:
    stale = {
        "ts_ms": 100_000,
        "causal_observation": True,
        "bids5": [[100.0, 2.0]],
        "asks5": [[101.0, 1.0]],
    }
    historical = {
        **stale,
        "ts_ms": 130_001,
        "causal_observation": False,
    }

    assert V21._reference_depth_features(
        {"signal_ts_ms": 130_002, "direction": 1}, [stale]
    ) is None
    assert V21._reference_depth_features(
        {"signal_ts_ms": 130_002, "direction": 1}, [historical]
    ) is None


@pytest.mark.parametrize(
    "metaorder,book",
    [
        ({"signal_ts_ms": 1_000.5, "direction": 1}, {"ts_ms": 1_000}),
        ({"signal_ts_ms": True, "direction": 1}, {"ts_ms": 1_000}),
        ({"signal_ts_ms": 1_000, "direction": True}, {"ts_ms": 1_000}),
        ({"signal_ts_ms": 1_000, "direction": 1}, {"ts_ms": "1000"}),
    ],
)
def test_reference_depth_refuse_horloges_et_direction_coercees(metaorder, book) -> None:
    row = {
        **book,
        "causal_observation": True,
        "bids5": [[100.0, 2.0]],
        "asks5": [[101.0, 1.0]],
    }
    assert V21._reference_depth_features(metaorder, [row]) is None


@pytest.mark.parametrize(
    "bids,asks",
    [
        ([[99.0, 1.0], [100.0, 1.0]], [[101.0, 1.0]]),
        ([[100.0, 1.0], [100.0, 1.0]], [[101.0, 1.0]]),
        ([[100.0, 1.0]], [[101.0, 1.0], [100.0, 1.0]]),
    ],
)
def test_reference_depth_refuse_un_l2_desordonne_ou_duplique(bids, asks) -> None:
    row = {
        "ts_ms": 1_000,
        "causal_observation": True,
        "bid": 100.0,
        "ask": 101.0,
        "bids5": bids,
        "asks5": asks,
    }

    assert V21._reference_depth_features(
        {"signal_ts_ms": 1_000, "direction": 1}, [row]
    ) is None


@pytest.mark.parametrize(
    "book",
    [
        {
            "ts_ms": 1_000, "causal_observation": True,
            "bids5": [[100.0, float("nan")]], "asks5": [[101.0, 1.0]],
        },
        {
            "ts_ms": 1_000, "causal_observation": True,
            "bids5": [[100.0, 1.0]], "asks5": [[float("inf"), 1.0]],
        },
        {
            "ts_ms": 1_000, "causal_observation": True,
            "bids5": [[100.0, -1.0]], "asks5": [[101.0, 1.0]],
        },
    ],
)
def test_reference_depth_refuse_les_niveaux_non_economiques(book) -> None:
    assert V21._reference_depth_features(
        {"signal_ts_ms": 1_000, "direction": 1}, [book]
    ) is None


@pytest.mark.parametrize("notional", [None, True, float("nan"), float("inf"), -1.0])
def test_segment_refuse_un_premier_fill_non_mesurable(notional) -> None:
    candidates, audit = V21._segment_candidates(
        [{
            "signal_ts_ms": 1_000,
            "direction": 1,
            "coin": "BTC",
            "member_events": [{"action": "ADD", "taille_usd": notional}],
        }],
        {"BTC": [{
            "ts_ms": 1_000,
            "causal_observation": True,
            "bids5": [[100.0, 2.0]],
            "asks5": [[101.0, 1.0]],
        }]},
        start_ms=900,
        end_ms=1_200,
        minimum_leader_fill_notional_usd=100.0,
        signed_depth_imbalance_minimum=-1.0,
    )

    assert candidates == []
    assert audit["LEADER_FILL_NOTIONAL_UNMEASURABLE"] == 1


def test_frozen_v21_opens_heldouts_sequentially(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake(*_args, segment: str, **_kwargs):
        calls.append(segment)
        return _segment(segment, segment == "validation")

    monkeypatch.setattr(V21, "_evaluate_segment", fake)
    report = V21.evaluate_frozen_v21([], {}, _freeze())

    assert calls == ["validation", "oos"]
    assert report["validation"]["eligible"] is True
    assert report["oos"]["eligible"] is False
    assert report["forward"]["status"] == "BLOCKED_BY_OOS"
    assert report["forward"]["heldout_evaluated"] is False
    assert report["objective_status"] == "UNMEASURABLE"
    assert report["oos"]["carry_pnl_usd"] == 0.0
    assert report["forward"]["carry_pnl_usd"] is None
    assert (
        report["oos"]["funding_receipt"]["status"]
        == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
    )
    assert report["forward"]["funding_receipt"]["status"] == "NOT_EVALUATED"
    assert report["carry_pnl_usd"] is None
    assert report["funding_receipt"]["status"] == "NOT_EVALUATED"
    assert report["paper_read_only"] is True
    assert report["real_execution"] is False

    exported = json.loads(json.dumps(report, allow_nan=False))
    assert exported["carry_pnl_usd"] is None
    assert exported["funding_receipt"]["carry_pnl_usd"] is None
    assert exported["forward"]["funding_receipt"]["status"] == "NOT_EVALUATED"


def test_segment_calendar_coverage_rejects_malformed_day_entries() -> None:
    params = _freeze()["freeze"]["parameters"]
    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=2 * 86_400_000,
        params=params,
        complete_utc_day_starts_ms=[0, 86_400_000, "malformed"],
    )

    assert result["calendar_day_statistics"]["status"] == "UNMEASURABLE"
    assert (
        result["calendar_day_statistics"]["reason"]
        == "INVALID_COMPLETE_UTC_DAY_COVERAGE"
    )
    assert result["carry_pnl_usd"] == 0.0
    assert result["eligible"] is False
    assert "CALENDAR_PNL_UNMEASURABLE" in result["reasons"]
    assert result["funding_receipt"]["status"] == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
    assert result["funding_receipt"]["reason"] == "NO_EXECUTED_POSITIONS"


def test_funding_zero_requires_explicit_complete_utc_day_coverage() -> None:
    params = _freeze()["freeze"]["parameters"]
    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=2 * 86_400_000 - 1,
        params=params,
    )

    assert result["calendar_day_statistics"]["status"] == "UNMEASURABLE"
    assert result["funding_receipt"]["status"] == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
    assert result["carry_pnl_usd"] == 0.0
    assert result["eligible"] is False
    assert "CALENDAR_PNL_UNMEASURABLE" in result["reasons"]


def test_forward_refuse_les_sources_externes_meme_marquees_live() -> None:
    params = _freeze()["freeze"]["parameters"]
    result = V21._evaluate_segment(
        [{"signal_ts_ms": 1_000, "signal_source": "TELECHARGE_RECU_EXTERNE",
          "signal_time_basis": "LOCAL_RECEIPT", "causal_forward_eligible": True}],
        {}, segment="forward", start_ms=900, end_ms=None, params=params,
    )
    assert result["forward_source_rejections"] == 1
    assert result["eligible"] is False
    assert "FORWARD_NON_LOCAL_SOURCE_PRESENT" in result["reasons"]


def test_complete_coverage_proves_zero_funding_when_no_positions_execute() -> None:
    params = _freeze()["freeze"]["parameters"]
    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=2 * 86_400_000 - 1,
        params=params,
        complete_utc_day_starts_ms=[0, 86_400_000],
    )

    assert result["calendar_day_statistics"]["status"] == "MEASURABLE"
    assert result["funding_receipt"]["status"] == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
    assert result["carry_pnl_usd"] == 0.0


def test_short_executed_position_proves_zero_without_crossing_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    day = 86_400_000
    trade = {
        "entry_ts_ms": 1_000,
        "exit_ts_ms": 2_000,
        "notional_usd": 50.0,
        "paper_equity_usd": PAPER_EQUITY_USD,
        "paper_cost_reserve_usd": 0.0,
        "paper_cost_reserve_usd_exact_decimal": "0",
        "entry_fee_reserve_usd": 0.0,
        "entry_fee_reserve_usd_exact_decimal": "0",
        "entry_fee_reserve_basis_usd": 1.0,
        "entry_fee_reserve_basis_usd_exact_decimal": "1",
        "entry_fee_reserve_rate_bps": 0.0,
        "entry_fee_reserve_formula_id": "copy_vault.entry_fee_reserved_before_admission.v1",
        "active_notional_before_trade_usd_exact_decimal": "0",
        "active_cost_reserve_before_trade_usd": 0.0,
        "active_cost_reserve_before_trade_usd_exact_decimal": "0",
        "paper_capital_committed_after_admission_usd_exact_decimal": "50",
        "net_pnl_usd": 1.0,
        "financeable_under_paper_policy": True,
        "paper_portfolio_final_equity_usd": PAPER_EQUITY_USD + 1.0,
        "paper_portfolio_final_equity_usd_exact_decimal": str(PAPER_EQUITY_USD + 1.0),
    }
    monkeypatch.setattr(V21, "_segment_candidates", lambda *_args, **_kwargs: ([], {}))
    monkeypatch.setattr(V21, "_settle", lambda *_args, **_kwargs: ([trade], [], {}))
    monkeypatch.setattr(
        V21,
        "assess_train_variant",
        lambda *_args, **_kwargs: {
            "statistics": {"daily_net_pnl_usd": [1.0]},
            "reasons": [],
        },
    )

    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=day - 1,
        params=_freeze()["freeze"]["parameters"],
        complete_utc_day_starts_ms=[0],
    )

    assert result["eligible"] is True
    assert result["funding_receipt"]["status"] == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
    assert result["funding_receipt"]["trade_count"] == 1
    assert result["funding_receipt"]["settlement_crossing_count"] == 0
    assert result["carry_pnl_usd"] == 0.0


def test_segment_uses_funding_adjusted_net_for_real_and_placebo_scores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    day = 86_400_000
    actual = {
        "trade_id": "actual-1",
        "vault": "0xA",
        "coin": "BTC",
        "direction": 1,
        "entry_ts_ms": 3_000_000,
        "exit_ts_ms": 8_000_000,
        "notional_usd": 100.0,
        "gross_pnl_usd": 0.11,
        "fees_usd": 0.10,
        "spread_cost_usd": 0.0,
        "slippage_cost_usd": 0.0,
        "latency_cost_usd": 0.0,
        "net_pnl_usd": 0.01,
        "liquidatable_net": True,
    }
    placebo = {
        **actual,
        "trade_id": "placebo-1",
        "direction": -1,
        "gross_pnl_usd": 0.10,
        "net_pnl_usd": 0.0,
    }
    monkeypatch.setattr(V21, "_segment_candidates", lambda *_args, **_kwargs: ([], {}))
    monkeypatch.setattr(V21, "_settle", lambda *_args, **_kwargs: ([actual], [placebo], {}))
    rates = {
        "BTC": [
            (3_600_000, Decimal("0.0001")),
            (7_200_000, Decimal("0.0001")),
        ]
    }

    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=day - 1,
        params=_freeze()["freeze"]["parameters"],
        complete_utc_day_starts_ms=[0],
        taux_funding_par_coin=rates,
    )

    assert result["trades"][0]["net_pnl_usd"] == 0.01
    assert result["trades"][0]["funding_pnl_usd"] is None
    assert Decimal(result["trades"][0]["funding_estimate_usd_exact_decimal"]) == Decimal("-0.02")
    assert result["trades"][0]["net_after_funding_usd"] is None
    assert Decimal(result["trades"][0]["net_after_funding_estimate_usd_exact_decimal"]) == Decimal("-0.01")
    assert Decimal(result["placebos"][0]["net_after_funding_estimate_usd_exact_decimal"]) == Decimal("0.02")
    assert Decimal(result["statistics"]["net_pnl_usd_exact_decimal"]) == Decimal("-0.01")
    assert Decimal(result["placebo_statistics"]["net_pnl_usd_exact_decimal"]) == Decimal("0.02")
    assert [Decimal(value) for value in result["calendar_day_statistics"]["calendar_day_net_pnl_usd_exact_decimal"]] == [Decimal("-0.01")]
    assert result["funding_receipt"]["status"] == "ESTIMATED"
    assert result["funding_receipt"]["carry_pnl_usd"] is None
    assert Decimal(result["funding_receipt"]["estimated_carry_pnl_usd_exact_decimal"]) == Decimal("-0.02")
    assert result["daily_mean_net_pnl_usd"] is None
    assert result["daily_mean_net_pnl_status"] == "ESTIMATE_ONLY"
    assert result["scoring_value_key"] == "net_after_funding_estimate_usd"
    assert "FUNDING_SETTLEMENT_ORACLE_UNAVAILABLE" in result["reasons"]
    assert result["placebo_funding_receipt"]["status"] == "ESTIMATED"
    assert "PLACEBO_NOT_BEATEN" in result["reasons"]


@pytest.mark.parametrize(
    ("segment", "expected_status"),
    [
        (
            {"heldout_evaluated": False, "funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "carry_pnl_usd": 0.0}},
            "NOT_EVALUATED",
        ),
        (
            {"heldout_evaluated": True, "calendar_day_statistics": {"status": "UNMEASURABLE"}, "funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "carry_pnl_usd": 0.0}},
            "UNMEASURABLE",
        ),
    ],
)
def test_funding_aggregate_rejects_uncovered_or_blocked_segment(
    segment: dict, expected_status: str
) -> None:
    receipt = V21._aggregate_funding_receipt({"validation": segment})

    assert receipt["status"] == expected_status
    assert receipt["carry_pnl_usd"] is None


def test_unknown_funding_settlement_rule_blocks_segment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    day = 86_400_000
    trade = {"entry_ts_ms": 1_000, "exit_ts_ms": 2_000}
    monkeypatch.setattr(V21, "_segment_candidates", lambda *_args, **_kwargs: ([], {}))
    monkeypatch.setattr(V21, "_settle", lambda *_args, **_kwargs: ([trade], [], {}))
    monkeypatch.setattr(
        V21,
        "assess_train_variant",
        lambda *_args, **_kwargs: {"statistics": {"daily_net_pnl_usd": [1.0]}, "reasons": []},
    )

    def unknown_rule(*_args, **_kwargs):
        raise ValueError("settlement rule unavailable")

    monkeypatch.setattr(V21, "next_funding_time_ms", unknown_rule)
    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=day - 1,
        params=_freeze()["freeze"]["parameters"],
        complete_utc_day_starts_ms=[0],
    )

    assert result["eligible"] is False
    assert result["carry_pnl_usd"] is None
    assert result["funding_receipt"]["status"] == "UNMEASURABLE"
    assert result["funding_receipt"]["reason"] == "FUNDING_SETTLEMENT_RULE_UNMEASURABLE"


def test_funding_aggregate_requires_all_three_evaluated_segments() -> None:
    receipt = V21._aggregate_funding_receipt({})

    assert receipt["status"] == "NOT_EVALUATED"
    assert receipt["carry_pnl_usd"] is None
    assert set(receipt["segments"]) == {"validation", "oos", "forward"}


def test_funding_aggregate_rechecks_zero_receipt_against_segment_trades() -> None:
    validation = _segment("validation", True)
    validation["trades"] = [
        {"entry_ts_ms": 3_599_999, "exit_ts_ms": 3_600_000}
    ]
    segments = {
        name: _segment(name, True)
        for name in ("validation", "oos", "forward")
    }
    segments["validation"] = validation

    receipt = V21._aggregate_funding_receipt(segments)

    assert receipt["status"] == "UNMEASURABLE"
    assert receipt["carry_pnl_usd"] is None
    assert (
        receipt["segments"]["validation"]["reason"]
        == "FUNDING_BOUNDARY_UNPRICED"
    )


def test_funding_aggregate_ne_promotes_pas_le_proxy_taux_x_notionnel() -> None:
    trade = {
        "coin": "BTC",
        "entry_ts_ms": 3_000_000,
        "exit_ts_ms": 8_000_000,
        "notional_usd": 100.0,
        "direction": 1,
    }
    rates = {"BTC": [(3_600_000, "0.0001"), (7_200_000, "0.0001")]}
    segments = {}
    for name in ("validation", "oos", "forward"):
        segment = _segment(name, True)
        segment["trades"] = [trade]
        segment["funding_receipt"] = V21._funding_receipt([trade], rates)
        segment["carry_pnl_usd"] = segment["funding_receipt"]["carry_pnl_usd"]
        segments[name] = segment

    aggregate = V21._aggregate_funding_receipt(segments, rates)

    assert aggregate["status"] == "UNMEASURABLE"
    assert aggregate["carry_pnl_usd"] is None
    assert aggregate["reason"] == "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"
    assert all(
        aggregate["segments"][name]["status"] == "ESTIMATED"
        for name in ("validation", "oos", "forward")
    )

    segments["validation"]["funding_receipt"]["carry_pnl_usd"] = 0.0
    segments["validation"]["carry_pnl_usd"] = 0.0
    tampered = V21._aggregate_funding_receipt(segments, rates)
    assert tampered["status"] == "UNMEASURABLE"
    assert tampered["carry_pnl_usd"] is None


def test_calendar_pnl_is_attributed_to_trade_close_utc_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    day = 86_400_000
    monkeypatch.setattr(V21, "_segment_candidates", lambda *_args, **_kwargs: ([], {}))
    monkeypatch.setattr(
        V21,
        "_settle",
        lambda *_args, **_kwargs: (
            [{
                "trade_id": "midnight-close",
                "coin": "BTC",
                "direction": 1,
                "notional_usd": 100.0,
                "net_pnl_usd": 7.0,
                "entry_ts_ms": day - 1,
                "exit_ts_ms": day + 1,
            }],
            [],
            {},
        ),
    )
    monkeypatch.setattr(
        V21,
        "assess_train_variant",
        lambda *_args, **_kwargs: {
            "statistics": {"daily_net_pnl_usd": [7.0]},
            "reasons": [],
        },
    )

    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=2 * day - 1,
        params=_freeze()["freeze"]["parameters"],
        complete_utc_day_starts_ms=[0, day],
        taux_funding_par_coin={"BTC": [(day, Decimal("0"))]},
    )

    assert result["calendar_day_statistics"]["calendar_day_net_pnl_usd"] == [
        0.0,
        7.0,
    ]


def test_frozen_v21_never_opens_oos_after_validation_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake(*_args, segment: str, **_kwargs):
        calls.append(segment)
        return _segment(segment, False)

    monkeypatch.setattr(V21, "_evaluate_segment", fake)
    report = V21.evaluate_frozen_v21([], {}, _freeze())

    assert calls == ["validation"]
    assert report["oos"]["status"] == "BLOCKED_BY_VALIDATION"
    assert report["oos"]["heldout_evaluated"] is False
    assert report["forward"]["heldout_evaluated"] is False


def test_forward_eligible_evaluation_wires_capacity_and_stress_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        V21,
        "_evaluate_segment",
        lambda *_args, segment, **_kwargs: _segment(segment, True),
    )

    report = V21.evaluate_frozen_v21([], {}, _freeze())

    assert report["economically_proven"] is True
    assert report["carry_pnl_usd"] == 0.0
    assert report["funding_receipt"]["status"] == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"
    assert report["capacity_diagnostic"]["capital_scenarios_usd"] == [
        10.0,
        50.0,
        100.0,
        200.0,
        400.0,
        1_000.0,
        2_000.0,
        5_000.0,
        10_000.0,
    ]
    assert report["capacity_diagnostic"]["promotion_eligible"] is False
    assert report["stress_diagnostic"]["scenario_count"] == 13
    assert report["stress_diagnostic"]["promotion_eligible"] is False


@pytest.mark.parametrize(
    ("trade", "reason"),
    [
        ({"exit_ts_ms": 10}, "FUNDING_TRADE_TIMESTAMPS_UNMEASURABLE"),
        (
            {"entry_ts_ms": 3_599_999, "exit_ts_ms": 3_600_000},
            "FUNDING_BOUNDARY_UNPRICED",
        ),
        (
            {"entry_ts_ms": 3_600_000, "exit_ts_ms": 3_600_001},
            "FUNDING_BOUNDARY_UNPRICED",
        ),
    ],
)
def test_segment_blocks_funding_pnl_without_complete_no_crossing_proof(
    monkeypatch: pytest.MonkeyPatch, trade: dict, reason: str
) -> None:
    day = 86_400_000
    monkeypatch.setattr(V21, "_segment_candidates", lambda *_args, **_kwargs: ([], {}))
    monkeypatch.setattr(V21, "_settle", lambda *_args, **_kwargs: ([trade], [], {}))
    monkeypatch.setattr(
        V21,
        "assess_train_variant",
        lambda *_args, **_kwargs: {"statistics": {"daily_net_pnl_usd": [1.0]}, "reasons": []},
    )

    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=day - 1,
        params=_freeze()["freeze"]["parameters"],
        complete_utc_day_starts_ms=[0],
    )

    assert result["eligible"] is False
    assert "FUNDING_PNL_UNMEASURABLE" in result["reasons"]
    assert result["carry_pnl_usd"] is None
    assert result["funding_receipt"]["status"] == "UNMEASURABLE"
    assert result["funding_receipt"]["reason"] == reason


def test_frozen_v21_rejects_parameter_tampering() -> None:
    payload = _freeze()
    tampered = copy.deepcopy(payload)
    tampered["freeze"]["parameters"]["core_notional_usd"] = 999.0
    with pytest.raises(ValueError, match="FREEZE_HASH_MISMATCH"):
        V21.evaluate_frozen_v21([], {}, tampered)


def test_frozen_v21_rejects_single_trade_notional_above_paper_gross_limit() -> None:
    payload = _freeze()
    params = payload["freeze"]["parameters"]
    params["core_notional_usd"] = MAX_GROSS_EXPOSURE_USD + 0.01
    payload["freeze"]["parameters_sha256"] = parameter_hash(params)

    with pytest.raises(ValueError, match="PAPER_GROSS_EXPOSURE_LIMIT_EXCEEDED"):
        V21.evaluate_frozen_v21([], {}, payload)


def test_frozen_v21_rejects_incomplete_hashed_parameters_before_evaluation() -> None:
    payload = _freeze()
    params = payload["freeze"]["parameters"]
    del params["horizon_ms"]
    payload["freeze"]["parameters_sha256"] = parameter_hash(params)

    with pytest.raises(ValueError, match="COPY_V21_FREEZE_PARAMETERS_INVALID"):
        V21.evaluate_frozen_v21([], {}, payload)


def test_frozen_v21_rejects_non_chronological_hashed_bounds() -> None:
    payload = _freeze()
    params = payload["freeze"]["parameters"]
    params["bounds"]["oos_start_ms"] = params["bounds"]["validation_end_ms"]
    payload["freeze"]["parameters_sha256"] = parameter_hash(params)

    with pytest.raises(ValueError, match="COPY_V21_FREEZE_BOUNDS_INVALID"):
        V21.evaluate_frozen_v21([], {}, payload)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda payload: payload["freeze"].update(frozen_at_ms="5000"),
        lambda payload: payload["freeze"]["parameters"]["bounds"].update(
            train_start_ms=100.5
        ),
    ],
)
def test_frozen_v21_refuse_timestamps_non_entiers(mutation) -> None:
    payload = _freeze()
    mutation(payload)
    payload["freeze"]["parameters_sha256"] = parameter_hash(
        payload["freeze"]["parameters"]
    )
    with pytest.raises(
        ValueError,
        match="COPY_V21_FREEZE_(TIMESTAMP|BOUNDS)_INVALID",
    ):
        V21.evaluate_frozen_v21([], {}, payload)


def test_settle_rejects_overlapping_positions_above_paper_gross_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[float] = []

    def execute(_metaorder, _books, *, notional_usd: float, **_kwargs):
        calls.append(notional_usd)
        signal_ms = int(_metaorder["signal_ts_ms"])
        return (
            {
                "entry_ts_ms": signal_ms + 1,
                "exit_ts_ms": signal_ms + 300_000,
                "direction": 1,
                "quantity": 1.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                **_pnl_receipt(-1.0),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    params = {
        "horizon_ms": 300_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 10,
        "daily_profit_lock_usd": 4.0,
        "core_notional_usd": MAX_GROSS_EXPOSURE_USD * 0.8,
        "probe_notional_usd": 75.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    candidates = [
        {
            "signal_ts_ms": 1_000 + index * 1_000,
            "metaorder_id": f"meta-{index}",
            "vault": f"vault-{index}",
            "coin": "BTC",
            "direction": 1,
            "signed_reference_depth_imbalance": 0.2,
            "reference_two_sided_capacity_usd": 1_000.0,
        }
        for index in range(2)
    ]

    trades, _placebos, audit = V21._settle(
        candidates, {"BTC": []}, segment="validation", params=params
    )

    assert len(trades) == 1
    # LE notionnel du gel, lu dans `params` : le recopier (200.0) le figeait au capital de 350.
    attendu = params["core_notional_usd"]
    # Les deux candidats sont exécutés en PAPER pour connaître leur vraie entrée,
    # puis le second est refusé au contrôle de portefeuille à cette entrée.
    assert calls == [attendu] * 4
    assert audit["PAPER_GROSS_EXPOSURE_REJECTED"] == 1


def test_settle_reserves_entry_fee_before_admitting_full_capital_notional(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def execute(metaorder, _books, *, direction_multiplier: int, notional_usd: float, **_kwargs):
        signal_ms = int(metaorder["signal_ts_ms"])
        return (
            {
                "entry_ts_ms": signal_ms + 1,
                "exit_ts_ms": signal_ms + 1_000,
                "direction": direction_multiplier,
                "quantity": notional_usd / 100.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                "gross_pnl_usd": 0.0,
                "fees_usd": 0.1,
                "spread_cost_usd": 0.0,
                "slippage_cost_usd": 0.0,
                "latency_cost_usd": 0.0,
                "net_pnl_usd": -0.1,
                "entry_fee_reserve_usd": 0.1,
                "entry_fee_reserve_usd_exact_decimal": "0.1",
                "entry_fee_reserve_basis_usd": 100.0,
                "entry_fee_reserve_basis_usd_exact_decimal": "100",
                "entry_fee_reserve_rate_bps": 10.0,
                "entry_fee_reserve_formula_id": "copy_vault.entry_fee_reserved_before_admission.v1",
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    params = {
        "horizon_ms": 30_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 2,
        "daily_profit_lock_usd": V21.NO_PROFIT_CEILING_USD,
        "core_notional_usd": 100.0,
        "probe_notional_usd": 50.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    candidate = {
        "signal_ts_ms": 1_000,
        "metaorder_id": "fee-reserve-meta",
        "vault": "fee-reserve-vault",
        "coin": "BTC",
        "direction": 1,
        "signed_reference_depth_imbalance": 0.2,
        "reference_two_sided_capacity_usd": 1_000.0,
    }

    trades, placebos, audit = V21._settle(
        [candidate], {"BTC": []}, segment="validation", params=params
    )

    assert trades == []
    assert placebos == []
    assert audit["PAPER_COST_RESERVE_REJECTED"] == 1


def test_settle_reduces_v21_exposure_after_a_realized_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def execute(metaorder, _books, *, direction_multiplier: int, notional_usd: float, **_kwargs):
        signal_ms = int(metaorder["signal_ts_ms"])
        pnl = -20.0 if metaorder["id"] == "loss" and direction_multiplier == 1 else 0.0
        return (
            {
                "id": metaorder["id"],
                "entry_ts_ms": signal_ms + 1,
                "exit_ts_ms": signal_ms + 1_000,
                "direction": direction_multiplier,
                "quantity": notional_usd / 100.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                **_pnl_receipt(pnl),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    monkeypatch.setattr(V21, "_apply_risk_exit", lambda trade, *_a, **_k: (trade, None))
    params = {
        "horizon_ms": 300_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 10,
        "daily_profit_lock_usd": V21.NO_PROFIT_CEILING_USD,
        "core_notional_usd": 90.0,
        "probe_notional_usd": 75.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    candidates = [
        {
            "id": candidate_id,
            "signal_ts_ms": signal_ms,
            "metaorder_id": f"meta-{candidate_id}",
            "vault": f"vault-{candidate_id}",
            "coin": "BTC",
            "direction": 1,
            "signed_reference_depth_imbalance": 0.2,
            "reference_two_sided_capacity_usd": 1_000.0,
        }
        for candidate_id, signal_ms in (("loss", 1_000), ("later", 3_000))
    ]

    trades, _placebos, audit = V21._settle(
        candidates, {"BTC": []}, segment="validation", params=params
    )

    assert len(trades) == 1
    assert trades[0]["id"] == "loss"
    assert audit["PAPER_GROSS_EXPOSURE_REJECTED"] == 1


def test_settle_rejects_open_v21_position_stranded_by_later_realized_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exits = {"early_loss": (11_030, -60.0), "longer_open": (15_000, 0.0)}

    def execute(metaorder, _books, *, direction_multiplier: int, notional_usd: float, **_kwargs):
        exit_ms, pnl = exits[metaorder["id"]]
        return (
            {
                "id": metaorder["id"],
                "entry_ts_ms": int(metaorder["signal_ts_ms"]) + 1,
                "exit_ts_ms": exit_ms,
                "direction": direction_multiplier,
                "quantity": notional_usd / 100.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                **_pnl_receipt(pnl if direction_multiplier == 1 else 0.0),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    monkeypatch.setattr(V21, "_apply_risk_exit", lambda trade, *_a, **_k: (trade, None))
    params = {
        "horizon_ms": 300_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 10,
        "daily_profit_lock_usd": V21.NO_PROFIT_CEILING_USD,
        "core_notional_usd": 50.0,
        "probe_notional_usd": 25.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    candidates = [
        {
            "id": candidate_id,
            "signal_ts_ms": signal_ms,
            "metaorder_id": f"meta-{candidate_id}",
            "vault": f"vault-{candidate_id}",
            "coin": "BTC",
            "direction": 1,
            "signed_reference_depth_imbalance": 0.2,
            "reference_two_sided_capacity_usd": 1_000.0,
        }
        for candidate_id, signal_ms in (("early_loss", 10_000), ("longer_open", 11_000))
    ]

    trades, placebos, audit = V21._settle(
        candidates, {"BTC": []}, segment="validation", params=params
    )

    assert trades == []
    assert placebos == []
    assert audit["PAPER_PORTFOLIO_FINALIZATION_REJECTED"] == 1
    assert audit[
        "PAPER_PORTFOLIO_FINALIZATION_OPEN_EXPOSURE_EXCEEDS_REMAINING_EQUITY"
    ] == 1


def test_settle_refuses_non_monotonic_simulated_entry_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry_by_id = {"later": (5_000, 6_000), "earlier": (4_000, 4_500)}

    def execute(metaorder, _books, *, direction_multiplier: int, notional_usd: float, **_kwargs):
        entry_ms, exit_ms = entry_by_id[metaorder["id"]]
        return (
            {
                "entry_ts_ms": entry_ms,
                "exit_ts_ms": exit_ms,
                "direction": direction_multiplier,
                "quantity": notional_usd / 100.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                **_pnl_receipt(0.0),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    monkeypatch.setattr(V21, "_apply_risk_exit", lambda trade, *_a, **_k: (trade, None))
    params = {
        "horizon_ms": 300_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 10,
        "daily_profit_lock_usd": V21.NO_PROFIT_CEILING_USD,
        "core_notional_usd": 50.0,
        "probe_notional_usd": 25.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    candidates = [
        {
            "id": candidate_id,
            "signal_ts_ms": signal_ms,
            "metaorder_id": f"meta-{candidate_id}",
            "vault": f"vault-{candidate_id}",
            "coin": coin,
            "direction": 1,
            "signed_reference_depth_imbalance": 0.2,
            "reference_two_sided_capacity_usd": 1_000.0,
        }
        for candidate_id, signal_ms, coin in (
            ("later", 1_000, "BTC"), ("earlier", 2_000, "ETH")
        )
    ]

    trades, _placebos, audit = V21._settle(
        candidates, {"BTC": [], "ETH": []}, segment="validation", params=params
    )

    assert trades == []
    assert audit["PORTFOLIO_ENTRY_ORDER_UNMEASURABLE"] == 1


def _deux_signaux_rapproches(monkeypatch: pytest.MonkeyPatch, second_signal_ms: int):
    """Deux signaux sur deux coins. L'ordre du premier part a signal + delai et n'est execute que 20 s plus tard ;
    celui du second serait execute 1 s apres son propre depart."""
    delai = V21.FROZEN_COPY_DELAY_MS
    entree_par_id = {"premier": 1_000 + delai + 20_000, "second": second_signal_ms + delai + 1_000}

    def execute(metaorder, _books, *, direction_multiplier: int, notional_usd: float, **_kwargs):
        entree = entree_par_id[metaorder["id"]]
        return (
            {
                "entry_ts_ms": entree,
                "exit_ts_ms": entree + 500,
                "direction": direction_multiplier,
                "quantity": notional_usd / 100.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                **_pnl_receipt(0.0),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    monkeypatch.setattr(V21, "_apply_risk_exit", lambda trade, *_a, **_k: (trade, None))
    params = {
        "horizon_ms": 300_000, "vault_daily_limit": 10, "coin_daily_limit": 10, "max_open_positions": 10,
        "daily_profit_lock_usd": V21.NO_PROFIT_CEILING_USD, "core_notional_usd": 20.0, "probe_notional_usd": 10.0,
        "stop_loss_bps": 50.0, "take_profit_bps": 100.0,
    }
    candidates = [
        {
            "id": identifiant, "signal_ts_ms": signal_ms, "metaorder_id": f"meta-{identifiant}",
            "vault": f"vault-{identifiant}", "coin": coin, "direction": 1,
            "signed_reference_depth_imbalance": 0.2, "reference_two_sided_capacity_usd": 1_000.0,
        }
        for identifiant, signal_ms, coin in (("premier", 1_000, "BTC"), ("second", second_signal_ms, "ETH"))
    ]
    trades, _placebos, audit = V21._settle(candidates, {"BTC": [], "ETH": []}, segment="validation", params=params)
    return trades, audit, entree_par_id


def test_settle_un_seul_ordre_en_vol_un_signal_decide_avant_l_execution_du_precedent_est_refuse_lui_seul(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MESURE DU 2/12/2026 sur dix jours neufs : un ordre plus recent execute avant un ordre plus ancien (question
    de secondes entre deux coins) faisait rendre « ordre d'entree non mesurable » et VIDAIT tout le segment -- 36
    positions fermees perdues pour un candidat, 2 et 4 pour les deux autres. La regle causale : a l'instant ou il
    deciderait (signal + delai), l'ordre precedent n'est pas encore execute, donc on n'envoie pas le nouveau."""
    trades, audit, entrees = _deux_signaux_rapproches(monkeypatch, second_signal_ms=5_000)
    assert [trade["entry_ts_ms"] for trade in trades] == [entrees["premier"]], "le premier trade est garde"
    assert audit.get("ORDER_IN_FLIGHT_REJECTED", 0) == 1
    assert audit.get("PORTFOLIO_ENTRY_ORDER_UNMEASURABLE", 0) == 0, "plus aucune inversion n'atteint le registre du capital"


def test_settle_un_signal_decide_apres_l_execution_du_precedent_est_admis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trades, audit, entrees = _deux_signaux_rapproches(monkeypatch, second_signal_ms=30_000)
    assert [trade["entry_ts_ms"] for trade in trades] == [entrees["premier"], entrees["second"]]
    assert audit.get("ORDER_IN_FLIGHT_REJECTED", 0) == 0 and audit.get("PORTFOLIO_ENTRY_ORDER_UNMEASURABLE", 0) == 0


def test_settle_un_refus_de_capital_avance_aussi_l_horloge_et_ne_vide_pas_le_segment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MESURE DU 2/12/2026 (second passage hors echantillon) : la regle « un seul ordre en vol » ne suivait que
    les entrees ADMISES. Or le registre du capital avance son horloge des qu'il EXAMINE une entree, meme s'il la
    refuse faute de capital (142 refus pour un candidat) : un signal decide avant l'instant de ce refus etait
    encore pris pour une inversion, et les 46 positions fermees du segment etaient vidées. Trois signaux :
    A est admis et reste ouvert ; B est examine a 190 s et refuse (capital deja pris par A) ; C, decide a 165 s,
    serait execute a 166 s -- avant l'examen de B."""
    delai = V21.FROZEN_COPY_DELAY_MS
    plan = {                     # identifiant -> (signal, entree, sortie)
        "A": (1_000, 1_000 + delai + 1_000, 900_000),
        "B": (100_000, 100_000 + delai + 30_000, 950_000),
        "C": (105_000, 105_000 + delai + 1_000, 960_000),
    }

    def execute(metaorder, _books, *, direction_multiplier: int, notional_usd: float, **_kwargs):
        _signal, entree, sortie = plan[metaorder["id"]]
        return (
            {
                "entry_ts_ms": entree, "exit_ts_ms": sortie, "direction": direction_multiplier,
                "quantity": notional_usd / 100.0, "entry_price": 100.0, "notional_usd": notional_usd,
                **_pnl_receipt(0.0),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    monkeypatch.setattr(V21, "_apply_risk_exit", lambda trade, *_a, **_k: (trade, None))
    params = {
        "horizon_ms": 300_000, "vault_daily_limit": 10, "coin_daily_limit": 10, "max_open_positions": 10,
        "daily_profit_lock_usd": V21.NO_PROFIT_CEILING_USD, "core_notional_usd": 60.0, "probe_notional_usd": 10.0,
        "stop_loss_bps": 50.0, "take_profit_bps": 100.0,
    }
    candidates = [
        {
            "id": identifiant, "signal_ts_ms": signal_ms, "metaorder_id": f"meta-{identifiant}",
            "vault": f"vault-{identifiant}", "coin": coin, "direction": 1,
            "signed_reference_depth_imbalance": 0.2, "reference_two_sided_capacity_usd": 1_000.0,
        }
        for (identifiant, (signal_ms, _e, _s)), coin in zip(plan.items(), ("BTC", "ETH", "SOL"), strict=False)
    ]
    trades, _placebos, audit = V21._settle(
        candidates, {"BTC": [], "ETH": [], "SOL": []}, segment="validation", params=params)
    assert audit.get("PAPER_GROSS_EXPOSURE_REJECTED", 0) == 1, "B est bien refuse faute de capital"
    assert audit.get("PORTFOLIO_ENTRY_ORDER_UNMEASURABLE", 0) == 0, "aucune inversion n'atteint plus le registre"
    assert audit.get("ORDER_IN_FLIGHT_REJECTED", 0) == 1, "C est refuse seul : l'examen de B n'etait pas termine"
    assert [trade["entry_ts_ms"] for trade in trades] == [plan["A"][1]], "A, deja ferme, reste publie"


def test_settle_neutralized_legacy_profit_ceiling_never_brakes_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notionals: list[float] = []

    def execute(metaorder, _books, *, notional_usd: float, **_kwargs):
        notionals.append(notional_usd)
        signal_ms = int(metaorder["signal_ts_ms"])
        return (
            {
                "entry_ts_ms": signal_ms,
                "exit_ts_ms": signal_ms + 1,
                "direction": 1,
                "quantity": notional_usd / 100.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                **_pnl_receipt(1_000_001.0),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    params = {
        "horizon_ms": 30_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 2,
        "daily_profit_lock_usd": V21.NO_PROFIT_CEILING_USD,
        "core_notional_usd": 50.0,
        "probe_notional_usd": 10.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    candidates = [
        {
            "signal_ts_ms": signal_ms,
            "metaorder_id": f"legacy-lock-{signal_ms}",
            "vault": f"vault-{signal_ms}",
            "coin": "BTC",
            "direction": 1,
            "signed_reference_depth_imbalance": 0.2,
            "reference_two_sided_capacity_usd": 1_000.0,
        }
        for signal_ms in (1_000, 2_000)
    ]

    trades, _placebos, _audit = V21._settle(
        candidates, {"BTC": []}, segment="validation", params=params
    )

    assert notionals == [50.0, 50.0, 50.0, 50.0]
    assert len(trades) == 2
    assert all(trade["daily_profit_lock_active"] is False for trade in trades)


def test_settle_refuses_leverage_outside_fixed_paper_contract() -> None:
    with pytest.raises(ValueError, match="COPY_V21_PAPER_LEVERAGE_OUTSIDE_CONTRACT"):
        V21._settle(
            [], {}, segment="train", params={"paper_leverage": 2.0}
        )


def test_capacity_scenario_scales_frozen_sizing_but_remains_diagnostic_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[float] = []

    def execute(_metaorder, _books, *, notional_usd: float, **_kwargs):
        calls.append(notional_usd)
        signal_ms = int(_metaorder["signal_ts_ms"])
        return (
            {
                "entry_ts_ms": signal_ms + 1,
                "exit_ts_ms": signal_ms + 300_000,
                "direction": 1,
                "quantity": 1.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                **_pnl_receipt(-1.0),
            },
            "LIQUIDATABLE_NET",
        )

    monkeypatch.setattr(V21.cv, "execute_metaorder", execute)
    params = {
        "horizon_ms": 300_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 10,
        "daily_profit_lock_usd": 4.0,
        "core_notional_usd": MAX_GROSS_EXPOSURE_USD * 0.6,
        "probe_notional_usd": MAX_GROSS_EXPOSURE_USD * 0.3,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    candidate = {
        "signal_ts_ms": 1_000,
        "metaorder_id": "meta-0",
        "vault": "vault-0",
        "coin": "BTC",
        "direction": 1,
        "signed_reference_depth_imbalance": 0.2,
        "reference_two_sided_capacity_usd": 1_000.0,
    }

    trades, _placebos, audit = V21._settle(
        [candidate],
        {"BTC": []},
        segment="capacity_700",
        params=params,
        capital_scenario_usd=700.0,
    )

    # LA RELATION : le diagnostic de capacite met le notionnel gele a l'echelle
    # `capital_scenario_usd / PAPER_EQUITY_USD`. Figer 300.0 supposait un capital de 350
    # (150 x 700/350) ; sur 100 l'echelle vaut 7 et non 2.
    attendu = params["core_notional_usd"] * (700.0 / PAPER_EQUITY_USD)
    assert calls == [attendu, attendu]
    assert trades[0]["notional_usd"] == attendu
    assert trades[0]["economic_scope"] == "DIAGNOSTIC_ONLY"
    assert trades[0]["economically_proven"] is False
    assert audit.get("PAPER_GROSS_EXPOSURE_REJECTED", 0) == 0


def test_capacity_scenarios_use_the_predeclared_ladder_and_never_certify() -> None:
    result = V21.evaluate_capacity_scenarios([], {}, _freeze())

    assert result["capital_scenarios_usd"] == [
        10.0,
        50.0,
        100.0,
        200.0,
        400.0,
        1_000.0,
        2_000.0,
        5_000.0,
        10_000.0,
    ]
    assert result["scope"] == "DIAGNOSTIC_ONLY"
    assert result["economic_proof"] is False
    assert result["promotion_eligible"] is False
    assert all(row["economically_proven"] is False for row in result["scenarios"])


@pytest.mark.parametrize("scenarios", [[], [0.0], [float("nan")], [10.0, 10.0]])
def test_capacity_scenarios_reject_invalid_capital_ladders(scenarios) -> None:
    with pytest.raises(ValueError, match="COPY_V21_CAPITAL_SCENARIOS_INVALID"):
        V21.evaluate_capacity_scenarios(
            [], {}, _freeze(), capital_scenarios_usd=scenarios
        )


def test_stress_books_widen_spread_and_reduce_depth_without_mutating_input() -> None:
    source = {
        "BTC": [
            {
                "ts_ms": 1_000,
                "bid": 100.0,
                "ask": 102.0,
                "bids5": [[100.0, 2.0]],
                "asks5": [[102.0, 3.0]],
                "causal_observation": True,
            }
        ]
    }

    stressed = V21._stress_books(
        source, spread_multiplier=2.0, depth_multiplier=0.5
    )

    assert stressed["BTC"][0]["bids5"] == [[99.0, 1.0]]
    assert stressed["BTC"][0]["asks5"] == [[103.0, 1.5]]
    assert source["BTC"][0]["bids5"] == [[100.0, 2.0]]
    assert source["BTC"][0]["asks5"] == [[102.0, 3.0]]


def test_stress_matrix_is_predeclared_diagnostic_and_lists_unmeasured_axes() -> None:
    result = V21.evaluate_stress_matrix([], {}, _freeze())

    assert result["scenario_count"] == 13
    assert result["scope"] == "DIAGNOSTIC_ONLY"
    assert result["economic_proof"] is False
    assert result["promotion_eligible"] is False
    assert result["scenarios"][0]["scenario"] == "BASELINE_REFERENCE"
    assert result["scenarios"][1]["scenario"] == "FEE_X2"
    assert result["scenarios"][2]["scenario"] == "SPREAD_X2"
    assert result["scenarios"][-1]["scenario"] == "EXTRA_DELAY_300000MS"
    assert result["not_evaluated"]["funding_adverse"] == (
        "UNMEASURABLE_FUNDING_ROWS_NOT_WIRED"
    )


def test_stress_matrix_runs_the_real_causal_l2_executor_and_records_delay_refusals() -> None:
    payload = _freeze()
    params = payload["freeze"]["parameters"]
    params["horizon_ms"] = 300_000
    params["stop_loss_bps"] = 5_000.0
    params["take_profit_bps"] = 5_000.0
    payload["freeze"]["parameters_sha256"] = parameter_hash(params)
    signal_ms = 6_000
    books = [
        {
            "ts_ms": ts_ms,
            "bid": 100.0,
            "ask": 101.0,
            "capacity_usd": 2_500.0,
            "bids5": [[100.0, 21.0]],
            "asks5": [[101.0, 20.0]],
            "causal_observation": True,
            "source_line": index + 1,
            "connection_id": "fixture-ws-1",
            "l2_gap_epoch": 0,
        }
        for index, ts_ms in enumerate(
            (signal_ms, signal_ms + 60_000, signal_ms + 360_000)
        )
    ]
    metaorders = [
        {
            "metaorder_id": "stress-metaorder",
            "vault": "vault-stress",
            "coin": "BTC",
            "direction": 1,
            "signal_ts_ms": signal_ms,
            "member_events": [{"action": "ADD", "taille_usd": 150.0}],
        }
    ]

    result = V21.evaluate_stress_matrix(
        metaorders, {"BTC": books}, payload, segment="forward"
    )

    baseline = result["scenarios"][0]["result"]
    fee_stress = result["scenarios"][1]["result"]
    assert fee_stress["candidate_count"] == 1
    assert fee_stress["replay_audit"]["ADMITTED_CLOSED_POSITION"] == 1
    assert (
        fee_stress["economic_summary"]["net_pnl_usd"]
        < baseline["economic_summary"]["net_pnl_usd"]
    )
    delay_300s = result["scenarios"][-1]["result"]
    assert delay_300s["candidate_count"] == 1
    assert delay_300s["replay_audit"]["INCOMPLETE_EPISODE_REJECTED"] == 1
    assert delay_300s["replay_audit"]["ACTUAL_PROVENANCE_REFUSAL_STALE_OR_MISSING_EXIT_BOOK"] == 1


def test_frozen_v21_does_not_use_the_five_dollar_reference_as_a_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        V21,
        "_segment_candidates",
        lambda *_args, **_kwargs: ([{"signal_ts_ms": 1_500}], {}),
    )
    monkeypatch.setattr(
        V21,
        "_settle",
        lambda *_args, **_kwargs: ([], [], {}),
    )
    monkeypatch.setattr(
        V21,
        "assess_train_variant",
        lambda *_args, **_kwargs: {
            "statistics": {"daily_net_pnl_usd": [4.5]},
            "reasons": [],
        },
    )

    result = V21._evaluate_segment(
        [],
        {},
        segment="validation",
        start_ms=0,
        end_ms=86_400_000 - 1,
        params={
            "daily_profit_lock_usd": 4.0,
            "bonferroni_trial_count": 432,
            "minimum_leader_fill_notional_usd": 100.0,
            "signed_depth_imbalance_minimum": 0.0,
        },
        complete_utc_day_starts_ms=[0],
    )

    assert result["eligible"] is True
    assert "DAILY_MEAN_NET_BELOW_5_USD" not in result["reasons"]
    assert result["status"] == "PASS"


def test_reference_objective_status_is_independent_from_economic_proof(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        V21,
        "_evaluate_segment",
        lambda *_args, segment, **_kwargs: {
            **_segment(segment, True),
            "daily_mean_net_pnl_usd": 4.5,
            "calendar_day_statistics": {
                "status": "MEASURABLE",
                "calendar_day_mean_net_pnl_usd_exact_decimal": "4.5",
            },
        },
    )

    report = V21.evaluate_frozen_v21([], {}, _freeze())

    assert report["economically_proven"] is True
    assert report["objective_status"] == "NON_ATTEINT"
    assert report["objective_is_informational_reference_only"] is True


def test_reference_objective_uses_exact_calendar_net_not_display_float() -> None:
    def segment(name: str, *, exact: str, displayed: float) -> dict:
        row = _segment(name, True)
        row["daily_mean_net_pnl_usd"] = displayed
        row["calendar_day_statistics"] = {
            "status": "MEASURABLE",
            "calendar_day_mean_net_pnl_usd_exact_decimal": exact,
        }
        return row

    above = segment(
        "validation", exact="5.0000000000000000001", displayed=4.999999999999999
    )
    at_target = segment("oos", exact="5", displayed=4.999999999999999)
    forward = segment("forward", exact="5.1", displayed=5.1)
    assert V21._reference_objective_status(above, at_target, forward) == "ATTEINT"

    below = segment("validation", exact="4.9999999999999999999", displayed=5.0)
    assert V21._reference_objective_status(below, at_target, forward) == "NON_ATTEINT"


def test_reference_objective_is_unmeasurable_without_exact_daily_receipt() -> None:
    rows = [_segment(name, True) for name in ("validation", "oos", "forward")]
    assert V21._reference_objective_status(*rows) == "UNMEASURABLE"


def test_evaluator_v21_transmet_les_taux_funding_aux_trois_segments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rates = {"BTC": [(3_600_000, "0.0001")]}
    observed: dict[str, object] = {}

    def evaluate_segment(*_args, segment: str, taux_funding_par_coin=None, **_kwargs):
        observed[segment] = taux_funding_par_coin
        return _segment(segment, True)

    monkeypatch.setattr(V21, "_evaluate_segment", evaluate_segment)
    monkeypatch.setattr(
        V21,
        "evaluate_capacity_scenarios",
        lambda *_args, **_kwargs: {"status": "DIAGNOSTIC_ONLY"},
    )
    monkeypatch.setattr(
        V21,
        "evaluate_stress_matrix",
        lambda *_args, **_kwargs: {"status": "DIAGNOSTIC_ONLY"},
    )
    funding_audit = {"status": "LU_DEPUIS_LE_COFFRE", "reglements_gardes": 1}

    report = V21.evaluate_frozen_v21(
        [],
        {},
        _freeze(),
        taux_funding_par_coin=rates,
        input_audit={"funding": funding_audit},
    )

    assert observed == {"validation": rates, "oos": rates, "forward": rates}
    assert report["input_audit"]["funding"] == funding_audit


def test_funding_local_exploratoire_ne_peut_pas_devenir_preuve_economique(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trade = {
        "coin": "BTC",
        "entry_ts_ms": 3_000_000,
        "exit_ts_ms": 8_000_000,
        "notional_usd": 100.0,
        "direction": 1,
    }
    rates = {"BTC": [(3_600_000, "0.0001"), (7_200_000, "0.0001")]}

    def evaluate_segment(*_args, segment: str, **_kwargs):
        result = _segment(segment, True)
        result["trades"] = [trade]
        result["funding_receipt"] = V21._funding_receipt([trade], rates)
        result["carry_pnl_usd"] = result["funding_receipt"]["carry_pnl_usd"]
        return result

    monkeypatch.setattr(V21, "_evaluate_segment", evaluate_segment)
    monkeypatch.setattr(
        V21,
        "evaluate_capacity_scenarios",
        lambda *_args, **_kwargs: {"status": "DIAGNOSTIC_ONLY"},
    )
    monkeypatch.setattr(
        V21,
        "evaluate_stress_matrix",
        lambda *_args, **_kwargs: {"status": "DIAGNOSTIC_ONLY"},
    )

    report = V21.evaluate_frozen_v21(
        [],
        {},
        _freeze(),
        taux_funding_par_coin=rates,
        input_audit={
            "funding": {
                "economic_proof_allowed": False,
                "evidence_admission": "LOCAL_CERTIFIED_EXPLORATORY_ONLY",
            }
        },
    )

    assert report["funding_receipt"]["status"] == "UNMEASURABLE"
    assert report["economically_proven"] is False
    assert report["objective_status"] == "UNMEASURABLE"
    assert report["funding_proof_admission"]["reason"] == "SETTLEMENT_ORACLE_PRICE_NOT_JOINED"
    assert report["funding_proof_admission"]["funding_estimate_used"] is True
