"""Une sortie manquante ne doit pas améliorer artificiellement un verdict V21."""
from __future__ import annotations

import pytest

from hl_observer.backtesting import copy_vault_v21_frozen as v21
from hl_observer.backtesting import copy_vault_v21_settlement as settlement


def _eval(monkeypatch, audit):
    result = {
        "status": "PASS", "eligible": True, "reasons": [], "replay_audit": audit,
        "portfolio_financeability_ok": True, "paper_final_equity_reconciled": True,
        "paper_final_equity_usd": 103.0, "paper_final_equity_usd_exact_decimal": "103",
        "daily_mean_net_pnl_usd": 3.0, "active_day_mean_net_pnl_usd": 3.0,
        "calendar_day_statistics": {"status": "MEASURABLE"},
    }
    monkeypatch.setattr(settlement, "_evaluate_segment", lambda *a, **kw: result.copy())
    return v21._evaluate_segment([], {}, segment="validation", start_ms=1, end_ms=2, params={})


@pytest.mark.parametrize("audit", [None, {"INCOMPLETE_EPISODE_REJECTED": -1},
                                   {"INCOMPLETE_EPISODE_REJECTED": True},
                                   {"INCOMPLETE_EPISODE_REJECTED": 2}])
def test_segment_incomplet_ne_peut_pas_valider_une_preuve(monkeypatch, audit):
    resultat = _eval(monkeypatch, audit)
    assert resultat["eligible"] is False and resultat["status"] == "FAIL"
    assert "PORTFOLIO_EPISODE_COVERAGE_UNPROVEN" in resultat["reasons"]
    assert resultat["daily_mean_net_pnl_usd"] is None
    assert resultat["paper_final_equity_usd"] is None
    assert resultat["calendar_day_statistics"]["status"] == "UNMEASURABLE"
    assert resultat["exploratory_partial_portfolio"]["paper_final_equity_usd"] == 103.0
    assert v21._reference_objective_status(resultat) == "UNMEASURABLE"


@pytest.mark.parametrize("audit", [{}, {"INCOMPLETE_EPISODE_REJECTED": 0}])
def test_sans_episode_incomplet_ne_change_pas_le_verdict_existant(monkeypatch, audit):
    resultat = _eval(monkeypatch, audit)
    assert resultat["eligible"] is True
    assert resultat["paired_episode_coverage"]["status"] == "COMPLETE_FOR_EVALUATED_PAIRS"


def test_sortie_absente_reellement_comptee_bloque_le_segment(monkeypatch):
    candidat = {
        "metaorder_id": "couverture-test", "vault": "leader-test", "coin": "BTC", "direction": 1,
        "signal_ts_ms": 100_000, "signed_reference_depth_imbalance": 0.2,
        "reference_two_sided_capacity_usd": 1_000.0,
        "member_events": [{"action": "ADD", "taille_usd": 100.0}],
    }
    def book(ts):
        return {"coin": "BTC", "ts_ms": ts, "exchange_ts_ms": ts, "received_at_ms": ts,
                "bid": 99.99, "ask": 100.01, "capacity_usd": 1_000.0,
                "bids5": [[99.99, 20.0]], "asks5": [[100.01, 20.0]], "source_line": ts,
                "causal_observation": True, "connection_id": "test", "l2_gap_epoch": 0}
    params = {"horizon_ms": 900_000, "vault_daily_limit": 10, "coin_daily_limit": 10,
              "max_open_positions": 2, "daily_profit_lock_usd": v21.NO_PROFIT_CEILING_USD,
              "core_notional_usd": 50.0, "probe_notional_usd": 25.0,
              "stop_loss_bps": 5_000.0, "take_profit_bps": 5_000.0,
              "minimum_leader_fill_notional_usd": 0.0, "signed_depth_imbalance_minimum": 0.0,
              "bonferroni_trial_count": 1}
    monkeypatch.setattr(v21, "_segment_candidates", lambda *a, **kw: ([candidat], {}))
    resultat = v21._evaluate_segment(
        [candidat], {"BTC": [book(100_000), book(160_000), book(170_000)]},
        segment="validation", start_ms=100_000, end_ms=170_000, params=params,
    )
    assert resultat["replay_audit"]["INCOMPLETE_EPISODE_REJECTED"] == 1
    assert resultat["paired_episode_coverage"]["incomplete_pairs"] == 1
    assert resultat["eligible"] is False
    assert "PORTFOLIO_EPISODE_COVERAGE_UNPROVEN" in resultat["reasons"]
