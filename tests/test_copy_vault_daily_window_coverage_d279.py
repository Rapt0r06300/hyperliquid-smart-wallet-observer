import hashlib

from hl_observer.backtesting import copy_vault_preuve_journaliere as proof


DAY_MS = 86_400_000


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _comparison(
    days: list[int], *, first_day: int = 0, day_count: int = 5,
    baseline_values: list[str] | None = None,
    candidate_values: list[str] | None = None,
) -> dict:
    expected_days = [first_day + index * DAY_MS for index in range(day_count)]
    start_ms = expected_days[0]
    end_ms = expected_days[-1] + DAY_MS
    baseline_parameters = {"policy": "baseline"}
    candidate_parameters = {"policy": "candidate"}
    baseline_hash = proof.parameter_hash(baseline_parameters)
    candidate_hash = proof.parameter_hash(candidate_parameters)
    contract = {
        "schema_version": "hypersmart.copy_vault_paired_daily_contract.v1",
        "segment": "oos",
        "promotion_eligible": False,
        "dataset_identity_sha256": _sha("dataset"),
        "engine_source_sha256": _sha("engine"),
        "cost_model_sha256": _sha("cost"),
        "execution_model_sha256": _sha("execution"),
        "calendar_day_starts_ms_sha256": proof._canonical_json_sha256(days),
        "paper_capital_usd": 100.0,
        "paper_leverage": 1.0,
        "trial_count": 1,
        "window_start_ms": start_ms,
        "window_end_ms": end_ms,
    }

    def segment(values: list[str]) -> dict:
        return {
            "eligible": True,
            "heldout_evaluated": True,
            "retuned_on_heldout": False,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "economic_valuation_status": "MEASURED_OR_NO_SETTLEMENT",
            "funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"},
            "paper_read_only": True,
            "real_execution": False,
            "calendar_day_statistics": {
                "status": "MEASURABLE",
                "calendar_day_count": len(days),
                "calendar_day_starts_ms": days,
                "calendar_day_net_pnl_usd_exact_decimal": values,
            },
        }

    baseline = {
        "comparison_contracts": {"oos": contract},
        "comparison_strategy_parameters": baseline_parameters,
        "comparison_strategy_parameters_sha256": baseline_hash,
        "oos": segment(baseline_values or ["0"] * len(days)),
    }
    candidate = {
        "comparison_contracts": {"oos": contract},
        "comparison_strategy_parameters": candidate_parameters,
        "comparison_strategy_parameters_sha256": candidate_hash,
        "selected_candidate": {
            "freeze": {
                "parameters": candidate_parameters,
                "parameters_sha256": candidate_hash,
            }
        },
        "oos": segment(candidate_values or ["1"] * len(days)),
    }
    return baseline, candidate


def test_oos_comparison_rejects_missing_first_or_last_full_utc_day() -> None:
    expected = [index * DAY_MS for index in range(5)]
    for incomplete in (expected[1:], expected[:-1]):
        baseline, candidate = _comparison(incomplete)
        result = proof._paired_daily_comparison_receipt(baseline, candidate)
        assert result["status"] == "UNMEASURABLE"
        assert result["reason"] == "MATCHED_COMPARISON_DAY_COVERAGE_INVALID"
        assert result["promotion_eligible"] is False


def test_oos_comparison_accepts_all_full_utc_days_but_never_promotes() -> None:
    days = [index * DAY_MS for index in range(5)]
    baseline, candidate = _comparison(days)
    result = proof._paired_daily_comparison_receipt(baseline, candidate)
    assert result["status"] == "PAIRED_HELDOUT"
    assert result["paired_day_count"] == 5
    assert result["promotion_eligible"] is False


def test_relative_improvement_that_still_loses_is_not_reported_as_profitable() -> None:
    days = [index * DAY_MS for index in range(5)]
    baseline, candidate = _comparison(
        days, baseline_values=["-2"] * 5, candidate_values=["-1"] * 5
    )
    result = proof._paired_daily_comparison_receipt(baseline, candidate)
    assert result["daily_mean_improvement_usd_exact_decimal"] == "1"
    assert result["reported_candidate_net_positive_vs_cash"] is False
    assert result["reported_candidate_outperforms_baseline"] is True
    assert result["economic_interpretation"] == "DIAGNOSTIC_ONLY_NOT_PROOF"
    assert result["promotion_eligible"] is False

