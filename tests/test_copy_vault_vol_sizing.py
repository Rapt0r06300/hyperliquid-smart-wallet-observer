"""Famille C #10 : sizing ciblé-volatilité (causal).

La taille est mise à l'échelle par cible / volatilité réalisée causale récente
(carnets ts <= signal), bornée [0.5, 1.5] : plus petite en forte vol, plus grande
en vol calme. Homogénéise le PnL quotidien -> σ plus bas -> LCB resserré.
Param optionnel `vol_target_move_frac` (0.0 = désactivé, rétro-compatible).
"""
from __future__ import annotations

import pytest

from hl_observer.backtesting import copy_vault_v21_frozen as V21


def _book(ts_ms: int, mid: float, spread: float = 0.2) -> dict:
    return {
        "ts_ms": ts_ms,
        "bid": mid - spread / 2.0,
        "ask": mid + spread / 2.0,
        "causal_observation": True,
    }


def _capture_execute(calls: list[float]):
    def execute(metaorder, _books, *, notional_usd, **_kwargs):
        signal_ms = int(metaorder["signal_ts_ms"])
        calls.append(notional_usd)
        return (
            {
                "entry_ts_ms": signal_ms + 1,
                "exit_ts_ms": signal_ms + 100,
                "direction": 1,
                "quantity": 1.0,
                "entry_price": 100.0,
                "notional_usd": notional_usd,
                "gross_pnl_usd": 0.0,
                "fees_usd": 0.0,
                "spread_cost_usd": 0.0,
                "slippage_cost_usd": 0.0,
                "latency_cost_usd": 0.0,
                "net_pnl_usd": 0.0,
                "entry_fee_reserve_usd": 0.0,
                "entry_fee_reserve_usd_exact_decimal": "0",
            },
            "LIQUIDATABLE_NET",
        )
    return execute


def _candidate() -> list[dict]:
    return [{
        "signal_ts_ms": 2_000,
        "metaorder_id": "m0",
        "vault": "v0",
        "coin": "BTC",
        "direction": 1,
        "signed_reference_depth_imbalance": 0.2,
        "reference_two_sided_capacity_usd": 10_000.0,
    }]


def _params(*, vol_target_move_frac: float | None) -> dict:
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
    if vol_target_move_frac is not None:
        params["vol_target_move_frac"] = vol_target_move_frac
    return params


def test_high_volatility_shrinks_size_to_lower_clamp(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[float] = []
    monkeypatch.setattr(V21.cv, "execute_metaorder", _capture_execute(calls))
    # Mid ~±1% -> vol réalisée ~0.01 >> cible 0.002 -> scale 0.2 borné à 0.5.
    mids = [100.0, 101.0, 100.0, 101.0, 100.0, 101.0]
    books = {"BTC": [_book(1_000 + i * 100, m) for i, m in enumerate(mids)]}
    V21._settle(_candidate(), books, segment="train", params=_params(vol_target_move_frac=0.002))
    assert calls[0] == pytest.approx(0.5 * 50.0)  # 25.0 (trade réel ; placebo identique)


def test_low_volatility_grows_size_to_upper_clamp(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[float] = []
    monkeypatch.setattr(V21.cv, "execute_metaorder", _capture_execute(calls))
    # Mid quasi plat -> vol réalisée minuscule << cible -> scale borné à 1.5.
    mids = [100.0, 100.001, 100.0, 100.001, 100.0, 100.001]
    books = {"BTC": [_book(1_000 + i * 100, m) for i, m in enumerate(mids)]}
    V21._settle(_candidate(), books, segment="train", params=_params(vol_target_move_frac=0.002))
    assert calls[0] == pytest.approx(1.5 * 50.0)  # 75.0


def test_disabled_vol_target_leaves_size_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[float] = []
    monkeypatch.setattr(V21.cv, "execute_metaorder", _capture_execute(calls))
    mids = [100.0, 101.0, 100.0, 101.0, 100.0, 101.0]
    books = {"BTC": [_book(1_000 + i * 100, m) for i, m in enumerate(mids)]}
    # 0.0 = désactivé -> taille cœur inchangée.
    V21._settle(_candidate(), books, segment="train", params=_params(vol_target_move_frac=0.0))
    assert calls[0] == 50.0
    # Param absent -> rétro-compatible, inchangé.
    calls.clear()
    V21._settle(_candidate(), books, segment="train", params=_params(vol_target_move_frac=None))
    assert calls[0] == 50.0


def test_vol_target_needs_causal_history_only(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[float] = []
    monkeypatch.setattr(V21.cv, "execute_metaorder", _capture_execute(calls))
    # Carnets APRÈS le signal : ignorés (aucun look-ahead) -> pas assez d'historique
    # causal -> aucune mise à l'échelle -> taille cœur.
    mids = [100.0, 101.0, 100.0, 101.0, 100.0, 101.0]
    books = {"BTC": [_book(5_000 + i * 100, m) for i, m in enumerate(mids)]}  # tous > signal 2_000
    V21._settle(_candidate(), books, segment="train", params=_params(vol_target_move_frac=0.002))
    assert calls[0] == 50.0


@pytest.mark.parametrize(
    ("state", "target", "mids", "expected_scale", "expected_notional"),
    [
        ("DISABLED", None, [100.0] * 6, 1.0, 50.0),
        ("DISABLED", 0.0, [100.0] * 6, 1.0, 50.0),
        ("INSUFFICIENT_OBSERVATIONS", 0.002, [100.0] * 3, 1.0, 50.0),
        ("MEASURED_ZERO", 0.002, [100.0] * 6, 1.0, 50.0),
        ("APPLIED", 0.002, [100.0, 101.0, 100.0, 101.0, 100.0, 101.0], 0.5, 25.0),
    ],
)
def test_vol_target_receipt_exposes_each_state_and_admitted_size(
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    target: float | None,
    mids: list[float],
    expected_scale: float,
    expected_notional: float,
) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _capture_execute([]))
    params = _params(vol_target_move_frac=target)
    history = [_book(1_000 + i * 100, mid) for i, mid in enumerate(mids)]
    books = {"BTC": [*history, _book(2_100, 100.0)]}

    trades, _placebos, audit = V21._settle(
        _candidate(), books, segment="validation", params=params
    )

    assert len(trades) == 1
    receipt = trades[0]
    assert receipt["vol_target_sizing_state"] == state
    assert receipt["vol_target_scale"] == pytest.approx(expected_scale)
    assert receipt["vol_target_requested_notional_usd"] == pytest.approx(expected_notional)
    assert receipt["vol_target_admitted_notional_usd"] == pytest.approx(expected_notional)
    assert audit[f"VOL_TARGET_SIZING_{state}"] == 1
    assert audit[f"VOL_TARGET_ADMITTED_{state}"] == 1
    assert receipt["paper_read_only"] is True
    assert receipt["real_execution"] is False


def test_vol_target_diagnostics_reach_frozen_segment_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(V21.cv, "execute_metaorder", _capture_execute([]))
    monkeypatch.setattr(
        V21,
        "_segment_candidates",
        lambda *_args, **_kwargs: (_candidate(), {"FIXTURE_CANDIDATE": 1}),
    )
    params = {
        **_params(vol_target_move_frac=0.002),
        "minimum_leader_fill_notional_usd": 0.0,
        "signed_depth_imbalance_minimum": 0.0,
        "bonferroni_trial_count": 1,
    }
    mids = [100.0, 101.0, 100.0, 101.0, 100.0, 101.0]
    books = {"BTC": [
        *[_book(1_000 + i * 100, mid) for i, mid in enumerate(mids)],
        _book(2_100, 100.0),
    ]}

    report = V21._evaluate_segment(
        _candidate(),
        books,
        segment="validation",
        start_ms=0,
        end_ms=86_400_000 - 1,
        params=params,
        complete_utc_day_starts_ms=[0],
        taux_funding_par_coin={},
    )

    assert report["replay_audit"]["VOL_TARGET_SIZING_APPLIED"] == 1
    assert report["replay_audit"]["VOL_TARGET_ADMITTED_APPLIED"] == 1
    assert report["trades"][0]["vol_target_admitted_notional_usd"] == pytest.approx(25.0)
    assert report["paper_read_only"] is True
    assert report["real_execution"] is False


@pytest.mark.parametrize("target", [-0.1, float("nan"), float("inf"), True, "invalid"])
def test_vol_target_rejects_invalid_frozen_parameter(target: object) -> None:
    params = _params(vol_target_move_frac=0.0)
    params["vol_target_move_frac"] = target

    with pytest.raises(ValueError, match="COPY_V21_VOL_TARGET_INVALID"):
        V21._settle(_candidate(), {"BTC": []}, segment="train", params=params)
