"""Famille C #9 : plafond de perte journalière.

Miroir risque de daily_profit_lock : une fois -X USD réalisés dans la journée,
le labo cesse d'ouvrir de nouvelles positions ce jour-là. Causal (ne compte que
les trades déjà clôturés au signal), écrête les pires jours -> réduit σ ->
resserre le LCB. Param optionnel : absent => aucun plafond (rétro-compatible).
"""
from __future__ import annotations

import pytest

from hl_observer.backtesting import copy_vault_v21_frozen as V21


def _losing_execute(_metaorder, _books, *, notional_usd, **_kwargs):
    signal_ms = int(_metaorder["signal_ts_ms"])
    return (
        {
            "entry_ts_ms": signal_ms + 1,
            "exit_ts_ms": signal_ms + 100,
            "direction": 1,
            "quantity": 1.0,
            "entry_price": 100.0,
            "notional_usd": notional_usd,
            "net_pnl_usd": -0.12 * float(notional_usd),
            # 30/11/2026 : depuis les portes du 28/11, le moteur n'admet qu'un trade a la comptabilite COMPLETE
            # (brut - couts = net, reserve de frais exacte) ; la perte nette reste -12 % du notionnel.
            "gross_pnl_usd": -0.10 * float(notional_usd),
            "fees_usd": 0.02 * float(notional_usd),
            "spread_cost_usd": 0.0,
            "slippage_cost_usd": 0.0,
            "latency_cost_usd": 0.0,
            "entry_fee_reserve_usd": 0.01 * float(notional_usd),
            "entry_fee_reserve_usd_exact_decimal": str(0.01 * float(notional_usd)),
        },
        "LIQUIDATABLE_NET",
    )


def _candidates(count: int) -> list[dict]:
    # Signaux le même jour UTC, chacun après la clôture du précédent (+100 ms).
    return [
        {
            "signal_ts_ms": 1_000 + index * 1_000,
            "metaorder_id": f"meta-{index}",
            "vault": f"vault-{index}",
            "coin": "BTC",
            "direction": 1,
            "signed_reference_depth_imbalance": 0.2,
            "reference_two_sided_capacity_usd": 10_000.0,
        }
        for index in range(count)
    ]


def _params(*, daily_loss_cap_usd: float | None) -> dict:
    params = {
        "horizon_ms": 300_000,
        "vault_daily_limit": 10,
        "coin_daily_limit": 10,
        "max_open_positions": 10,
        "daily_profit_lock_usd": 1_000.0,
        "core_notional_usd": 50.0,
        "probe_notional_usd": 20.0,
        "stop_loss_bps": 50.0,
        "take_profit_bps": 100.0,
    }
    if daily_loss_cap_usd is not None:
        params["daily_loss_cap_usd"] = daily_loss_cap_usd
    return params


def test_daily_loss_cap_stops_opening_after_cap_is_breached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _losing_execute)
    trades, _placebos, audit = V21._settle(
        _candidates(4), {"BTC": []}, segment="train",
        params=_params(daily_loss_cap_usd=5.0),
    )
    # 1er trade exécuté (perte -6). Dès le 2e signal, realized_today=-6 <= -5 => stop.
    assert len(trades) == 1
    assert audit["DAILY_LOSS_CAP_REJECTED"] == 3


def test_no_cap_lets_all_losing_trades_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _losing_execute)
    # Sans plafond (param absent) : comportement historique inchangé.
    trades, _placebos, audit = V21._settle(
        _candidates(4), {"BTC": []}, segment="train",
        params=_params(daily_loss_cap_usd=None),
    )
    assert len(trades) == 4
    assert audit.get("DAILY_LOSS_CAP_REJECTED", 0) == 0


def test_cap_scales_with_capital_scenario(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _losing_execute)
    # Scénario de capacité x2 : le plafond est mis à l'échelle comme le sizing.
    trades, _placebos, audit = V21._settle(
        _candidates(4), {"BTC": []}, segment="capacity_700",
        params=_params(daily_loss_cap_usd=5.0),
        capital_scenario_usd=2 * V21.PAPER_EQUITY_USD,
    )
    # Plafond mis à l'échelle = 10 ; pertes -12 chacune (notional x2) -> stop après le 1er.
    assert len(trades) == 1
    assert audit["DAILY_LOSS_CAP_REJECTED"] == 3


@pytest.mark.parametrize(
    "invalid_cap",
    ["5x", float("nan"), float("inf"), float("-inf"), True, 0.0, -1.0],
)
def test_invalid_daily_loss_cap_is_rejected(
    invalid_cap: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _losing_execute)
    with pytest.raises(ValueError, match="COPY_V21_DAILY_LOSS_CAP_INVALID"):
        V21._settle(
            _candidates(2), {"BTC": []}, segment="train",
            params=_params(daily_loss_cap_usd=invalid_cap),
        )


def test_daily_loss_cap_above_starting_equity_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _losing_execute)
    with pytest.raises(ValueError, match="COPY_V21_DAILY_LOSS_CAP_OUTSIDE_EQUITY"):
        V21._settle(
            _candidates(2), {"BTC": []}, segment="train",
            params=_params(daily_loss_cap_usd=V21.PAPER_EQUITY_USD + 1.0),
        )


def test_scaled_daily_loss_cap_above_scenario_equity_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _losing_execute)
    with pytest.raises(ValueError, match="COPY_V21_DAILY_LOSS_CAP_OUTSIDE_EQUITY"):
        V21._settle(
            _candidates(2), {"BTC": []}, segment="capacity_700",
            params=_params(daily_loss_cap_usd=V21.PAPER_EQUITY_USD + 1.0),
            capital_scenario_usd=2 * V21.PAPER_EQUITY_USD,
        )


def test_numeric_string_daily_loss_cap_is_validated_and_applied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _losing_execute)
    params = _params(daily_loss_cap_usd=None)
    params["daily_loss_cap_usd"] = "5"
    trades, _placebos, audit = V21._settle(
        _candidates(4), {"BTC": []}, segment="train", params=params,
    )
    assert len(trades) == 1
    assert audit["DAILY_LOSS_CAP_REJECTED"] == 3


def _timed_execute(outcomes: dict[str, dict[str, float | int]]):
    def execute(
        metaorder: dict,
        _books: list,
        *,
        direction_multiplier: int,
        notional_usd: float,
        **_kwargs,
    ):
        outcome = outcomes[str(metaorder["metaorder_id"])]
        net = float(
            outcome["actual_net"]
            if direction_multiplier == 1
            else outcome.get("placebo_net", 0.0)
        )
        trade = {
            "entry_ts_ms": int(outcome["entry_ts_ms"]),
            "exit_ts_ms": int(outcome["exit_ts_ms"]),
            "direction": 1,
            "quantity": 1.0,
            "entry_price": 100.0,
            "notional_usd": notional_usd,
            "gross_pnl_usd": net,
            "fees_usd": 0.0,
            "spread_cost_usd": 0.0,
            "slippage_cost_usd": 0.0,
            "latency_cost_usd": 0.0,
            "net_pnl_usd": net,
            "entry_fee_reserve_usd": 0.01,
            "entry_fee_reserve_usd_exact_decimal": "0.01",
        }
        return trade, "LIQUIDATABLE_NET"

    return execute


def _timed_candidate(signal_ts_ms: int, name: str) -> dict:
    return {
        "signal_ts_ms": signal_ts_ms,
        "metaorder_id": name,
        "vault": f"vault-{name}",
        "coin": "BTC",
        "direction": 1,
        "signed_reference_depth_imbalance": 0.2,
        "reference_two_sided_capacity_usd": 10_000.0,
    }


@pytest.mark.parametrize("first_exit_ms", [170_000, 180_000])
def test_daily_loss_cap_rechecks_loss_realized_during_copy_delay(
    first_exit_ms: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        V21.cv,
        "execute_metaorder",
        _timed_execute(
            {
                "first": {
                    "entry_ts_ms": 160_000,
                    "exit_ts_ms": first_exit_ms,
                    "actual_net": -6.0,
                    "placebo_net": 100.0,
                },
                "next": {
                    "entry_ts_ms": 180_000,
                    "exit_ts_ms": 190_000,
                    "actual_net": 1.0,
                },
            }
        ),
    )
    trades, _placebos, audit = V21._settle(
        [_timed_candidate(100_000, "first"), _timed_candidate(120_000, "next")],
        {"BTC": []},
        segment="train",
        params=_params(daily_loss_cap_usd=5.0),
        execution_delay_ms=60_000,
    )

    assert [trade["entry_ts_ms"] for trade in trades] == [160_000]
    assert audit["DAILY_LOSS_CAP_ENTRY_RECHECK_REJECTED"] == 1
    assert audit.get("DAILY_LOSS_CAP_ENTRY_RECHECK_UNMEASURABLE_REJECTED", 0) == 0
    # The placebo's +100 USD is never included in the actual daily-loss gate.
    assert trades[0]["realized_daily_pnl_before_entry_exact_decimal"] == "0"


def test_daily_loss_cap_entry_recheck_uses_entry_utc_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    next_day = V21.UTC_DAY_MS
    monkeypatch.setattr(
        V21.cv,
        "execute_metaorder",
        _timed_execute(
            {
                "prior": {
                    "entry_ts_ms": next_day - 40_000,
                    "exit_ts_ms": next_day - 10,
                    "actual_net": -6.0,
                },
                "new_day": {
                    "entry_ts_ms": next_day + 10_000,
                    "exit_ts_ms": next_day + 20_000,
                    "actual_net": -1.0,
                },
            }
        ),
    )
    trades, _placebos, audit = V21._settle(
        [
            _timed_candidate(next_day - 100_000, "prior"),
            _timed_candidate(next_day - 50_000, "new_day"),
        ],
        {"BTC": []},
        segment="train",
        params=_params(daily_loss_cap_usd=5.0),
        execution_delay_ms=60_000,
    )

    assert len(trades) == 2
    assert trades[1]["daily_loss_cap_entry_utc_day_start_ms"] == next_day
    assert trades[1]["realized_daily_pnl_before_entry_exact_decimal"] == "0"
    assert audit.get("DAILY_LOSS_CAP_ENTRY_RECHECK_REJECTED", 0) == 0
