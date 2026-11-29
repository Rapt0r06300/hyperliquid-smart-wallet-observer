from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.risk.risk_panel import build_risk_panel, risk_context_from_snapshot
from hl_observer.risk.stress_test import stress_pnl, worst_case


def test_stress_long_short_directions():
    pos = [{"side": "LONG", "notional_usdt": 100}, {"side": "SHORT", "notional_usdt": 50}]
    # +10%: long +10, short -5 => +5 ; -10%: long -10, short +5 => -5
    assert stress_pnl(pos, shock_pct=0.10) == 5.0
    assert stress_pnl(pos, shock_pct=-0.10) == -5.0
    wc = worst_case(pos)
    assert wc["pnl_usdc"] <= 0.0


def test_worst_case_empty_shocks_is_neutral():
    assert worst_case([], shocks=()) == {"shock_pct": 0.0, "pnl_usdc": 0.0}


def test_risk_panel_with_data():
    pnls = [2.0, -1.0, 3.0, -4.0, 1.0, -0.5, 2.5, -3.0, 0.5, -1.5]
    pos = [{"side": "LONG", "notional_usdt": 200}]
    rep = build_risk_panel(recent_trade_pnls=pnls, open_positions=pos, equity=995.0)
    assert rep["empty"] is False and rep["context_only"] is True
    assert rep["var_usdc"] is not None and rep["cvar_usdc"] is not None
    assert rep["worst_case"]["pnl_usdc"] < 0  # a long loses if price drops
    assert rep["open_exposure_usdc"] == 200.0
    assert "Risque" in rep["plain_summary"]


def test_risk_panel_halts_on_big_total_loss():
    rep = build_risk_panel(recent_trade_pnls=[-1, -2], open_positions=[], equity=550.0, start_equity=1000.0)
    assert rep["total_loss_pct"] >= 40.0 and rep["halted"] is True
    assert "DÉCLENCHÉ" in rep["plain_summary"]


def test_risk_panel_empty_is_honest():
    rep = build_risk_panel()
    assert rep["empty"] is True and rep["var_usdc"] is None and "Pas encore" in rep["plain_summary"]


def test_risk_context_rejects_fresh_file_with_stale_or_unproven_marks():
    snapshot = {
        "starting_equity_usdt": PAPER_EQUITY_USD,
        "equity": {
            "valuation_status": "COMPLETE",
            "current_equity_usdt": PAPER_EQUITY_USD + 1.0,
            "current_pnl_usdc": 1.0,
            "realized_pnl_usdc": -0.25,
            "unrealized_pnl_usdc": 1.25,
            "market_marks_available": 1,
            "market_marks_missing": 0,
        },
        "bot_simulation": {
            "open_positions": [
                {
                    "direction": "LONG",
                    "mark_price": 101.0,
                    "mark_age_ms": 900,
                    "market_mark_available": True,
                    "notional_usdt": 10.0,
                }
            ]
        },
    }

    stale = risk_context_from_snapshot(snapshot, snapshot_age_ms=4_200, max_mark_age_ms=5_000)
    assert stale["available"] is False
    assert stale["positions"] is None
    assert stale["equity"] is None

    unproven = risk_context_from_snapshot(
        {"bot_simulation": {"open_positions": snapshot["bot_simulation"]["open_positions"]}},
        snapshot_age_ms=0,
        max_mark_age_ms=5_000,
    )
    assert unproven["available"] is False
    assert unproven["positions"] is None
    assert unproven["equity"] is None


def test_risk_context_accepts_complete_fresh_marks_only():
    snapshot = {
        "starting_equity_usdt": PAPER_EQUITY_USD,
        "equity": {
            "valuation_status": "COMPLETE",
            "current_equity_usdt": PAPER_EQUITY_USD + 1.0,
            "current_pnl_usdc": 1.0,
            "realized_pnl_usdc": -0.25,
            "unrealized_pnl_usdc": 1.25,
            "market_marks_available": 1,
            "market_marks_missing": 0,
        },
        "bot_simulation": {
            "open_positions": [
                {
                    "direction": "LONG",
                    "mark_price": 101.0,
                    "mark_age_ms": 1_000,
                    "market_mark_available": True,
                    "notional_usdt": 10.0,
                }
            ]
        },
    }

    context = risk_context_from_snapshot(snapshot, snapshot_age_ms=2_000, max_mark_age_ms=5_000)
    assert context["available"] is True
    assert context["equity"] == PAPER_EQUITY_USD + 1.0
    assert context["positions"] == [{"side": "LONG", "notional_usdt": 10.0}]

    inconsistent = dict(snapshot)
    inconsistent["equity"] = {**snapshot["equity"], "current_pnl_usdc": 9.0}
    rejected = risk_context_from_snapshot(
        inconsistent, snapshot_age_ms=0, max_mark_age_ms=5_000
    )
    assert rejected["available"] is False


def test_risk_panel_does_not_report_ok_or_zero_exposure_when_context_is_unknown():
    rep = build_risk_panel(
        recent_trade_pnls=[-1.0, 0.5],
        open_positions=None,
        equity=None,
        positions_available=False,
        equity_available=False,
    )
    assert rep["open_exposure_usdc"] is None
    assert rep["worst_case"] is None
    assert rep["total_loss_pct"] is None
    assert rep["halted"] is None
    assert rep["risk_assessment_available"] is False
    assert "indisponible" in rep["plain_summary"].lower()

    no_history = build_risk_panel(
        open_positions=None,
        equity=None,
        positions_available=False,
        equity_available=False,
        valuation_unavailable_reason="NO_FRESH_COMPLETE_SNAPSHOT",
    )
    assert no_history["empty"] is False
    assert "indisponible" in no_history["plain_summary"].lower()


def test_risk_samples_do_not_turn_missing_or_invalid_pnl_into_zero():
    rep = build_risk_panel(recent_trade_pnls=[1.0, float("nan"), float("inf")])
    assert rep["n_trades"] == 1
    assert rep["var_usdc"] is None


def test_risk_panel_does_not_claim_disjoncteur_ok_without_loss_and_switch_state():
    rep = build_risk_panel(
        open_positions=[],
        equity=PAPER_EQUITY_USD,
        positions_available=True,
        equity_available=True,
    )
    assert rep["valuation_available"] is True
    assert rep["risk_assessment_available"] is False
    assert rep["halted"] is None
    assert {"daily_loss", "monthly_loss", "drawdown", "kill_switch"} == set(
        rep["unassessed_components"]
    )
    assert "disjoncteur non évalué" in rep["plain_summary"]
