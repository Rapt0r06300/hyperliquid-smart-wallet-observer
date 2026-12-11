from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from hl_observer.config.loader import load_settings
from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.storage.database import init_db
from hl_observer.ui.app import create_ui_app
from hl_observer.ui.simulation_log_export import LOGS_TO_SEND_DIRNAME
from hl_observer.ui.state import UiState


def _huge_db_client(
    tmp_path: Path,
    monkeypatch,
    *,
    snapshot_text: str | None,
    state: UiState | None = None,
) -> tuple[TestClient, Path]:
    settings = load_settings()
    db_path = tmp_path / "data" / "routes_coverage.sqlite3"
    settings.database_url = f"sqlite:///{db_path}"
    settings.logs_dir = str(tmp_path / "logs")
    init_db(settings.database_url)
    with db_path.open("ab") as handle:
        handle.write(b"0" * (2 * 1024 * 1024))

    logs_to_send = Path(settings.logs_dir) / LOGS_TO_SEND_DIRNAME
    logs_to_send.mkdir(parents=True, exist_ok=True)
    snapshot_path = logs_to_send / "simulation_snapshot_latest.json"
    if snapshot_text is not None:
        snapshot_path.write_text(snapshot_text, encoding="utf-8")

    monkeypatch.setenv("HYPERSMART_OVERVIEW_FAST_SNAPSHOT", "1")
    monkeypatch.setenv("HYPERSMART_OVERVIEW_FAST_DB_THRESHOLD_MB", "1")
    monkeypatch.setenv("HYPERSMART_OVERVIEW_FAST_SNAPSHOT_MAX_AGE_MS", "60000")
    return TestClient(create_ui_app(settings, state or UiState())), snapshot_path


def test_overview_invalid_snapshot_json_fails_closed_to_live_paper_state(tmp_path: Path, monkeypatch):
    state = UiState()
    state.simulation_starting_equity_usdt = 1000.0
    state.simulation_realized_pnl_usdc = 1.25
    state.simulation_equity_history = [{"current_equity_usdt": 1001.25}]

    client, _snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text="{not-json",
        state=state,
    )
    payload = client.get("/api/simulation/overview?limit=3").json()

    assert payload["overview_fast_state"] is True
    assert payload["overview_fast_snapshot"] is False
    assert payload["read_only"] is True
    assert payload["paper_mock_usdc_only"] is True
    assert payload["equity"]["current_equity_usdt"] == 1001.25


def test_overview_non_mapping_snapshot_fails_closed_to_live_paper_state(tmp_path: Path, monkeypatch):
    client, _snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text=json.dumps([{"bot_simulation": {}}]),
    )

    payload = client.get("/api/simulation/overview?limit=2").json()

    assert payload["overview_fast_state"] is True
    assert payload["overview_fast_snapshot"] is False
    assert payload["bot_simulation"]["source"] == "LIVE_UI_STATE_FAST_OVERVIEW"
    assert payload["bot_simulation"]["no_fake_pnl"] is True


def test_overview_snapshot_without_paper_payload_is_rejected(tmp_path: Path, monkeypatch):
    client, _snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text=json.dumps({"mode": "LOCAL_PAPER_SIMULATION_REAL_HYPERLIQUID_DATA"}),
    )

    payload = client.get("/api/simulation/overview?limit=2").json()

    assert payload["overview_fast_state"] is True
    assert payload["overview_fast_snapshot"] is False
    assert payload["read_only"] is True


def test_overview_live_state_reconstructs_open_exposure_from_position(tmp_path: Path, monkeypatch):
    state = UiState()
    state.simulation_starting_equity_usdt = 1000.0
    state.simulation_virtual_positions = {
        "paper-1": {
            "coin": "HYPE",
            "side": "LONG",
            "size": "2",
            "entry_price": "40",
        }
    }
    state.simulation_equity_history = [
        {
            "current_equity_usdt": 1000.0,
            "current_pnl_usdc": 0.0,
            "open_exposure_usdt": 0.0,
        }
    ]

    client, snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text=None,
        state=state,
    )
    payload = client.get("/api/simulation/overview?limit=5").json()

    assert payload["overview_fast_state"] is True
    assert payload["equity_valuation_status"] == "UNAVAILABLE"
    assert payload["equity"]["open_exposure_usdt"] is None
    assert payload["equity"]["current_equity_usdt"] is None
    assert payload["bot_simulation"]["open_exposure_usdt"] is None
    assert payload["bot_simulation"]["open_local_positions"] == 1
    assert snapshot_path.exists()


def test_overview_fast_state_accepts_only_fresh_complete_marked_equity(tmp_path: Path, monkeypatch):
    state = UiState()
    state.simulation_starting_equity_usdt = 100.0
    state.simulation_virtual_positions = {
        "paper-1": {
            "coin": "HYPE",
            "side": "LONG",
            "size": 1.0,
            "entry_price": 40.0,
        }
    }
    now = int(time.time() * 1000)
    state.simulation_equity_history = [{
        "timestamp_ms": now,
        "current_equity_usdt": 100.25,
        "current_pnl_usdc": 0.25,
        "realized_pnl_usdc": 0.0,
        "unrealized_pnl_usdc": 0.25,
        "open_exposure_usdt": 40.25,
        "open_positions": 1,
        "market_marks_used": 1,
        "market_marks_missing": 0,
        "equity_complete": True,
        "source": "FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID",
    }]

    client, _snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text=None,
        state=state,
    )
    payload = client.get("/api/simulation/overview?limit=5").json()

    assert payload["equity_valuation_status"] == "COMPLETE"
    assert payload["equity"]["current_equity_usdt"] == 100.25
    assert payload["equity"]["open_exposure_usdt"] == 40.25


def test_overview_snapshot_defaults_preserve_read_only_contract(tmp_path: Path, monkeypatch):
    snapshot = {
        "bot_simulation": {
            "events": [{"id": 1}, {"id": 2}],
            "open_positions": [{"coin": "BTC"}],
        }
    }
    client, _snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text=json.dumps(snapshot),
    )

    payload = client.get("/api/simulation/overview?limit=1").json()

    assert payload["overview_fast_snapshot"] is True
    assert payload["overview_cache_hit"] is False
    assert payload["read_only"] is True
    assert payload["paper_mock_usdc_only"] is True
    assert payload["mode"] == "LOCAL_PAPER_SIMULATION_REAL_HYPERLIQUID_DATA"
    assert len(payload["bot_simulation"]["events"]) == 1
    assert payload["message"].startswith("Snapshot runtime compact")


def test_overview_snapshot_does_not_present_unproven_open_position_equity_as_current(tmp_path: Path, monkeypatch):
    snapshot = {
        "equity": {
            "current_equity_usdt": 101.25,
            "current_pnl_usdc": 1.25,
            "unrealized_pnl_usdc": 1.25,
            "open_exposure_usdt": 40.0,
        },
        "bot_simulation": {
            "current_equity_usdt": 101.25,
            "estimated_net_pnl_usdc": 1.25,
            "unrealized_pnl_usdc": 1.25,
            "open_exposure_usdt": 40.0,
            "open_positions": [{"coin": "BTC", "mark_price": 40.0}],
        },
    }
    client, _snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text=json.dumps(snapshot),
    )

    payload = client.get("/api/simulation/overview?limit=5").json()

    assert payload["overview_fast_snapshot"] is True
    assert payload["equity_valuation_status"] == "UNAVAILABLE"
    assert payload["equity"]["current_equity_usdt"] is None
    assert payload["equity"]["current_pnl_usdc"] is None
    assert payload["bot_simulation"]["current_equity_usdt"] is None
    assert payload["bot_simulation"]["unrealized_pnl_usdc"] is None
    assert payload["bot_simulation"]["open_positions"][0]["mark_price"] is None


def test_overview_ledger_only_snapshot_fails_closed_when_positions_are_open(tmp_path: Path, monkeypatch):
    snapshot = {
        "equity": {"current_equity_usdt": 101.25, "current_pnl_usdc": 1.25},
        "paper_ledger": {
            "equity_usdc": 101.25,
            "unrealized_pnl_usdc": 1.25,
            "open_positions_count": 1,
            "equity_available": True,
        },
    }
    client, _snapshot_path = _huge_db_client(
        tmp_path,
        monkeypatch,
        snapshot_text=json.dumps(snapshot),
    )

    payload = client.get("/api/simulation/overview?limit=5").json()

    assert payload["overview_fast_snapshot"] is True
    assert payload["equity_valuation_status"] == "UNAVAILABLE"
    assert payload["equity"]["current_equity_usdt"] is None
    assert payload["paper_ledger"]["equity_usdc"] is None
    assert payload["paper_ledger"]["equity_available"] is False


def test_v12_risk_panel_rejects_recent_snapshot_with_stale_market_mark(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = load_settings()
    settings.database_url = f"sqlite:///{(tmp_path / 'risk-panel.sqlite3').as_posix()}"
    settings.logs_dir = str(tmp_path / "logs")
    init_db(settings.database_url)
    snapshot_dir = tmp_path / "logs" / "risk"
    snapshot_dir.mkdir(parents=True)
    (snapshot_dir / "simulation_snapshot_latest.json").write_text(
        json.dumps(
            {
                "starting_equity_usdt": PAPER_EQUITY_USD,
                "equity": {
                    "valuation_status": "COMPLETE",
                    "current_equity_usdt": PAPER_EQUITY_USD - 1.0,
                    "current_pnl_usdc": -1.0,
                    "realized_pnl_usdc": 0.0,
                    "unrealized_pnl_usdc": -1.0,
                    "market_marks_available": 1,
                    "market_marks_missing": 0,
                },
                "bot_simulation": {
                    "open_positions": [
                        {
                            "direction": "LONG",
                            "mark_price": 9.0,
                            "mark_age_ms": 6_000,
                            "market_mark_available": True,
                            "notional_usdt": 10.0,
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    response = TestClient(create_ui_app(settings, state=UiState())).get("/api/v12/panels")

    assert response.status_code == 200
    risk = response.json()["risk"]
    assert risk["risk_assessment_available"] is False
    assert risk["open_exposure_usdc"] is None
    assert risk["total_loss_pct"] is None
    assert risk["halted"] is None
    assert risk["valuation_unavailable_reason"] == "OPEN_POSITION_MARK_STALE_OR_INVALID"


def test_closed_position_session_equity_does_not_double_count_entry_fee(
    tmp_path: Path,
):
    settings = load_settings()
    db_path = tmp_path / "session-equity.sqlite3"
    settings.database_url = f"sqlite:///{db_path}"
    settings.logs_dir = str(tmp_path / "logs")
    init_db(settings.database_url)
    state = UiState()
    state.simulation_starting_equity_usdt = PAPER_EQUITY_USD
    state.simulation_realized_pnl_usdc = 2.0
    state.simulation_processed_delta_keys = {"entry-1", "close-1"}
    state.simulation_ledger_events = [
        {
            "delta_key": "entry-1",
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_ENTRY_REPLAYED",
            "paper_action_type": "OPEN",
            "estimated_net_pnl_usdc": -0.5,
            "fee_cost_usdc": 0.5,
            "pnl_strict": True,
            "pnl_accounting_status": "ENTRY_FEE_REALIZED",
        },
        {
            "delta_key": "close-1",
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_CLOSE_REPLAYED",
            "paper_action_type": "CLOSE",
            "estimated_net_pnl_usdc": 2.5,
            "round_trip_net_pnl_usdc": 2.5,
            "entry_cost_carried_usdc": 0.5,
            "gross_pnl_usdc": 3.3,
            "fee_cost_usdc": 0.3,
            "funding_cost_usdc": 0.0,
            "pnl_strict": True,
            "pnl_accounting_status": "STRICT_ALL_COSTS_KNOWN",
        },
    ]

    client = TestClient(create_ui_app(settings, state))
    payload = client.get("/api/simulation/overview?limit=5").json()
    bot = payload["bot_simulation"]

    assert bot["realized_net_pnl_usdc"] == 2.5
    assert bot["current_equity_usdt"] == 102.5
    assert bot["new_realized_delta_usdc"] == 0.0
    assert bot["paper_cash_accounting_complete"] is True
    assert payload["equity"]["current_pnl_usdc"] == 2.5

    # A subsequent overview refresh must reconstruct the same cash balance from
    # the ledger; it must not compound or re-add either the entry fee or close.
    repeated = client.get("/api/simulation/overview?limit=5").json()
    assert repeated["bot_simulation"]["realized_net_pnl_usdc"] == 2.5
    assert repeated["bot_simulation"]["current_equity_usdt"] == 102.5


def test_session_equity_is_unavailable_for_unreconstructable_legacy_close(tmp_path: Path):
    settings = load_settings()
    settings.database_url = f"sqlite:///{(tmp_path / 'legacy-close.sqlite3').as_posix()}"
    settings.logs_dir = str(tmp_path / "logs")
    init_db(settings.database_url)
    state = UiState()
    state.simulation_starting_equity_usdt = PAPER_EQUITY_USD
    state.simulation_realized_pnl_usdc = 2.0
    state.simulation_ledger_events = [
        {
            "delta_key": "entry-legacy",
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_ENTRY_REPLAYED",
            "paper_action_type": "OPEN",
            "estimated_net_pnl_usdc": -0.5,
            "fee_cost_usdc": 0.5,
            "pnl_strict": True,
            "pnl_accounting_status": "ENTRY_FEE_REALIZED",
        },
        {
            "delta_key": "close-legacy-ambiguous",
            "status": "LOCAL_REPLAY",
            "bot_replay_action": "PAPER_CLOSE_REPLAYED",
            "paper_action_type": "CLOSE",
            "estimated_net_pnl_usdc": 2.5,
            "pnl_strict": True,
        },
    ]

    payload = TestClient(create_ui_app(settings, state)).get("/api/simulation/overview?limit=5").json()

    assert payload["bot_simulation"]["paper_cash_accounting_complete"] is False
    assert payload["bot_simulation"]["paper_cash_accounting_status"] == "UNMEASURABLE_STRICT_LEDGER_CASH_DELTA"
    assert payload["bot_simulation"]["realized_net_pnl_usdc"] is None
    assert payload["bot_simulation"]["current_equity_usdt"] is None
    assert payload["equity"]["current_pnl_usdc"] is None
