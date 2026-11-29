"""Fail-closed scope and capital boundaries for the legacy HyperLab paper surface."""

from __future__ import annotations

import inspect

import pytest

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD
from hl_observer.hyperlab import cross_venue_exec, lanes, master
from hl_observer.hyperlab.moteur_paper_unique import MoteurPaper, PaperIntent
from hl_observer.hyperlab.strategies import FAMILLES_ACTIVES, CrossVenue, LeadLag
from hl_observer.strategies.active_scope import active_strategy_families


def _intent(notionnel: float) -> PaperIntent:
    return PaperIntent("copy_vault", "bybit", "BTCUSDT", "buy", notionnel, 60_000.0, 1.0)


def test_hyperlab_active_families_equal_the_canonical_copy_vault_scope() -> None:
    assert FAMILLES_ACTIVES == tuple(sorted(active_strategy_families())) == ("copy_vault",)


def test_every_hyperlab_mode_uses_only_the_canonical_family() -> None:
    assert all(tuple(config["familles"]) == ("copy_vault",) for config in master.MODES.values())


@pytest.mark.parametrize("family", ["lead_lag", "cross_venue", "cross_venue_dislocation", "carry"])
def test_paper_intent_refuses_families_disabled_by_canonical_scope(family: str) -> None:
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        PaperIntent(family, "venue", "BTC", "buy", 10.0, 60_000.0, 1.0)


def test_disabled_strategy_generators_check_scope_before_calculating_signals() -> None:
    assert "require_active_strategy" in inspect.getsource(LeadLag.generer_intents)
    assert "require_active_strategy" in inspect.getsource(CrossVenue.generer_intents)


def test_direct_cross_venue_execution_entrypoint_checks_scope_before_simulating() -> None:
    source = inspect.getsource(cross_venue_exec.executer_paire)
    assert "require_active_strategy" in source
    assert source.index("require_active_strategy") < source.index("na, nb")


def test_paper_engine_rejects_capital_above_the_canonical_contract() -> None:
    assert PAPER_EQUITY_USD == MAX_GROSS_EXPOSURE_USD == 100.0
    with pytest.raises(ValueError, match="100"):
        MoteurPaper(1_000.0)


def test_paper_budget_reserves_costs_before_accepting_another_copyvault_position() -> None:
    engine = MoteurPaper()
    first = engine.soumettre(_intent(60.0), cout_bps=5.0, slippage_bps=2.0)
    second = engine.soumettre(_intent(39.99), cout_bps=5.0, slippage_bps=2.0)

    assert first["accepte"] is True
    assert second["accepte"] is False
    assert second["raison"] == "CAPITAL_PAPER_INSUFFISANT"
    assert engine.exposition_brute() <= MAX_GROSS_EXPOSURE_USD


def test_unknown_position_mark_does_not_become_zero_unrealized_pnl() -> None:
    engine = MoteurPaper()
    assert engine.soumettre(_intent(10.0))["accepte"] is True

    equity = engine.equity({})

    assert equity["equity"] is None
    assert equity["non_realise"] is None
    assert equity["status"] == "UNMEASURABLE"


def test_resume_refuses_disabled_scope_before_ingesting_data(tmp_path, monkeypatch) -> None:
    state = {
        "cfg": {"mode": "resume", "familles": ("lead_lag",), "validation": False, "notionnel": 10.0},
        "faites": [],
    }
    ingestions = []
    monkeypatch.setattr(master.data_plane, "ingerer", lambda *args, **kwargs: ingestions.append(args))

    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        master.run("resume", root=str(tmp_path), conn=None, fixtures={"records": []}, etat=state)
    assert ingestions == []


def test_resume_refuses_non_contract_capital_before_ingesting_data(tmp_path, monkeypatch) -> None:
    state = {"cfg": {"mode": "quick", "familles": ("copy_vault",), "validation": False,
                     "notionnel": 10.0, "capital_usd": 50.0}, "faites": []}
    ingestions = []
    monkeypatch.setattr(master.data_plane, "ingerer", lambda *args, **kwargs: ingestions.append(args))

    with pytest.raises(ValueError, match="100.00 USD exactement"):
        master.run("resume", root=str(tmp_path), conn=None, fixtures={"records": []}, etat=state)
    assert ingestions == []


def test_validated_lane_no_longer_calls_disabled_cross_venue_execution() -> None:
    source = inspect.getsource(lanes.run_session_validee)
    assert "cross_venue_exec" not in source
    assert '"status": "DISABLED_BY_SCOPE"' in source
