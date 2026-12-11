from __future__ import annotations

import json
import math
import os
from collections import Counter, defaultdict
from datetime import timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from hl_observer import __version__
from hl_observer.config.settings import ExecutionEnvironment, Settings
from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD, PAPER_LEVERAGE
from hl_observer.copying.realtime_magic_score import (
    RealtimeCopyRiskConfig,
    RealtimeCopyScoreInput,
    score_realtime_copy_candidate,
)
from hl_observer.copying.runtime_v9_adapter import attach_v9_runtime_diagnostics
from hl_observer.data_sources.warehouse_coverage import build_warehouse_coverage_report
from hl_observer.edge.edge_source import edge_brut
from hl_observer.loops.dashboard_payload import build_loop_dashboard_payload
from hl_observer.markets.realtime_liquidity import resolve_realtime_liquidity_score
from hl_observer.opportunities.fresh_opportunity import FreshOpportunity, find_fresh_opportunities
from hl_observer.ops.echec_silencieux import noter as _noter_echec
from hl_observer.risk.risk_engine_v3 import (
    EntryCostGuardConfig,
    SessionEntryRiskContext,
    evaluate_entry_cost_guard,
)
from hl_observer.risk.session_pnl_guard import evaluate_session_pnl_guard
from hl_observer.security.safety_audit import run_safety_audit
from hl_observer.signals.fill_admission import (
    KIND_ENTRY,
    KIND_EXIT,
    FillAdmissionConfig,
    admit_live_fill,
    fill_identity,
)
from hl_observer.simulation.decision_replay_analyzer import (
    LOGS_TO_SEND_DIRNAME,
    SUMMARY_CACHE_FILE,
    analyze_decision_logs_summary,
)
from hl_observer.simulation.live_filters import (
    DEFAULT_SIMULATION_ALLOW_ADD_AS_ENTRY,
    DEFAULT_SIMULATION_MAX_COPY_DEGRADATION_BPS,
    DEFAULT_SIMULATION_MAX_SIGNAL_AGE_MS,
    DEFAULT_SIMULATION_MIN_EDGE_BPS,
    DEFAULT_SIMULATION_MIN_LIQUIDITY_SCORE,
    DEFAULT_SIMULATION_SINGLE_WALLET_MIN_EDGE_BPS,
    calibrated_bool_env,
    calibrated_float_env,
    copy_candidate_signal_time_ms,
    delta_identity,
    hard_stale_signal_limit_ms,
    is_hard_stale_signal,
    should_skip_exotic_for_copy,
    should_skip_orphan_exit_or_unknown,
)
from hl_observer.simulation.paper_episode_stats import (
    closed_confidence_samples,
    closed_paper_episodes,
    decision_confidence_from_event,
    paper_position_instance_id,
)
from hl_observer.storage.database import create_session_factory, create_sqlite_engine
from hl_observer.storage.models import (
    AutoWatchlist,
    CoinOpportunity,
    CollectionRun,
    EdgeMetric,
    ExplorerEvent,
    ExplorerRevalidationResult,
    ExplorerRun,
    ExplorerTransaction,
    ExplorerTransactionTape,
    ExplorerWalletCandidate,
    Fill,
    FollowDecision,
    FollowSignal,
    LeaderboardAddressValidation,
    LeaderboardRow,
    LeaderboardRun,
    LeaderboardWalletCandidate,
    MarketMetric,
    MarketSnapshot,
    MarketUniverseModel,
    OpenOrder,
    OrderbookSnapshot,
    PaperFill,
    PaperFollowOrder,
    PaperOrderModel,
    Position,
    PositionDeltaModel,
    RawEvent,
    RejectedSignal,
    RiskEvent,
    Signal,
    SignalScoreModel,
    TopWallet,
    TopWalletSource,
    Wallet,
    WalletBootstrapRun,
    WalletCandidateModel,
    WalletCandidateScoreModel,
    WalletClosing,
    WalletCoinProfileModel,
    WalletCoinScoreModel,
    WalletDiscoveryRun,
    WalletDiscoverySourceModel,
    WalletMethodologyProfile,
    WalletOpening,
    WalletOpeningPatternStats,
    WalletPlaybook,
    WalletScoreModel,
    WalletSource,
)
from hl_observer.strategies.strategy_mode import (
    classify as classify_strategy_mode,
)
from hl_observer.strategies.strategy_mode import (
    mode_of_position,
)
from hl_observer.ui.action_catalog import build_action_catalog
from hl_observer.ui.event_bus import UiEventBus
from hl_observer.ui.persistent_state import (
    persist_simulation_state,
    simulation_state_path,
)
from hl_observer.ui.safe_actions import run_safe_action
from hl_observer.ui.schemas import (
    UiActionRequest,
    UiLogLine,
    UiRiskGate,
    UiSignalRow,
    UiStatus,
    UiWalletRow,
)
from hl_observer.ui.simulation_log_export import export_simulation_diagnostics
from hl_observer.ui.state import UiState
from hl_observer.ui.status_routes import (
    LIVE_MARKS_MAX_STALE_MS,
    _paper_ledger_projection_from_status_state,
)
from hl_observer.utils.time import now_ms
from hl_observer.wallets.delta_utils import (
    build_position_consensus,
    copy_delta_action,
    copy_delta_direction,
    delta_event_time_ms,
)
from hl_observer.wallets.leaderboard_models import candidate_from_persisted_row
from hl_observer.wallets.leaderboard_queries import latest_leaderboard_candidate_rows


def create_router(settings: Settings, state: UiState, bus: UiEventBus) -> APIRouter:
    router = APIRouter()
    engine = create_sqlite_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    template_path = Path(__file__).with_name("templates") / "index.html"
    simulation_overview_cache: dict[str, Any] = {"payload": None, "computed_at_ms": 0, "limit": None}

    def persist_simulation_state_safe(reason: str) -> Path | None:
        try:
            return persist_simulation_state(settings, state)
        except OSError as exc:
            state.add_event(
                "simulation_state_persist_unavailable",
                "Etat simulation non persiste: fichier runtime verrouille ou dossier non inscriptible.",
                payload={
                    "reason": reason,
                    "state_path": str(simulation_state_path(settings)),
                    "error": str(exc),
                },
            )
            return None

    def safe_count(model: type) -> int:
        try:
            with session_factory() as session:
                return int(session.scalar(select(func.count()).select_from(model)) or 0)
        except SQLAlchemyError:
            return 0

    def fast_table_count(session: Any, model: Any) -> int:
        """Fast UI counter for append-only runtime tables."""

        try:
            return int(session.scalar(select(func.max(model.id))) or 0)
        except SQLAlchemyError:
            return 0

    def safe_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def pnl_row_is_non_strict(row: dict[str, Any]) -> bool:
        status = str(row.get("pnl_accounting_status") or "").upper()
        return row.get("pnl_strict") is False or "UNMEASURABLE" in status

    def paper_cash_delta_usdc(row: dict[str, Any]) -> float | None:
        """Return the signed cash movement, distinct from closed-trade round-trip PnL."""

        def finite_number(value: Any) -> float | None:
            if isinstance(value, bool) or value is None:
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) else None

        if "paper_cash_delta_usdc" in row:
            return finite_number(row.get("paper_cash_delta_usdc"))

        replay_action = str(row.get("bot_replay_action") or "").upper()
        paper_action = str(row.get("paper_action_type") or "").upper()
        estimated = finite_number(row.get("estimated_net_pnl_usdc"))
        if paper_action in {"OPEN", "INCREASE", "ENTRY", "ADD"} or any(
            token in replay_action for token in ("ENTRY", "ADD", "INCREASE")
        ):
            # Entry fees are paid immediately and recorded as a negative cash movement.
            return estimated

        if paper_action in {"CLOSE", "REDUCE", "EXIT", "PARTIAL"} or any(
            token in replay_action for token in ("CLOSE", "REDUCE", "EXIT")
        ):
            explicit_close_delta = finite_number(row.get("close_delta_pnl_usdc"))
            if explicit_close_delta is not None:
                return explicit_close_delta
            round_trip = finite_number(row.get("round_trip_net_pnl_usdc"))
            allocated_entry_cost = finite_number(row.get("entry_cost_carried_usdc"))
            if round_trip is not None and allocated_entry_cost is not None:
                return round_trip + allocated_entry_cost
            gross = finite_number(row.get("gross_pnl_usdc"))
            exit_fee = finite_number(row.get("fee_cost_usdc"))
            funding_cost = finite_number(row.get("funding_cost_usdc"))
            if gross is not None and exit_fee is not None and funding_cost is not None:
                return gross - exit_fee - funding_cost
            return None

        return estimated

    def sum_local_paper_cash_deltas(rows: list[dict[str, Any]]) -> tuple[float, bool]:
        total = 0.0
        for row in rows:
            if not isinstance(row, dict) or row.get("status") != "LOCAL_REPLAY":
                continue
            delta = paper_cash_delta_usdc(row)
            if delta is None:
                # Non-strict close/open rows still represent real simulated cash
                # activity. If their movement cannot be reconstructed, equity is
                # unknown; silently omitting the row would overstate confidence.
                action = str(row.get("paper_action_type") or row.get("bot_replay_action") or "").upper()
                if pnl_row_is_non_strict(row) and not any(
                    token in action for token in ("OPEN", "ENTRY", "ADD", "INCREASE", "CLOSE", "REDUCE", "EXIT")
                ):
                    continue
                return total, False
            total += delta
            if not math.isfinite(total):
                return 0.0, False
        return total, True

    def safe_int_env(name: str) -> int | None:
        try:
            value = int(os.environ.get(name, ""))
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    def safe_file_size_mb(path: Path) -> float | None:
        try:
            return round(path.stat().st_size / 1024 / 1024, 3)
        except OSError:
            return None

    def sqlite_path_from_database_url(database_url: str) -> Path | None:
        prefix = "sqlite:///"
        if not str(database_url).startswith(prefix):
            return None
        raw_path = str(database_url)[len(prefix) :]
        if raw_path.startswith("/") and len(raw_path) > 3 and raw_path[2] == ":":
            raw_path = raw_path[1:]
        return Path(raw_path)

    def build_runtime_diagnostics_payload() -> dict[str, Any]:
        equity_sources = Counter(
            str(row.get("source") or "UNKNOWN")
            for row in state.simulation_equity_history
            if isinstance(row, dict)
        )
        db_path = sqlite_path_from_database_url(settings.database_url)
        logs_to_send = Path(settings.logs_dir) / LOGS_TO_SEND_DIRNAME
        active_log_sizes: dict[str, float | None] = {}
        for name in (
            "simulation_snapshot_latest.json",
            "simulation_decisions_latest.jsonl",
            "simulation_decisions_append_only.jsonl",
            "simulation_export_state.json",
            "simulation_resume_pour_chatgpt.md",
        ):
            active_log_sizes[name] = safe_file_size_mb(logs_to_send / name)
        db_size_mb = safe_file_size_mb(db_path) if db_path is not None else None
        wal_size_mb = safe_file_size_mb(Path(str(db_path) + "-wal")) if db_path is not None else None
        legacy_points = int(equity_sources.get("MARK_TO_MARKET", 0))
        fast_points = int(equity_sources.get("FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID", 0))
        return {
            "database_path": str(db_path) if db_path is not None else "",
            "database_size_mb": db_size_mb,
            "database_wal_size_mb": wal_size_mb,
            "database_size_warning": bool(db_size_mb is not None and db_size_mb >= 5_000),
            "logs_to_send_dir": str(logs_to_send),
            "active_log_sizes_mb": active_log_sizes,
            "equity_history_sources": dict(equity_sources.most_common()),
            "legacy_mark_to_market_points": legacy_points,
            "fast_status_points": fast_points,
            "graph_single_writer_ok": legacy_points == 0 or fast_points == 0,
            "graph_authoritative_source": (
                "FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID"
                if fast_points > 0
                else "OVERVIEW_MARK_TO_MARKET_FALLBACK"
            ),
            "notes": (
                "Le graphe live doit etre pilote par /api/simulation/status des que FAST_STATUS existe; "
                "les points MARK_TO_MARKET legacy sont purges au tick rapide suivant."
            ),
        }

    def database_size_bytes() -> int:
        db_path = sqlite_path_from_database_url(settings.database_url)
        if db_path is None:
            return 0
        try:
            return int(db_path.stat().st_size)
        except OSError:
            return 0

    def logs_to_send_dir() -> Path:
        return Path(settings.logs_dir) / LOGS_TO_SEND_DIRNAME

    def _compact_sequence(value: Any, limit: int) -> list[Any]:
        if not isinstance(value, list):
            return []
        return value[: max(0, int(limit))]

    def _compact_mapping_lists(mapping: dict[str, Any], *, limit: int) -> dict[str, Any]:
        compact = dict(mapping)
        for key in (
            "leaders",
            "leaderboard",
            "wallets",
            "entry_deltas",
            "consensus",
            "fresh_opportunities",
            "public_trade_activity",
            "paper_simulations",
            "equity_candles",
            "session_equity_history",
            "latest_deltas",
            "latest_decisions",
        ):
            if isinstance(compact.get(key), list):
                compact[key] = _compact_sequence(compact[key], limit)
        bot = compact.get("bot_simulation")
        if isinstance(bot, dict):
            bot_compact = dict(bot)
            for key in (
                "events",
                "ledger_events",
                "important_events",
                "prefilter_skips",
                "open_positions",
                "closed_positions",
                "accepted_signals",
                "refused_signals",
            ):
                if isinstance(bot_compact.get(key), list):
                    bot_compact[key] = _compact_sequence(bot_compact[key], limit)
            compact["bot_simulation"] = bot_compact
        return compact

    def latest_snapshot_overview_payload(*, limit: int, current_time_ms: int, reason: str) -> dict[str, Any] | None:
        """Serve a bounded read-only snapshot when the runtime DB is too large.

        The dashboard's graph is already driven by the lightweight status route.
        When the SQLite session grows into many GB, rebuilding the full overview
        can block the browser long enough to look like a broken bot. This
        fallback keeps the UI stable and honest by returning the last exported
        simulation snapshot, never fabricated data.
        """

        snapshot_path = logs_to_send_dir() / "simulation_snapshot_latest.json"
        try:
            max_age_ms = max(
                1_000,
                int(calibrated_float_env("HYPERSMART_OVERVIEW_FAST_SNAPSHOT_MAX_AGE_MS", 60_000.0)),
            )
            age_ms = current_time_ms - int(snapshot_path.stat().st_mtime * 1000)
            if age_ms > max_age_ms:
                return None
            raw = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        if not isinstance(raw.get("bot_simulation"), dict) and not isinstance(raw.get("paper_ledger"), dict):
            return None
        compact = _compact_mapping_lists(raw, limit=limit)
        snapshot_created_at_ms = int(snapshot_path.stat().st_mtime * 1000)
        compact["current_time_ms"] = current_time_ms
        compact["overview_fast_snapshot"] = True
        compact["overview_fast_snapshot_reason"] = reason
        compact["overview_snapshot_path"] = str(snapshot_path)
        compact["overview_snapshot_created_at_ms"] = snapshot_created_at_ms
        compact["overview_snapshot_age_ms"] = max(0, current_time_ms - snapshot_created_at_ms)
        compact["overview_cache_hit"] = False
        compact.setdefault("mode", "LOCAL_PAPER_SIMULATION_REAL_HYPERLIQUID_DATA")
        compact.setdefault("paper_mock_usdc_only", True)
        compact.setdefault("read_only", True)
        compact.setdefault("message", "Snapshot runtime compact: donnees reelles deja exportees, aucun PnL invente.")

        # File freshness is not mark freshness. A recently exported snapshot may
        # still contain positions valued with old/unknown prices. The fast
        # status endpoint owns current valuation; without its explicit complete
        # mark proof, expose snapshot values only as historical observations.
        raw_bot = raw.get("bot_simulation")
        bot = compact.get("bot_simulation")
        raw_ledger = raw.get("paper_ledger")
        if isinstance(raw_bot, dict) and isinstance(bot, dict):
            raw_positions = raw_bot.get("open_positions")
            try:
                declared_open_count = int(raw_bot.get("open_local_positions"))
            except (TypeError, ValueError, OverflowError):
                declared_open_count = 0
            observed_open_count = len(raw_positions) if isinstance(raw_positions, list) else 0
            open_count = max(0, declared_open_count, observed_open_count)
            if open_count > 0:
                current_values = {
                    "equity_usdt": bot.get("current_equity_usdt", compact.get("equity", {}).get("current_equity_usdt") if isinstance(compact.get("equity"), dict) else None),
                    "pnl_usdc": bot.get("estimated_net_pnl_usdc"),
                    "unrealized_pnl_usdc": bot.get("unrealized_pnl_usdc"),
                    "open_exposure_usdt": bot.get("open_exposure_usdt"),
                    "recorded_at_ms": snapshot_created_at_ms,
                }
                bot["last_known_snapshot_valuation"] = current_values
                for key in (
                    "current_equity_usdt",
                    "estimated_net_pnl_usdc",
                    "unrealized_pnl_usdc",
                    "open_exposure_usdt",
                    "open_exposure_pct",
                    "free_equity_usdt",
                ):
                    if key in bot:
                        bot[key] = None
                bot["equity_valuation_status"] = "UNAVAILABLE"
                bot["equity_valuation_reason"] = "SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF"
                for position in bot.get("open_positions", []):
                    if isinstance(position, dict):
                        position.update(
                            mark_price=None,
                            mark_age_ms=None,
                            market_mark_available=False,
                            gross_unrealized_pnl_usdc=None,
                            unrealized_pnl_usdc=None,
                            pnl_accounting_status="MARK_UNAVAILABLE",
                        )
                for key in ("equity", "reproduction"):
                    nested = compact.get(key)
                    if not isinstance(nested, dict):
                        continue
                    nested = dict(nested)
                    compact[key] = nested
                    for field in (
                        "current_equity_usdt",
                        "current_pnl_usdc",
                        "estimated_net_pnl_usdc",
                        "unrealized_pnl_usdc",
                        "open_exposure_usdt",
                        "open_exposure_pct",
                        "free_equity_usdt",
                    ):
                        if field in nested:
                            nested[field] = None
                    nested["equity_valuation_status"] = "UNAVAILABLE"
                    nested["equity_valuation_reason"] = "SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF"
                for key in ("paper_ledger",):
                    ledger = compact.get(key)
                    if isinstance(ledger, dict):
                        ledger = dict(ledger)
                        compact[key] = ledger
                        ledger.update(
                            equity_usdc=None,
                            unrealized_pnl_usdc=None,
                            equity_available=False,
                            equity_unavailable_reason="SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF",
                            reconciliation=None,
                        )
                bot_ledger = bot.get("paper_ledger")
                if isinstance(bot_ledger, dict):
                    bot_ledger.update(
                        equity_usdc=None,
                        unrealized_pnl_usdc=None,
                        equity_available=False,
                        equity_unavailable_reason="SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF",
                        reconciliation=None,
                    )
                compact["equity_valuation_status"] = "UNAVAILABLE"
                compact["equity_valuation_reason"] = "SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF"
        elif isinstance(raw_ledger, dict) and isinstance(compact.get("paper_ledger"), dict):
            try:
                open_count = max(0, int(raw_ledger.get("open_positions_count")))
            except (TypeError, ValueError, OverflowError):
                open_count = 0
            if open_count > 0:
                ledger = dict(compact["paper_ledger"])
                ledger["last_known_snapshot_valuation"] = {
                    "equity_usdc": ledger.get("equity_usdc"),
                    "unrealized_pnl_usdc": ledger.get("unrealized_pnl_usdc"),
                    "recorded_at_ms": snapshot_created_at_ms,
                }
                ledger.update(
                    equity_usdc=None,
                    unrealized_pnl_usdc=None,
                    equity_available=False,
                    equity_unavailable_reason="SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF",
                    reconciliation=None,
                )
                compact["paper_ledger"] = ledger
                equity_payload = compact.get("equity")
                if isinstance(equity_payload, dict):
                    equity_payload = dict(equity_payload)
                    for field in ("current_equity_usdt", "current_pnl_usdc", "unrealized_pnl_usdc", "open_exposure_usdt"):
                        if field in equity_payload:
                            equity_payload[field] = None
                    equity_payload["valuation_status"] = "UNAVAILABLE"
                    equity_payload["valuation_reason"] = "SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF"
                    compact["equity"] = equity_payload
                compact["equity_valuation_status"] = "UNAVAILABLE"
                compact["equity_valuation_reason"] = "SNAPSHOT_HAS_NO_FRESH_COMPLETE_MARK_PROOF"
        return compact

    def current_state_fast_overview_payload(*, limit: int, current_time_ms: int, reason: str) -> dict[str, Any]:
        """Build a bounded overview from the live UiState when the DB is huge.

        The browser must not fall back to an old logs snapshot while the live
        status endpoint has fresher paper positions and ledger events. This
        payload intentionally uses only the current in-memory/persisted paper
        state; it performs no DB scan and invents no positions or PnL.
        """

        starting = safe_float(getattr(state, "simulation_starting_equity_usdt", PAPER_EQUITY_USD), PAPER_EQUITY_USD)
        realized = safe_float(getattr(state, "simulation_realized_pnl_usdc", 0.0), 0.0)
        history = getattr(state, "simulation_equity_history", None)
        if not isinstance(history, list):
            history = []
        latest_point = history[-1] if history and isinstance(history[-1], dict) else {}
        raw_positions = list((getattr(state, "simulation_virtual_positions", {}) or {}).values())
        positions: list[dict[str, Any]] = []
        if isinstance(raw_positions, list):
            for row in raw_positions[:limit]:
                if isinstance(row, dict):
                    positions.append(dict(row))
        def finite_value(value: Any) -> float | None:
            if value is None or isinstance(value, bool):
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) else None

        if not raw_positions:
            equity_complete = True
            equity = starting + realized
            pnl = realized
            unrealized = 0.0
            open_exposure = 0.0
            marks_used = 0
            marks_missing = 0
            unavailable_reason = None
        else:
            snapshot_ts = finite_value(latest_point.get("timestamp_ms"))
            age_ms = current_time_ms - int(snapshot_ts) if snapshot_ts is not None and snapshot_ts.is_integer() else None
            equity = finite_value(latest_point.get("current_equity_usdt"))
            pnl = finite_value(latest_point.get("current_pnl_usdc"))
            snapshot_realized = finite_value(latest_point.get("realized_pnl_usdc"))
            unrealized = finite_value(latest_point.get("unrealized_pnl_usdc"))
            open_exposure = finite_value(latest_point.get("open_exposure_usdt"))
            open_count = finite_value(latest_point.get("open_positions"))
            marks_used = finite_value(latest_point.get("market_marks_used"))
            marks_missing = finite_value(latest_point.get("market_marks_missing"))
            equity_complete = (
                latest_point.get("equity_complete") is True
                and latest_point.get("equity_valuation_status") in {None, "COMPLETE"}
                and latest_point.get("source") == "FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID"
                and age_ms is not None
                and 0 <= age_ms <= LIVE_MARKS_MAX_STALE_MS
                and open_count == len(raw_positions)
                and marks_used == len(raw_positions)
                and marks_missing == 0
                and equity is not None
                and pnl is not None
                and snapshot_realized is not None
                and unrealized is not None
                and open_exposure is not None
                and open_exposure >= 0.0
                and abs(pnl - (equity - starting)) <= 0.02
                and abs(pnl - (snapshot_realized + unrealized)) <= 0.02
            )
            if not equity_complete:
                equity = pnl = unrealized = open_exposure = None
                marks_used = 0
                marks_missing = len(raw_positions)
                unavailable_reason = "FRESH_COMPLETE_MARKS_UNAVAILABLE"
            else:
                unavailable_reason = None
        if not equity_complete:
            for row in positions:
                row.update(
                    mark_price=None,
                    mark_age_ms=None,
                    market_mark_available=False,
                    gross_unrealized_pnl_usdc=None,
                    unrealized_pnl_usdc=None,
                    exit_cost_estimate_usdc=None,
                    pnl_accounting_status="MARK_UNAVAILABLE",
                )
        marked = {
            "positions": positions,
            "current_equity_usdt": round(equity, 6) if equity is not None else None,
            "estimated_net_pnl_usdc": round(pnl, 6) if pnl is not None else None,
            "realized_pnl_usdc": round(realized, 6),
            "unrealized_pnl_usdc": round(unrealized, 6) if unrealized is not None else None,
            "known_marked_unrealized_pnl_usdc": round(unrealized, 6) if unrealized is not None else None,
            "open_exposure_usdt": round(open_exposure, 6) if open_exposure is not None else None,
            "equity_complete": equity_complete,
            "equity_unavailable_reason": unavailable_reason,
            "marks_used": int(marks_used or 0),
            "marks_missing": int(marks_missing or 0),
        }
        paper_ledger = _paper_ledger_projection_from_status_state(
            state=state,
            starting_equity_usdt=starting,
            marked=marked,
            current_ms=current_time_ms,
        )
        closed_trade_stats = paper_ledger.get("closed_trade_stats") if isinstance(paper_ledger, dict) else {}
        if not isinstance(closed_trade_stats, dict):
            closed_trade_stats = {}
        ledger_events = getattr(state, "simulation_ledger_events", None)
        if not isinstance(ledger_events, list):
            ledger_events = []
        bot_simulation = {
            "source": "LIVE_UI_STATE_FAST_OVERVIEW",
            "current_equity_usdt": round(equity, 6) if equity is not None else None,
            "estimated_net_pnl_usdc": round(pnl, 6) if pnl is not None else None,
            "realized_net_pnl_usdc": round(realized, 6),
            "unrealized_pnl_usdc": round(unrealized, 6) if unrealized is not None else None,
            "open_exposure_usdt": round(open_exposure, 6) if open_exposure is not None else None,
            "equity_valuation_status": "COMPLETE" if equity_complete else "UNAVAILABLE",
            "equity_valuation_reason": unavailable_reason,
            "open_local_positions": len(raw_positions),
            "open_positions": positions,
            "ledger_events": ledger_events[-max(1, min(limit, 1_000)) :],
            "events": ledger_events[-max(1, min(limit, 1_000)) :],
            "closed_trade_stats": closed_trade_stats,
            "closed_trades": int(closed_trade_stats.get("closed_trades") or 0),
            "winning_trades": int(closed_trade_stats.get("winning_trades") or 0),
            "losing_trades": int(closed_trade_stats.get("losing_trades") or 0),
            "flat_trades": int(closed_trade_stats.get("flat_trades") or 0),
            "winrate_pct": float(closed_trade_stats.get("winrate_pct") or 0.0),
            "paper_ledger": paper_ledger,
            "no_fake_pnl": True,
        }
        payload = {
            "mode": "LOCAL_PAPER_SIMULATION_REAL_HYPERLIQUID_DATA",
            "current_time_ms": current_time_ms,
            "overview_fast_state": True,
            "overview_fast_snapshot": False,
            "overview_fast_snapshot_reason": reason,
            "overview_cache_hit": False,
            "read_only": True,
            "paper_mock_usdc_only": True,
            "paper_ledger": paper_ledger,
            "bot_simulation": bot_simulation,
            "reproduction": bot_simulation,
            "equity": {
                "starting_equity_usdt": round(starting, 6),
                "current_equity_usdt": round(equity, 6) if equity is not None else None,
                "current_pnl_usdc": round(pnl, 6) if pnl is not None else None,
                "realized_pnl_usdc": round(realized, 6),
                "unrealized_pnl_usdc": round(unrealized, 6) if unrealized is not None else None,
                "open_exposure_usdt": round(open_exposure, 6) if open_exposure is not None else None,
                "valuation_status": "COMPLETE" if equity_complete else "UNAVAILABLE",
                "valuation_reason": unavailable_reason,
            },
            "equity_valuation_status": "COMPLETE" if equity_complete else "UNAVAILABLE",
            "equity_valuation_reason": unavailable_reason,
            "counts": {
                "open_virtual_positions": len(positions),
                "reproduced_entries": int(getattr(state, "simulation_reproduced_entries_total", 0) or 0),
                "reproduced_exits": int(getattr(state, "simulation_reproduced_exits_total", 0) or 0),
                "bot_decision_events": len(ledger_events),
            },
            "message": "Vue compacte issue de l'etat runtime vivant; aucun PnL invente.",
        }
        try:
            payload["diagnostic_logs"] = export_simulation_diagnostics(settings, payload)
        except (OSError, RuntimeError, ValueError) as exc:
            payload["diagnostic_logs"] = {"write_warnings": str(exc), "directory_status": "WRITE_FAILED"}
        return payload

    def simulation_max_signal_age_ms() -> int:
        configured = safe_int_env("HYPERSMART_SIMULATION_MAX_SIGNAL_AGE_MS")
        # Keep the simulator selective without starving normal read-only latency.
        # Anything older than 2x this value is hard-skipped before scoring.
        return max(1_000, min(300_000, configured or DEFAULT_SIMULATION_MAX_SIGNAL_AGE_MS))

    def is_live_detected_delta_source(source: str | None) -> bool:
        normalized = str(source or "").lower()
        return any(
            token in normalized
            for token in (
                "hyperliquid_ws:userfills",
                "public_trades_ws",
                "publictradesws",
                "live",
                "stream",
                "websocket",
            )
        )

    def unique_top_wallets(rows: list[TopWallet], *, limit: int) -> list[TopWallet]:
        unique: list[TopWallet] = []
        seen: set[str] = set()
        for row in rows:
            key = row.wallet_address.lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(row)
            if len(unique) >= limit:
                break
        return unique

    def top_wallet_sample_limit(*, multiplier: int = 200, minimum: int = 8_000) -> int:
        """Read enough TopWallet rows before de-duplicating addresses.

        Public-trade discovery can refresh the same high-activity wallet many
        times. If the UI samples only the top 200 rows before de-duping, the
        visible follow pool can collapse to a few dozen unique wallets even
        though thousands were discovered. This keeps the query bounded while
        making the sample proportional to the configured leader target.
        """

        configured = safe_int_env("HYPERSMART_TOP_WALLET_SAMPLE_LIMIT")
        target = max(1, int(settings.copy_trading.top_leaders or 1))
        raw_limit = configured or max(minimum, target * max(1, multiplier))
        return max(target, min(raw_limit, 50_000))

    def build_heikin_ashi_equity_candles(fills: list[Fill], *, max_points: int = 120) -> list[dict[str, Any]]:
        closed_pnl_rows = [
            row
            for row in sorted(fills, key=lambda item: item.exchange_ts or 0)
            if row.closed_pnl is not None
        ]
        if not closed_pnl_rows:
            return []
        if len(closed_pnl_rows) > max_points:
            closed_pnl_rows = closed_pnl_rows[-max_points:]
        candles: list[dict[str, Any]] = []
        equity = 0.0
        previous_ha_open: float | None = None
        previous_ha_close: float | None = None
        for index, row in enumerate(closed_pnl_rows):
            pnl = float(row.closed_pnl or 0.0)
            open_value = equity
            close_value = equity + pnl
            high_value = max(open_value, close_value)
            low_value = min(open_value, close_value)
            ha_close = (open_value + high_value + low_value + close_value) / 4.0
            ha_open = (open_value + close_value) / 2.0 if previous_ha_open is None else (previous_ha_open + previous_ha_close) / 2.0
            ha_high = max(high_value, ha_open, ha_close)
            ha_low = min(low_value, ha_open, ha_close)
            equity = close_value
            previous_ha_open = ha_open
            previous_ha_close = ha_close
            candles.append(
                {
                    "index": index,
                    "wallet_address": row.wallet_address,
                    "coin": row.coin,
                    "timestamp_ms": row.exchange_ts,
                    "pnl_usdc": round(pnl, 6),
                    "equity_open": round(open_value, 6),
                    "equity_close": round(close_value, 6),
                    "ha_open": round(ha_open, 6),
                    "ha_high": round(ha_high, 6),
                    "ha_low": round(ha_low, 6),
                    "ha_close": round(ha_close, 6),
                    "color": "green" if pnl >= 0 else "red",
                    "source": "local_closed_pnl",
                }
            )
        return candles

    def latest_mid_prices_from_snapshot(raw_snapshot: dict[str, Any] | None) -> dict[str, float]:
        if not isinstance(raw_snapshot, dict):
            return {}
        mids: dict[str, float] = {}
        if isinstance(raw_snapshot.get("prices"), dict):
            raw_snapshot = raw_snapshot["prices"]
        for coin, value in raw_snapshot.items():
            try:
                mids[str(coin).upper()] = float(value)
            except (TypeError, ValueError):
                continue
        return mids

    def latest_mark_prices_from_snapshots(
        snapshots: list[MarketSnapshot], *, now_ms: int, max_age_ms: int
    ) -> tuple[dict[str, float], dict[str, str], dict[str, int]]:
        """Merge only fresh market observations, using each WS coin's own event time.

        `publicTradesWS` snapshots are usually fresher but sparse. `allMids`
        snapshots are broader but may be older. A stale/missing/future-dated mark
        is not carried forward as if it were current.
        """

        prices: dict[str, float] = {}
        sources: dict[str, str] = {}
        timestamps: dict[str, int] = {}
        ordered = sorted(
            snapshots,
            key=lambda row: (row.exchange_ts or 0, row.id or 0),
            reverse=True,
        )
        for snapshot in ordered:
            raw = snapshot.raw_json if isinstance(snapshot.raw_json, dict) else {}
            trade_times = raw.get("trade_times_ms") if isinstance(raw.get("trade_times_ms"), dict) else {}
            for coin, price in latest_mid_prices_from_snapshot(raw).items():
                if coin in prices or price <= 0:
                    continue
                if str(snapshot.source or "").lower() == "publictradesws":
                    raw_timestamp = trade_times.get(coin) if trade_times else None
                else:
                    raw_timestamp = snapshot.exchange_ts
                try:
                    timestamp = int(float(raw_timestamp)) if raw_timestamp is not None else 0
                except (TypeError, ValueError, OverflowError):
                    timestamp = 0
                if timestamp <= 0:
                    continue
                age_ms = int(now_ms) - timestamp
                if age_ms < -1_000 or age_ms > max(1, int(max_age_ms)):
                    continue
                prices[coin] = price
                sources[coin] = snapshot.source or "market_snapshot"
                timestamps[coin] = timestamp
        return prices, sources, timestamps

    def _book_level_tuple(level: Any) -> tuple[float, float] | None:
        if isinstance(level, dict):
            price = safe_float(level.get("px", level.get("price")))
            size = safe_float(level.get("sz", level.get("size")))
        elif isinstance(level, (list, tuple)) and len(level) >= 2:
            price = safe_float(level[0])
            size = safe_float(level[1])
        else:
            return None
        if price <= 0 or size <= 0:
            return None
        return (price, size)

    def orderbook_levels_from_raw(raw_json: dict[str, Any] | None) -> tuple[tuple[tuple[float, float], ...], tuple[tuple[float, float], ...]]:
        if not isinstance(raw_json, dict):
            return (), ()
        levels = raw_json.get("levels")
        if not isinstance(levels, list) or len(levels) < 2:
            return (), ()
        raw_bids = levels[0] if isinstance(levels[0], list) else []
        raw_asks = levels[1] if isinstance(levels[1], list) else []
        bids = tuple(item for item in (_book_level_tuple(level) for level in raw_bids) if item is not None)
        asks = tuple(item for item in (_book_level_tuple(level) for level in raw_asks) if item is not None)
        return asks, bids

    def latest_orderbook_levels_from_snapshots(snapshots: list[OrderbookSnapshot]) -> dict[str, dict[str, Any]]:
        books: dict[str, dict[str, Any]] = {}
        ordered = sorted(
            snapshots,
            key=lambda row: (row.exchange_ts or 0, row.id or 0),
            reverse=True,
        )
        for snapshot in ordered:
            coin = str(snapshot.coin or "").upper()
            if not coin or coin in books:
                continue
            asks, bids = orderbook_levels_from_raw(snapshot.raw_json)
            if not asks and not bids:
                continue
            received_at_ms = None
            created_at = snapshot.created_at
            if created_at is not None:
                try:
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=timezone.utc)
                    received_at_ms = int(created_at.timestamp() * 1000)
                except (AttributeError, OSError, OverflowError, ValueError):
                    received_at_ms = None
            books[coin] = {
                "asks": asks,
                "bids": bids,
                "snapshot_id": snapshot.id,
                "exchange_ts": snapshot.exchange_ts,
                "depth_usdc": snapshot.depth_usdc,
                "spread_bps": snapshot.spread_bps,
                "received_at_ms": received_at_ms,
            }
        return books

    def simulation_delta_identity(row: PositionDeltaModel) -> str:
        return delta_identity(row)

    def build_consensus_replay_deltas(
        opportunities: list[FreshOpportunity],
        source_deltas: list[PositionDeltaModel],
        *,
        allow_add_as_entry: bool = False,
        processed_delta_keys: set[str] | None = None,
    ) -> list[PositionDeltaModel]:
        """Convert accepted fresh clusters into local replay-only entry deltas.

        The CLI opportunity engine works at cluster level, while the UI
        simulator replays PositionDeltaModel rows. This bridge keeps those two
        views consistent without creating or suggesting any real order.
        """

        synthetic_rows: list[PositionDeltaModel] = []
        for opportunity in opportunities:
            if opportunity.decision != "ACCEPT_LOCAL_SIMULATION":
                continue
            if opportunity.direction not in {"LONG", "SHORT"}:
                continue
            cluster_source_rows = [
                row
                for row in source_deltas
                if str(row.coin or "").upper() == opportunity.coin.upper()
                and copy_delta_direction(row, copy_delta_action(row)) == opportunity.direction
                and opportunity.first_seen_ms <= delta_event_time_ms(row) <= opportunity.last_seen_ms
            ]
            has_open_action = any(copy_delta_action(row) in {"OPEN_LONG", "OPEN_SHORT"} for row in cluster_source_rows)
            if not has_open_action and not allow_add_as_entry:
                continue
            cluster_source_delta_keys = [simulation_delta_identity(row) for row in cluster_source_rows]
            reference_price = safe_float(opportunity.leader_reference_price or opportunity.current_mid, 0.0)
            if reference_price <= 0:
                continue
            source_exchange_times = [int(row.exchange_ts or 0) for row in cluster_source_rows if int(row.exchange_ts or 0) > 0]
            source_detected_times = [int(row.detected_at_ms or 0) for row in cluster_source_rows if int(row.detected_at_ms or 0) > 0]
            wallet = (opportunity.wallets[0] if opportunity.wallets else "__consensus__").lower()
            notional = max(0.0, safe_float(opportunity.simulated_notional_usdt, 0.0))
            if notional <= 0:
                notional = max(0.0, min(50.0, safe_float(opportunity.total_notional_usdc, 0.0) / max(1, opportunity.wallet_count)))
            if notional <= 0:
                continue
            size = notional / reference_price
            signed_size = size if opportunity.direction == "LONG" else -size
            digest = sha256(
                (
                    f"{opportunity.coin}:{opportunity.direction}:{opportunity.first_seen_ms}:"
                    f"{opportunity.last_seen_ms}:{','.join(opportunity.wallets)}"
                ).encode()
            ).hexdigest()[:48]
            synthetic_rows.append(
                PositionDeltaModel(
                    wallet_address=wallet,
                    coin=opportunity.coin,
                    previous_side="FLAT",
                    new_side=opportunity.direction,
                    previous_size=0.0,
                    current_size=signed_size,
                    new_size=signed_size,
                    delta_size=signed_size,
                    # Keep this at 0: the underlying real rows already carry
                    # the cluster notional used by consensus_snapshot().
                    delta_notional_usdc=0.0,
                    action="OPEN",
                    exchange_ts=max(0, opportunity.first_seen_ms - 1),
                    detected_at_ms=max(0, opportunity.first_seen_ms - 1),
                    source="fresh_opportunity_cluster_local_simulation",
                    side="B" if opportunity.direction == "LONG" else "A",
                    price=reference_price,
                    fill_size=abs(size),
                    delta_type="open_long" if opportunity.direction == "LONG" else "open_short",
                    confidence="high",
                    confidence_score=min(1.0, max(0.5, opportunity.opportunity_score / 100.0)),
                    is_paper_eligible=True,
                    delta_hash=f"op:{digest}",
                    raw_json={
                        "source": "fresh_opportunity_cluster",
                        "decision": opportunity.decision,
                        "wallet_count": opportunity.wallet_count,
                        "wallets": list(opportunity.wallets),
                        "edge_remaining_bps": opportunity.edge_remaining_bps,
                        "copy_degradation_bps": opportunity.copy_degradation_bps,
                        "simulated_notional_usdt": opportunity.simulated_notional_usdt,
                        "cluster_source_delta_keys": cluster_source_delta_keys,
                        "leader_exchange_ts": min(source_exchange_times) if source_exchange_times else None,
                        "leader_detected_ts": max(source_detected_times) if source_detected_times else opportunity.last_seen_ms,
                        "leader_signal_ts": opportunity.last_seen_ms,
                        "research_only": True,
                        "real_order_created": False,
                    },
                )
            )
        return synthetic_rows

    def build_bot_simulation(
        deltas: list[PositionDeltaModel],
        *,
        mid_prices: dict[str, float] | None = None,
        mid_price_sources: dict[str, str] | None = None,
        mid_price_timestamps_ms: dict[str, int] | None = None,
        orderbooks_by_coin: dict[str, dict[str, Any]] | None = None,
        starting_equity_usdt: float = PAPER_EQUITY_USD,
        max_position_notional_usdt: float = 50.0,
        max_open_positions: int = 6,
        max_events: int = 2_000,
        now_timestamp_ms: int | None = None,
        existing_positions: dict[str, dict[str, Any]] | None = None,
        existing_events: list[dict[str, Any]] | None = None,
        processed_delta_keys: set[str] | None = None,
        existing_realized_pnl_usdc: float = 0.0,
        existing_cash_accounting_complete: bool = True,
        existing_entry_costs_paid_usdc: float = 0.0,
        existing_exit_costs_paid_usdc: float = 0.0,
        existing_reproduced_entries_total: int = 0,
        existing_reproduced_exits_total: int = 0,
    ) -> dict[str, Any]:
        """Simulate the bot's local no-money decisions from the incoming leader delta stream.

        This is intentionally a pessimistic local simulator: it follows only fresh
        leader deltas, applies costs, requires measurable edge, and never creates
        an order or a recommendation.
        """

        mid_prices = mid_prices or {}
        mid_price_sources = mid_price_sources or {}
        mid_price_timestamps_ms = mid_price_timestamps_ms or {}
        orderbooks_by_coin = orderbooks_by_coin or {}
        funding_position_fields = (
            "funding_settlements",
            "user_funding_events",
            "userFunding",
            "funding_settlement_source",
            "net_funding_settled",
            "funding_settled_usdt",
            "funding_settlement_evidence_count",
            "funding_settlement_evidence_complete",
            "funding_allocation_invalid",
        )

        def encode_position_key(wallet: str, coin: str, direction: str) -> str:
            return f"{wallet.lower()}|{coin.upper()}|{direction.upper()}"

        def decode_position_key(value: str) -> tuple[str, str, str] | None:
            parts = value.split("|")
            if len(parts) != 3:
                return None
            return parts[0].lower(), parts[1].upper(), parts[2].upper()

        def csv_to_set(value: Any) -> set[str]:
            if not isinstance(value, str) or not value:
                return set()
            return {item.strip().lower() for item in value.split(",") if item.strip()}

        def set_to_csv(values: set[str]) -> str:
            return ",".join(sorted(value.lower() for value in values if value))

        def evidence_hash_for(event: dict[str, Any], *, position_key: tuple[str, str, str], replay_action: str) -> str:
            payload = {
                "delta_key": event.get("delta_key"),
                "wallet_address": event.get("wallet_address"),
                "coin": event.get("coin"),
                "leader_action": event.get("leader_action"),
                "leader_side": event.get("leader_side"),
                "observed_at_ms": event.get("observed_at_ms"),
                "matched_position_key": encode_position_key(*position_key),
                "bot_replay_action": replay_action,
                "leader_price": event.get("leader_price"),
                "edge_remaining_bps": event.get("edge_remaining_bps"),
                "copy_degradation_bps": event.get("copy_degradation_bps"),
                "copied_notional_usdt": event.get("copied_notional_usdt"),
                "paper_action_type": event.get("paper_action_type"),
                "paper_position_instance_id": event.get("paper_position_instance_id"),
                "paper_decision_confidence": event.get("paper_decision_confidence"),
            }
            raw = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
            return "ev:" + sha256(raw.encode("utf-8")).hexdigest()[:24]

        def paper_ref_for(*, replay_action: str, delta_key: str, position_key: tuple[str, str, str]) -> str:
            raw = f"{replay_action}|{delta_key}|{encode_position_key(*position_key)}"
            return "paper:" + sha256(raw.encode("utf-8")).hexdigest()[:20]

        def enrich_replay_evidence(event: dict[str, Any], *, position_key: tuple[str, str, str], replay_action: str) -> None:
            event["simulation_only"] = True
            event["read_only"] = True
            event["external_action"] = False
            event["execution"] = "forbidden"
            event["venue_endpoint"] = None
            event["secret_material_used"] = False
            event["raw_event_hash"] = str(event.get("delta_key") or "")
            event["paper_ref"] = paper_ref_for(
                replay_action=replay_action,
                delta_key=str(event.get("delta_key") or ""),
                position_key=position_key,
            )
            event["evidence_hash"] = evidence_hash_for(event, position_key=position_key, replay_action=replay_action)
            coin_key_for_v9 = str(event.get("coin") or "").upper()
            attach_v9_runtime_diagnostics(
                event,
                current_ms=current_ms,
                all_mids=mid_prices,
                l2_book=(orderbooks_by_coin or {}).get(coin_key_for_v9),
                run_id=f"ui-simulation:{current_ms}",
            )

        current_ms = now_timestamp_ms or now_ms()
        positions: dict[tuple[str, str, str], dict[str, Any]] = {}
        maintenance_events: list[dict[str, Any]] = []
        existing_processed_keys = set(processed_delta_keys or set())
        entry_replay_actions = {
            "PAPER_ENTRY_REPLAYED",
            "PAPER_ADD_REPLAYED",
            "PAPER_JOIN_ADD_AS_ENTRY",
            "PAPER_CONSENSUS_ENTRY_REPLAYED",
            "PAPER_CONSENSUS_ADD_ENTRY_REPLAYED",
            "PAPER_CONSENSUS_ADD_REPLAYED",
        }
        exit_replay_actions = {
            "PAPER_CLOSE_REPLAYED",
            "PAPER_REDUCE_REPLAYED",
            "PAPER_CONSENSUS_CLOSE_REPLAYED",
            "PAPER_CONSENSUS_REDUCE_REPLAYED",
        }
        cash_accounting_complete = bool(existing_cash_accounting_complete)
        accepted_entry_keys = {
            str(row.get("delta_key"))
            for row in (existing_events or [])
            if isinstance(row, dict)
            and row.get("status") == "LOCAL_REPLAY"
            and row.get("bot_replay_action") in entry_replay_actions
            and row.get("delta_key")
        }
        for raw_key, raw_position in (existing_positions or {}).items():
            decoded = decode_position_key(str(raw_key))
            if decoded is None or not isinstance(raw_position, dict):
                continue
            source_delta_key = str(raw_position.get("source_delta_key") or "")
            opened_at_ms = raw_position.get("opened_at_ms")
            if (
                not source_delta_key
                or (source_delta_key not in accepted_entry_keys and source_delta_key not in existing_processed_keys)
                or not opened_at_ms
            ):
                maintenance_events.append(
                    {
                        "delta_key": f"maintenance:drop_orphan:{raw_key}",
                        "wallet_address": raw_position.get("wallet_address") or decoded[0],
                        "coin": raw_position.get("coin") or decoded[1],
                        "leader_action": "MAINTENANCE",
                        "leader_side": raw_position.get("direction") or decoded[2],
                        "observed_at_ms": current_ms,
                        "bot_replay_action": "STATE_CLEANUP",
                        "status": "REFUSED",
                        "estimated_net_pnl_usdc": None,
                        "bot_position_size_after": 0,
                        "reason": "ORPHAN_VIRTUAL_POSITION_DROPPED_NO_ENTRY_LEDGER",
                        "research_only": True,
                        "paper_mode": "PAPER_LOCAL_USDT_ONLY",
                        "simulation_only": True,
                        "read_only": True,
                        "external_action": False,
                        "execution": "forbidden",
                        "venue_endpoint": None,
                        "secret_material_used": False,
                    }
                )
                continue
            positions[decoded] = {
                "size": float(raw_position.get("size") or 0.0),
                "avg_price": float(raw_position.get("avg_price") or 0.0),
                "entry_costs": float(raw_position.get("entry_costs") or 0.0),
                "highest_price": float(raw_position.get("highest_price") or raw_position.get("avg_price") or 0.0),
                "lowest_price": float(raw_position.get("lowest_price") or raw_position.get("avg_price") or 0.0),
                "opened_at_ms": float(opened_at_ms or current_ms),
                "last_update_at_ms": float(raw_position.get("last_update_at_ms") or opened_at_ms or current_ms),
                "source_delta_key": source_delta_key,
                "paper_position_instance_id": (
                    str(raw_position.get("paper_position_instance_id") or "")
                    or paper_position_instance_id(
                        encode_position_key(*decoded), source_delta_key, opened_at_ms
                    )
                ),
                "paper_decision_confidence": (
                    raw_position.get("paper_decision_confidence")
                    if raw_position.get("paper_decision_confidence") is not None
                    else next(
                        (
                            decision_confidence_from_event(row)
                            for row in (existing_events or [])
                            if isinstance(row, dict)
                            and str(row.get("delta_key") or "") == source_delta_key
                        ),
                        None,
                    )
                ),
                "position_mode": str(raw_position.get("position_mode") or "SINGLE_LEADER"),
                "leader_wallets_csv": str(raw_position.get("leader_wallets_csv") or decoded[0]),
                "closed_wallets_csv": str(raw_position.get("closed_wallets_csv") or ""),
                "seen_cluster_ids_csv": str(raw_position.get("seen_cluster_ids_csv") or ""),
                "last_cluster_id": str(raw_position.get("last_cluster_id") or ""),
                "last_replay_action": str(raw_position.get("last_replay_action") or ""),
                "last_evidence_hash": str(raw_position.get("last_evidence_hash") or ""),
                "last_paper_ref": str(raw_position.get("last_paper_ref") or ""),
                "last_v9_decision": str(raw_position.get("last_v9_decision") or ""),
                "last_v9_evidence_hash": str(raw_position.get("last_v9_evidence_hash") or ""),
                "last_v9_reasons": raw_position.get("last_v9_reasons") or [],
                "last_reduce_fraction": float(raw_position.get("last_reduce_fraction") or 0.0),
                "last_notional_closed_usdt": float(raw_position.get("last_notional_closed_usdt") or 0.0),
                "entry_count": int(raw_position.get("entry_count") or 0),
                "increase_count": int(raw_position.get("increase_count") or 0),
                "reduce_count": int(raw_position.get("reduce_count") or 0),
            }
            for field in funding_position_fields:
                if field in raw_position:
                    positions[decoded][field] = raw_position[field]
        ledger_events: list[dict[str, Any]] = [
            dict(row)
            for row in (existing_events or [])
            if isinstance(row, dict)
        ]
        if maintenance_events:
            ledger_events.extend(maintenance_events)
        initial_ledger_length = len(ledger_events)
        processed_keys = set(existing_processed_keys)
        filter_diagnostics: Counter[str] = Counter()
        fresh_entry_diagnostics: Counter[str] = Counter()
        prefilter_skips: list[dict[str, Any]] = []
        # Coût round-trip réaliste Hyperliquid: ~4.5 bps taker + petit spread/slippage par côté.
        # 12 bps/côté (=24 round-trip) saignait artificiellement le PnL sur beaucoup de trades.
        # 6 bps/côté (=12 round-trip) est réaliste et honnête (pas de triche, juste pas exagéré).
        cost_bps = 6.0
        # LEVIER perp (réalisme Hyperliquid): la "mise" desired_notional est la MARGE bloquée,
        # et la position contrôle margin*leverage de notionnel. Le PnL = taille*Δprix porte donc
        # sur le notionnel LEVERAGÉ (un mouvement de 1% sur 100$ de marge à 5x = ~5$, pas 1$),
        # les frais aussi (sur le notionnel réel), et l'exposition/cash reste comptée en MARGE
        # (les plafonds protègent toujours les 1000$). Defaut 1x pour éviter qu'une
        # session sans variable d'environnement amplifie artificiellement le PnL.
        simulation_leverage = PAPER_LEVERAGE
        min_edge_required_bps = max(
            1.0,
            calibrated_float_env("HYPERSMART_SIMULATION_MIN_EDGE_BPS", DEFAULT_SIMULATION_MIN_EDGE_BPS),
        )
        max_signal_age_ms = simulation_max_signal_age_ms()
        consensus_window_ms = min(4_000, max_signal_age_ms)
        realtime_score_config = RealtimeCopyRiskConfig(
            min_edge_required_bps=min_edge_required_bps,
            fee_bps=4.0,
            spread_bps=3.0,
            slippage_bps=5.0,
            max_signal_age_ms=max_signal_age_ms,
            min_liquidity_score=calibrated_float_env(
                "HYPERSMART_SIMULATION_MIN_LIQUIDITY_SCORE",
                DEFAULT_SIMULATION_MIN_LIQUIDITY_SCORE,
            ),
            max_copy_degradation_bps=calibrated_float_env(
                "HYPERSMART_SIMULATION_MAX_COPY_DEGRADATION_BPS",
                DEFAULT_SIMULATION_MAX_COPY_DEGRADATION_BPS,
            ),
            max_price_deviation_bps=calibrated_float_env("HYPERSMART_SIMULATION_MAX_PRICE_DEVIATION_BPS", 8.0),
            starting_equity_usdt=min(PAPER_EQUITY_USD, max(0.0, starting_equity_usdt)),
            max_position_notional_usdt=min(MAX_GROSS_EXPOSURE_USD, max(0.0, max_position_notional_usdt)),
            max_total_exposure_usdt=min(
                MAX_GROSS_EXPOSURE_USD,
                max(0.0, starting_equity_usdt + float(existing_realized_pnl_usdc or 0.0)),
            ),
            single_wallet_min_edge_required_bps=calibrated_float_env(
                "HYPERSMART_SINGLE_WALLET_MIN_EDGE_BPS",
                DEFAULT_SIMULATION_SINGLE_WALLET_MIN_EDGE_BPS,
            ),
        )
        v9_pipeline_authoritative = str(os.environ.get("HYPERSMART_V9_PIPELINE_AUTHORITATIVE", "0")).lower() in {"1", "true", "yes"}
        min_reduce_notional_usdt = max(
            0.0,
            calibrated_float_env("HYPERSMART_MIN_REDUCE_NOTIONAL_USDT", 0.0),
        )
        reduce_max_signal_age_ms = int(
            max(
                1_000,
                min(
                    max_signal_age_ms * 10,
                    calibrated_float_env("HYPERSMART_REDUCE_MAX_SIGNAL_AGE_MS", float(max_signal_age_ms)),
                ),
            )
        )
        chronological = sorted(deltas, key=delta_event_time_ms)
        entry_rows_by_coin_direction: dict[tuple[str, str], list[PositionDeltaModel]] = defaultdict(list)
        for indexed_row in chronological:
            indexed_action = copy_delta_action(indexed_row)
            indexed_direction = copy_delta_direction(indexed_row, indexed_action)
            if indexed_direction in {"LONG", "SHORT"} and indexed_action in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"}:
                entry_rows_by_coin_direction[(indexed_row.coin.upper(), indexed_direction)].append(indexed_row)

        def copy_signal_time_ms(row: PositionDeltaModel) -> int:
            return copy_candidate_signal_time_ms(row)

        def record_prefilter_skip(
            row: PositionDeltaModel,
            *,
            reason: str,
            action: str | None = None,
            direction: str | None = None,
            signal_time_ms: int | None = None,
            detail: str | None = None,
        ) -> None:
            if len(prefilter_skips) >= 200:
                return
            signal_time = int(signal_time_ms or copy_signal_time_ms(row) or 0)
            exchange_time = int(row.exchange_ts or 0)
            detected_time = int(row.detected_at_ms or 0)
            prefilter_skips.append(
                {
                    "delta_key": simulation_delta_identity(row),
                    "wallet_address": row.wallet_address,
                    "coin": row.coin,
                    "leader_action": action or copy_delta_action(row),
                    "leader_side": direction or copy_delta_direction(row, action or copy_delta_action(row)),
                    "reason": reason,
                    "detail": detail or "",
                    "source": row.source,
                    "exchange_ts": exchange_time or None,
                    "detected_at_ms": detected_time or None,
                    "signal_time_ms": signal_time or None,
                    "signal_age_ms": max(0, current_ms - signal_time) if signal_time > 0 else None,
                    "max_signal_age_ms": max_signal_age_ms,
                    "hard_stale_limit_ms": hard_stale_signal_limit_ms(max_signal_age_ms),
                    "price": row.price,
                    "delta_notional_usdc": row.delta_notional_usdc,
                    "research_only": True,
                    "execution": "forbidden",
                }
            )

        def current_open_exposure_usdt() -> float:
            # Exposure measured in MARGIN (capital deployed): position["size"] is the LEVERAGED
            # coin quantity, so divide the leveraged notional back by the leverage to get margin.
            return sum(abs(position["size"] * position["avg_price"]) for position in positions.values()) / simulation_leverage

        def new_realized_net_pnl_so_far() -> float:
            nonlocal cash_accounting_complete
            total, complete = sum_local_paper_cash_deltas(ledger_events[initial_ledger_length:])
            cash_accounting_complete = cash_accounting_complete and complete
            return total

        def simulated_equity_so_far() -> float:
            return starting_equity_usdt + float(existing_realized_pnl_usdc or 0.0) + new_realized_net_pnl_so_far()

        def available_paper_equity_usdt() -> float:
            if not cash_accounting_complete:
                return 0.0
            if abs(float(starting_equity_usdt) - PAPER_EQUITY_USD) > 1e-9:
                return 0.0
            equity = simulated_equity_so_far()
            history = getattr(state, "simulation_equity_history", None) or []
            if history and isinstance(history[-1], dict):
                equity = min(equity, safe_float(history[-1].get("current_equity_usdt"), equity))
            if not math.isfinite(equity):
                return 0.0
            return min(PAPER_EQUITY_USD, max(0.0, equity))

        def recent_paper_return_fractions(*, limit: int = 80) -> list[float]:
            returns: list[float] = []
            denominator = max(1.0, float(starting_equity_usdt or PAPER_EQUITY_USD))
            for item in ledger_events[-limit:]:
                if not isinstance(item, dict) or item.get("status") != "LOCAL_REPLAY":
                    continue
                if pnl_row_is_non_strict(item):
                    continue
                pnl_value = item.get("estimated_net_pnl_usdc")
                if pnl_value is None:
                    continue
                try:
                    returns.append(float(pnl_value) / denominator)
                except (TypeError, ValueError):
                    continue
            return returns

        def recent_confidence_samples(*, limit: int = 120) -> list[tuple[float, bool]]:
            return closed_confidence_samples(ledger_events, limit=limit)

        # BUG CORRIGE (audit calibrage 2026-07-11) -- CLIQUET IRREVERSIBLE, EN DUR, NON CONFIGURABLE.
        # Anciennes valeurs : coin = max(0.35, equity*0.0005) = 0.50 $ ; leader = 0.35 $.
        # Or `adaptive_session_risk_reason` BANNIT DEFINITIVEMENT un coin des que son PnL de session
        # atteint -4x ce seuil (soit -2.00 $) et un leader a -1.40 $ -- pour TOUTE la session, sans
        # aucun retour en arriere possible. Avec un notional de 500 $ (marge 50 x levier 10), UNE
        # SEULE perte normale (2 a 6 $) suffisait a bannir a la fois le coin ET le leader.
        # Sur un run de 48 h : apres quelques pertes, plus aucun coin ni aucun leader n'est eligible
        # -> "le serveur n'ouvre plus rien". Le cliquet ne se rouvre jamais.
        # On garde le garde-fou (re-perdre sur un coin/leader toxique est une vraie erreur), mais
        # calibre a l'echelle REELLE des positions, et rendu configurable.
        coin_loss_cooldown_usdc = max(
            0.0,
            calibrated_float_env(
                "HYPERSMART_COIN_SESSION_LOSS_COOLDOWN_USDC",
                max(15.0, starting_equity_usdt * 0.015),  # 1.5 % du capital ~ 3 vraies pertes
            ),
        )
        leader_loss_cooldown_usdc = max(
            0.0,
            calibrated_float_env(
                "HYPERSMART_LEADER_SESSION_LOSS_COOLDOWN_USDC",
                max(12.0, starting_equity_usdt * 0.012),  # 1.2 % du capital
            ),
        )

        def session_pnl_for(*, coin: str | None = None, wallet: str | None = None) -> float:
            nonlocal cash_accounting_complete
            pnl = 0.0
            wallet_lower = wallet.lower() if wallet else None
            coin_upper = coin.upper() if coin else None
            for item in ledger_events:
                if item.get("status") != "LOCAL_REPLAY":
                    continue
                if pnl_row_is_non_strict(item):
                    continue
                if coin_upper and str(item.get("coin") or "").upper() != coin_upper:
                    continue
                if wallet_lower and str(item.get("wallet_address") or "").lower() != wallet_lower:
                    continue
                cash_delta = paper_cash_delta_usdc(item)
                if cash_delta is None:
                    cash_accounting_complete = False
                    continue
                pnl += cash_delta
            return pnl

        def _top_negative_buckets(field_name: str) -> tuple[tuple[str, float], ...]:
            nonlocal cash_accounting_complete
            buckets: dict[str, float] = defaultdict(float)
            for item in ledger_events:
                if item.get("status") != "LOCAL_REPLAY":
                    continue
                if pnl_row_is_non_strict(item):
                    continue
                key_value = item.get(field_name)
                if not key_value:
                    continue
                cash_delta = paper_cash_delta_usdc(item)
                if cash_delta is None:
                    cash_accounting_complete = False
                    continue
                buckets[str(key_value).upper() if field_name == "coin" else str(key_value).lower()] += cash_delta
            return tuple(
                sorted(
                    ((key, round(value, 6)) for key, value in buckets.items() if value < 0.0),
                    key=lambda row: row[1],
                )[:5]
            )

        def session_entry_risk_context() -> SessionEntryRiskContext:
            local_events = [
                item
                for item in ledger_events
                if isinstance(item, dict) and item.get("status") == "LOCAL_REPLAY"
            ]
            pnl_values: list[float] = []
            fees_paid = float(existing_entry_costs_paid_usdc or 0.0) + float(existing_exit_costs_paid_usdc or 0.0)
            stale_count = 0
            edge_bad_count = 0
            edge_sentinel_count = 0
            orphan_count = 0
            for item in local_events:
                is_close = item.get("bot_replay_action") in exit_replay_actions
                pnl_value = item.get("round_trip_net_pnl_usdc")
                if pnl_value is None:
                    pnl_value = item.get("estimated_net_pnl_usdc")
                if is_close and not pnl_row_is_non_strict(item) and pnl_value is not None:
                    try:
                        pnl = float(pnl_value)
                    except (TypeError, ValueError):
                        pnl = float("nan")
                    if math.isfinite(pnl):
                        pnl_values.append(pnl)
                reason_text = str(item.get("reason") or "").upper()
                if "STALE" in reason_text or "TOO_OLD" in reason_text:
                    stale_count += 1
                if "EDGE" in reason_text and ("LOW" in reason_text or "SMALL" in reason_text):
                    edge_bad_count += 1
                if safe_float(item.get("edge_remaining_bps"), 0.0) <= -9_000:
                    edge_sentinel_count += 1
                if "NO_MATCHING_PAPER_POSITION_FOR_CLOSE" in reason_text:
                    orphan_count += 1
            for item in ledger_events[initial_ledger_length:]:
                if not isinstance(item, dict) or item.get("status") != "LOCAL_REPLAY":
                    continue
                try:
                    fees_paid += float(item.get("fee_cost_usdc") or 0.0)
                except (TypeError, ValueError):
                    _noter_echec("hl_observer/ui/routes.py:1160")
            net_pnl = simulated_equity_so_far() - float(starting_equity_usdt or 0.0)
            positive = sum(1 for value in pnl_values if value > 0.0)
            negative = sum(1 for value in pnl_values if value < 0.0)
            gross_profit = sum(value for value in pnl_values if value > 0.0)
            gross_loss = abs(sum(value for value in pnl_values if value < 0.0))
            gross_before_cost = max(0.0, net_pnl + fees_paid)
            if gross_before_cost > 0.0:
                fee_drag_ratio = fees_paid / gross_before_cost
            elif fees_paid > 0.0:
                fee_drag_ratio = 999.0
            else:
                fee_drag_ratio = 0.0
            min_fee_drag_events = int(calibrated_float_env("HYPERSMART_ENTRY_GUARD_MIN_ACCEPTED_EVENTS", 3.0))
            if len(local_events) < max(1, min_fee_drag_events):
                fee_drag_ratio = 0.0
            consecutive_losses = 0
            for value in reversed(pnl_values):
                if value < 0.0:
                    consecutive_losses += 1
                elif value > 0.0:
                    break
            return SessionEntryRiskContext(
                net_pnl_usdc=round(net_pnl, 6),
                total_decisions=len(ledger_events),
                accepted=len(local_events),
                negative_events=negative,
                positive_events=positive,
                fee_drag_ratio=round(fee_drag_ratio, 8),
                stale_reason_count=stale_count,
                edge_negative_count=edge_bad_count,
                edge_sentinel_count=edge_sentinel_count,
                orphan_close_count=orphan_count,
                profit_factor_net=(gross_profit / gross_loss) if gross_loss > 0.0 else (1.0 if gross_profit == 0.0 else 999.0),
                consecutive_losses=consecutive_losses,
                top_losing_coins=_top_negative_buckets("coin"),
                top_losing_wallets=_top_negative_buckets("wallet_address"),
            )

        def adaptive_session_risk_reason(row: PositionDeltaModel, metrics: dict[str, float | int | str]) -> str | None:
            if not cash_accounting_complete:
                return "PAPER_CASH_ACCOUNTING_INCOMPLETE"
            coin_pnl = session_pnl_for(coin=row.coin)
            wallet_pnl = session_pnl_for(wallet=row.wallet_address)
            consensus_wallets = int(metrics.get("consensus_wallets") or 0)
            edge_remaining_bps = safe_float(metrics.get("edge_remaining_bps"), -9999.0)
            min_edge = safe_float(getattr(realtime_score_config, "min_edge_required_bps", min_edge_required_bps), min_edge_required_bps)
            # EDGE_NON_FABRIQUE: c'est un SEUIL, pas une valeur d'edge. On ne PREDIT rien ici : on
            # exige une barre PLUS HAUTE que le plancher pour re-rentrer apres des pertes. Une
            # barre se choisit (politique de risque) ; une valeur d'edge se MESURE. Les deux
            # portent le suffixe _edge_bps, mais ce ne sont pas la meme chose.
            strong_recovery_edge_bps = min_edge + (10.0 if consensus_wallets >= 3 else 18.0)
            severe_coin_loss = coin_pnl <= -(coin_loss_cooldown_usdc * 4.0)
            severe_leader_loss = wallet_pnl <= -(leader_loss_cooldown_usdc * 4.0)
            if severe_coin_loss:
                return "COIN_SESSION_LOSS_COOLDOWN"
            if severe_leader_loss:
                return "LEADER_SESSION_LOSS_COOLDOWN"
            if coin_pnl <= -coin_loss_cooldown_usdc and edge_remaining_bps < strong_recovery_edge_bps:
                return "COIN_SESSION_LOSS_REQUIRES_STRONGER_EDGE"
            if wallet_pnl <= -leader_loss_cooldown_usdc and edge_remaining_bps < strong_recovery_edge_bps:
                return "LEADER_SESSION_LOSS_REQUIRES_STRONGER_EDGE"
            return None

        def consensus_snapshot(row: PositionDeltaModel, direction: str) -> dict[str, Any]:
            observed_at = delta_event_time_ms(row)
            if observed_at <= 0:
                wallet = row.wallet_address.lower()
                return {
                    "wallet_count": 1,
                    "wallets": {wallet},
                    "wallets_csv": wallet,
                    "first_seen_ms": 0,
                    "last_seen_ms": 0,
                    "total_notional_usdc": abs(safe_float(row.delta_notional_usdc, 0.0)),
                    "median_reference_price": safe_float(row.price, 0.0),
                    "cluster_id": f"{row.coin.upper()}:{direction}:unknown",
                }
            start_at = observed_at - consensus_window_ms
            end_at = observed_at + consensus_window_ms
            candidates = entry_rows_by_coin_direction.get((row.coin.upper(), direction), [])
            matched_rows = [
                item
                for item in candidates
                if start_at <= delta_event_time_ms(item) <= end_at
            ]
            wallets = {
                item.wallet_address.lower()
                for item in matched_rows
            }
            if not wallets:
                wallets = {row.wallet_address.lower()}
                matched_rows = [row]
            first_seen = min((delta_event_time_ms(item) for item in matched_rows), default=observed_at)
            last_seen = max((delta_event_time_ms(item) for item in matched_rows), default=observed_at)
            notionals = [abs(safe_float(item.delta_notional_usdc, 0.0)) for item in matched_rows]
            prices = sorted(safe_float(item.price, 0.0) for item in matched_rows if safe_float(item.price, 0.0) > 0)
            median_price = prices[len(prices) // 2] if prices else safe_float(row.price, 0.0)
            return {
                "wallet_count": max(1, len(wallets)),
                "wallets": wallets,
                "wallets_csv": set_to_csv(wallets),
                "first_seen_ms": first_seen,
                "last_seen_ms": last_seen,
                "total_notional_usdc": round(sum(notionals), 6),
                "median_reference_price": round(median_price, 8),
                "cluster_id": f"{row.coin.upper()}:{direction}:{first_seen}",
            }

        def consensus_wallet_count(row: PositionDeltaModel, direction: str) -> int:
            return int(consensus_snapshot(row, direction)["wallet_count"])

        def position_key_for_row(
            row: PositionDeltaModel,
            direction: str,
            action: str,
            metrics: dict[str, float | int | str] | None = None,
        ) -> tuple[str, str, str]:
            wallet_key = (row.wallet_address.lower(), row.coin.upper(), direction)
            if action in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"}:
                if int((metrics or {}).get("consensus_wallets") or 0) >= 2:
                    return ("__consensus__", row.coin.upper(), direction)
                return wallet_key
            if action in {"REDUCE", "CLOSE_LONG", "CLOSE_SHORT"}:
                if wallet_key in positions:
                    return wallet_key
                consensus_key = ("__consensus__", row.coin.upper(), direction)
                previous = positions.get(consensus_key)
                if previous is not None:
                    leader_wallets = csv_to_set(previous.get("leader_wallets_csv"))
                    if not leader_wallets or row.wallet_address.lower() in leader_wallets:
                        return consensus_key
            return wallet_key

        def opportunity_metrics(row: PositionDeltaModel, direction: str) -> dict[str, float | int | str]:
            leader_event_at = copy_signal_time_ms(row)
            exchange_at = int(row.exchange_ts or 0)
            detected_at = int(row.detected_at_ms or 0)
            raw_json = row.raw_json if isinstance(row.raw_json, dict) else {}
            if row.source == "fresh_opportunity_cluster_local_simulation":
                exchange_at = int(raw_json.get("leader_exchange_ts") or exchange_at or 0)
                detected_at = int(raw_json.get("leader_detected_ts") or detected_at or 0)
                leader_event_at = int(raw_json.get("leader_signal_ts") or detected_at or leader_event_at or 0)
            age_ms = max(0, current_ms - leader_event_at) if leader_event_at > 0 else max_signal_age_ms
            consensus = consensus_snapshot(row, direction)
            consensus_count = int(consensus["wallet_count"])
            confidence = max(0.0, min(1.0, float(row.confidence_score or 0.5)))
            # 🔴 4e EDGE FABRIQUE, trouve le 13/07 par l'invariant de G2.
            #
            # Ici vivait : `18.0 + confidence * 34.0 + min(24.0, (consensus_count - 1) * 8.0)`.
            # Trois constantes magiques. Aucune mesure. Q1 avait remplace TROIS formules de ce
            # genre (fresh_opportunity, wallet_mirror_runtime, ws_price_discrepancy) -- et celle-ci
            # a survecu, sur le chemin d'entree du simulateur LIVE. C'est P2-3 (#310) prouve : les
            # deux chemins d'edge coexistaient bien.
            #
            # Desormais l'edge VIENT DE LA TABLE MESUREE (hl_observer.edge.edge_source, Q1), sans
            # aucun repli sur une formule. Non mesure => 0.0 => le gate d'edge minimum refuse.
            # Deny-by-default : l'absence de mesure n'autorise rien.
            _edge_mesure = edge_brut(
                coin=str(row.coin or ""),
                direction=str(direction or ""),
                signal_age_ms=float(age_ms),
                leader_score=confidence * 100.0,
                consensus_wallets=float(consensus_count),
                signal_ms=float(leader_event_at or 0),
                strategie="COPY",
                formule_de_secours=None,
            )
            leader_expected_edge_bps = (
                float(_edge_mesure.valeur_bps)
                if (_edge_mesure.utilisable and _edge_mesure.valeur_bps is not None)
                else 0.0
            )
            leader_edge_source = "TABLE_MESUREE" if _edge_mesure.utilisable else str(_edge_mesure.raison)
            leader_size = abs(float(row.delta_size or row.fill_size or 0.0))
            leader_notional = abs(float(row.delta_notional_usdc or (leader_size * float(row.price or 0.0))))
            cluster_notional = max(leader_notional, safe_float(consensus.get("total_notional_usdc"), 0.0))
            # Market-based liquidity (fix 2026-07-03): the old proxy
            # max(0.2, min(1.0, fill_notional / 2500)) scored the *size of the
            # copied fill*, not the market. Small whale clips on BTC/ETH/SOL
            # were mass-refused as LIQUIDITY_TOO_LOW while big fills on thin
            # coins passed. resolve_realtime_liquidity_score() scores the
            # market tier first and only lets notional evidence raise it.
            liquidity_score = resolve_realtime_liquidity_score(
                coin=str(row.coin or ""),
                leader_notional_usdc=leader_notional,
                cluster_notional_usdc=cluster_notional,
                consensus_wallets=consensus_count,
            )
            coin_key = str(row.coin or "").upper()
            current_mid = mid_prices.get(coin_key)
            current_mid_source = mid_price_sources.get(coin_key)
            current_mid_ts = mid_price_timestamps_ms.get(coin_key)
            quote_agreement: bool | None = None
            quote_deviation_bps: float | None = None
            quote_spread_bps: float | None = None
            quote_book_age_ms: int | None = None
            quote_mark_age_ms: int | None = None
            quote_max_age_ms = max(
                1,
                int(calibrated_float_env("HYPERSMART_V12_MARKET_MAX_AGE_MS", 30_000.0)),
            )
            quote_book = orderbooks_by_coin.get(coin_key)
            if current_mid is not None and current_mid_ts is not None and quote_book is not None:
                try:
                    bid = float(quote_book["bids"][0][0])
                    ask = float(quote_book["asks"][0][0])
                    book_ts = int(quote_book.get("received_at_ms") or 0)
                    mid_ts = int(current_mid_ts)
                    mid_age = int(now_timestamp_ms or 0) - mid_ts
                    book_age = int(now_timestamp_ms or 0) - book_ts
                    quote_mark_age_ms = mid_age
                    quote_book_age_ms = book_age
                    if (
                        bid > 0.0
                        and ask > bid
                        and book_ts > 0
                        and -1_000 <= mid_age <= quote_max_age_ms
                        and -1_000 <= book_age <= quote_max_age_ms
                    ):
                        book_mid = (bid + ask) / 2.0
                        midpoint = (float(current_mid) + book_mid) / 2.0
                        deviation_bps = abs(float(current_mid) - book_mid) / midpoint * 10_000.0
                        spread_bps = (ask - bid) / book_mid * 10_000.0
                        if math.isfinite(deviation_bps) and math.isfinite(spread_bps):
                            quote_deviation_bps = round(deviation_bps, 6)
                            quote_spread_bps = round(spread_bps, 6)
                            quote_agreement = deviation_bps <= calibrated_float_env(
                                "HYPERSMART_V12_MARK_BOOK_MAX_DEVIATION_BPS", 5.0
                            )
                except (KeyError, IndexError, TypeError, ValueError, OverflowError, ZeroDivisionError):
                    quote_agreement = None
            leader_reference_price = safe_float(consensus.get("median_reference_price"), float(row.price or 0.0))
            score = score_realtime_copy_candidate(
                RealtimeCopyScoreInput(
                    action_type=copy_delta_action(row),
                    direction=direction,
                    leader_expected_edge_bps=leader_expected_edge_bps,
                    leader_consistency_factor=0.72 + confidence * 0.28,
                    signal_age_ms=age_ms,
                    consensus_wallets=consensus_count,
                    liquidity_score=liquidity_score,
                    leader_score=confidence * 100.0,
                    leader_reference_price=leader_reference_price,
                    current_mid=current_mid,
                    leader_notional_usdt=cluster_notional / max(1, consensus_count),
                    current_open_exposure_usdt=current_open_exposure_usdt(),
                    current_open_positions=len(positions),
                    max_open_positions=max_open_positions,
                    available_equity_usdt=available_paper_equity_usdt(),
                    coin=str(row.coin),   # V26 L1 : active les vetos funding/tendance par marché
                    leader_wallet=str(getattr(row, 'wallet_address', '') or ''),  # V26 L6 : Kelly par leader
                    # #594 : le scoreur interroge lui-même la porte Q1. Sans cet horodatage, il ne
                    # peut pas vérifier que la table a été construite AVANT ce signal (anti-lookahead).
                    signal_ms=float(leader_event_at or 0) or None,
                ),
                config=realtime_score_config,
            )
            decision_reason = (
                "EDGE_OK_FOR_LOCAL_SIMULATION"
                if score.accepted
                else "|".join(score.refusal_reasons or ["REJECT_NO_TRADE"])
            )
            # V12 unified gate: shadow when non-authoritative, otherwise an intersection
            # requiring fresh mark/book evidence; it can only reject the primary score.
            try:
                from hl_observer.signals.copy_decision import (
                    CopyInputs as _V12In,
                )
                from hl_observer.signals.copy_decision import (
                    evaluate_copy_candidate as _v12_eval,
                )
                _v12 = _v12_eval(_V12In(
                    source_usable=(
                        current_mid is not None
                        and current_mid_ts is not None
                        and current_mid_source in {"allMids", "publicTradesWS"}
                    ),
                    quotes_agree=quote_agreement,
                    mid_available=current_mid is not None,
                    signal_age_ms=int(age_ms) if age_ms is not None else None,
                    max_signal_age_ms=int(getattr(realtime_score_config, "max_signal_age_ms", 30000) or 30000),
                    liquidity_score=float(liquidity_score) if liquidity_score is not None else None,
                    min_liquidity_score=float(getattr(realtime_score_config, "min_liquidity_score", 0.0) or 0.0),
                    spread_bps=quote_spread_bps,
                    max_spread_bps=20.0,
                    net_edge_bps=float(score.edge_remaining_bps) if score.edge_remaining_bps is not None else None,
                    min_edge_bps=float(getattr(realtime_score_config, "min_edge_required_bps", 0.0) or 0.0),
                ))
                _v12_accepted, _v12_reason = _v12.accepted, _v12.reason_code
            except Exception:
                _v12_accepted, _v12_reason = None, None
                if calibrated_bool_env("HYPERSMART_V12_GATE_AUTHORITATIVE", False):
                    decision_reason = "REJECT_V12_GATE_UNAVAILABLE"
            # V12 promotion (opt-in): when HYPERSMART_V12_GATE_AUTHORITATIVE=1, the unified
            # gate becomes BINDING as a stricter intersection — a candidate survives only if
            # BOTH the realtime score AND the unified gate accept. This can only *reduce*
            # trades (cleaner), never open new ones. Default OFF => pure shadow (unchanged
            # behavior), so the engine can never be broken by flipping this on.
            try:
                from hl_observer.signals.gate_promotion import merge_authoritative_decision as _v12_promote
                decision_reason = _v12_promote(
                    score_reason=decision_reason,
                    v12_accepted=_v12_accepted,
                    v12_reason=_v12_reason,
                    authoritative=calibrated_bool_env("HYPERSMART_V12_GATE_AUTHORITATIVE", False),
                )
            except Exception:
                _noter_echec("hl_observer/ui/routes.py:1415")
                if calibrated_bool_env("HYPERSMART_V12_GATE_AUTHORITATIVE", False):
                    decision_reason = "REJECT_V12_GATE_UNAVAILABLE"
            # V13 shadow wiring: dormant quant modules (whale-fill / vol-regime / ranker /
            # streak-sizing / multi-TF bias) computed in SHADOW — exposed for the dashboard
            # and ledger, NEVER decides alone (context_only). Guarded: any failure -> {} so
            # the engine is never broken. Promotion to authoritative is a later explicit step.
            try:
                from hl_observer.signals.shadow_wiring import compute_shadow_signals as _v13_shadow
                _v13 = _v13_shadow(
                    action_type=copy_delta_action(row),
                    coin=str(row.coin),
                    side=direction,
                    age_ms=int(age_ms) if age_ms is not None else 0,
                    consensus_wallets=consensus_count,
                    leader_score=confidence * 100.0,
                    leader_notional_usdc=cluster_notional,
                    net_edge_bps=float(getattr(score, "edge_remaining_bps", 0.0) or 0.0),
                    liquidity_score=float(getattr(score, "liquidity_score", liquidity_score) or 0.0),
                    adverse_move_bps=float(getattr(score, "adverse_price_move_bps", 0.0) or 0.0),
                    price_deviation_bps=float(getattr(score, "price_deviation_bps", 0.0) or 0.0),
                    confidence=confidence,
                )
            except Exception:
                _v13 = {}
            # V13 model promotion (opt-in): when HYPERSMART_V13_MODEL_AUTHORITATIVE=1 the local
            # model becomes binding as a stricter intersection — it can only turn an accepting
            # score into REJECT_MODEL_LOW_P, never create a trade. Default OFF => pure shadow.
            try:
                from hl_observer.ml.inference import apply_model_promotion as _v13_model_promote
                decision_reason = _v13_model_promote(
                    score_reason=decision_reason,
                    model_accept=_v13.get("shadow_model_accept"),
                    authoritative=calibrated_bool_env("HYPERSMART_V13_MODEL_AUTHORITATIVE", False),
                )
            except Exception:
                _noter_echec("hl_observer/ui/routes.py:1449")
            # V14 #168 — promote the whale-fill to a PRIMARY entry source (opt-in). When
            # HYPERSMART_V14_WHALE_PRIMARY_AUTHORITATIVE=1 a candidate the score accepts is
            # REJECTED unless a primary whale fill backs it (shadow_whale_primary). Stricter
            # intersection: can only reduce trades. None (signal unknown) never blocks. OFF default.
            try:
                from hl_observer.signals.whale_primary_gate import (
                    apply_whale_primary_promotion as _v14_whale_promote,
                )
                decision_reason = _v14_whale_promote(
                    score_reason=decision_reason,
                    whale_primary=_v13.get("shadow_whale_primary"),
                    authoritative=calibrated_bool_env("HYPERSMART_V14_WHALE_PRIMARY_AUTHORITATIVE", False),
                )
            except Exception:
                _noter_echec("hl_observer/ui/routes.py:1462")
            # V14 #170 — warmup guard (opt-in): block entries until HTF bars/features are ready.
            # warmup_ready is unknown in this scope (bars context not plumbed into the hot path
            # yet) -> None -> no-op (safe). When wired, set HYPERSMART_V14_WARMUP_AUTHORITATIVE=1
            # to make it binding. Stricter intersection: only reduces trades.
            try:
                from hl_observer.signals.warmup_guard import apply_warmup_promotion as _v14_warmup_promote
                decision_reason = _v14_warmup_promote(
                    score_reason=decision_reason,
                    warmup_ready=None,
                    authoritative=calibrated_bool_env("HYPERSMART_V14_WARMUP_AUTHORITATIVE", False),
                )
            except Exception:
                _noter_echec("hl_observer/ui/routes.py:1475")
            # V14 #175 — hot consensus window (≈4 s hot / 15 s max): veto entries whose signal
            # is already outside the fresh window. Functional from the measured signal age.
            # Stricter intersection: can only reduce trades. None age never blocks. OFF default.
            try:
                from hl_observer.signals.consensus_window import (
                    apply_consensus_window_promotion as _v14_cw_promote,
                )
                from hl_observer.signals.consensus_window import (
                    consensus_window_status as _v14_cw_status,
                )
                _cw_in_window = None
                if age_ms is not None:
                    _cw_in_window = _v14_cw_status(first_seen_ms=0, now_ms=int(age_ms)).in_window
                decision_reason = _v14_cw_promote(
                    score_reason=decision_reason,
                    in_window=_cw_in_window,
                    authoritative=calibrated_bool_env("HYPERSMART_V14_CONSENSUS_WINDOW_AUTHORITATIVE", False),
                )
            except Exception:
                _noter_echec("hl_observer/ui/routes.py:1493")
            # V14 #182/#183/#167 — exec-cost net-edge + entry-quality (smart-money + depth) +
            # liquidation shadow, computed from REAL in-scope signals (edge_remaining, liquidity,
            # notional, leader score). All flags OFF by default => shadow. Gates only reduce trades.
            _v14b: dict = {}
            try:
                from hl_observer.copy_fidelity.exec_cost_model import model_exec_costs
                from hl_observer.copy_fidelity.exec_cost_promotion import (
                    apply_exec_cost_promotion as _v14_exec_promote,
                )
                from hl_observer.copy_fidelity.slippage_model import slippage_bps as _v14_slip
                _raw_base_net_edge = getattr(score, "edge_remaining_bps", None)
                _base_net_edge = (
                    None if _raw_base_net_edge is None else float(_raw_base_net_edge)
                )
                _base_exec_cost = max(0.0, float(getattr(score, "modeled_execution_cost_bps", 0.0) or 0.0))
                _notional = float(getattr(score, "simulated_notional_usdt", 0.0) or 0.0)
                # slippage from REAL notional + REAL liquidity; fee = HL taker base; half-spread =
                # conservative constant (per-coin L2 spread not in this closure yet).
                _slip = _v14_slip(notional_usd=_notional, liquidity_score=float(liquidity_score))
                _costs = model_exec_costs(fee_bps=4.5, half_spread_bps=1.5, slippage_bps=_slip, latency_bps=0.0, is_maker=False)
                # The primary scorer already subtracts fee/spread/slippage/latency.
                # Apply only any excess from this secondary model; subtracting its full
                # cost here charged the same execution components twice.
                _incremental_exec_cost = max(0.0, _costs.total_cost_bps - _base_exec_cost)
                _net_after_exec = (
                    round(_base_net_edge - _incremental_exec_cost, 4)
                    if _base_net_edge is not None
                    else None
                )
                _v14b["shadow_exec_cost_bps"] = _costs.total_cost_bps
                _v14b["base_exec_cost_bps"] = round(_base_exec_cost, 4)
                _v14b["incremental_exec_cost_bps"] = round(_incremental_exec_cost, 4)
                _v14b["shadow_net_edge_after_exec_bps"] = _net_after_exec
                decision_reason = _v14_exec_promote(
                    score_reason=decision_reason,
                    net_edge_bps=_net_after_exec,
                    min_net_edge_bps=calibrated_float_env("HYPERSMART_V14_EXEC_MIN_NET_EDGE_BPS", 0.0),
                    authoritative=calibrated_bool_env("HYPERSMART_V14_EXEC_COST_AUTHORITATIVE", False),
                )
            except Exception:
                _noter_echec("hl_observer/ui/routes.py:1518")
                # When the execution-cost gate is authoritative, a failed cost
                # calculation is not permission to keep the prior accepting score.
                # Preserve the failure in event evidence and fail closed.
                _v14b["exec_cost_evidence_status"] = "UNAVAILABLE"
                if calibrated_bool_env("HYPERSMART_V14_EXEC_COST_AUTHORITATIVE", False):
                    decision_reason = "REJECT_EXEC_COST_EVIDENCE_UNAVAILABLE"
            try:
                from hl_observer.signals.entry_quality_gate import (
                    apply_entry_quality_promotion as _v14_eq_promote,
                )
                _min_liq = float(getattr(realtime_score_config, "min_liquidity_score", 0.0) or 0.0)
                _depth_ok = (float(liquidity_score) >= _min_liq) if _min_liq > 0 else None
                _sm_ok = (float(confidence) * 100.0) >= calibrated_float_env("HYPERSMART_V14_SMART_MONEY_MIN_SCORE", 60.0)
                _v14b["shadow_entry_quality_depth_ok"] = _depth_ok
                _v14b["shadow_entry_quality_smart_money_ok"] = bool(_sm_ok)
                decision_reason = _v14_eq_promote(
                    score_reason=decision_reason,
                    smart_money_ok=_sm_ok,
                    depth_ok=_depth_ok,
                    authoritative=calibrated_bool_env("HYPERSMART_V14_ENTRY_QUALITY_AUTHORITATIVE", False),
                )
            except Exception:
                _noter_echec("hl_observer/ui/routes.py:1533")
            try:
                _liq = (raw_json.get("liquidation") or raw_json.get("liq")) if isinstance(raw_json, dict) else None
                _v14b["shadow_liquidation_present"] = (bool(_liq) if _liq is not None else None)
            except Exception:
                _v14b["shadow_liquidation_present"] = None
            return {
                **_v13,
                **_v14b,
                "signal_age_ms": age_ms,
                "v12_gate_accepted": _v12_accepted,
                "v12_gate_reason": _v12_reason,
                "v12_market_mark_source": current_mid_source,
                "v12_market_mark_age_ms": quote_mark_age_ms,
                "v12_orderbook_age_ms": quote_book_age_ms,
                "v12_orderbook_spread_bps": quote_spread_bps,
                "v12_mark_book_deviation_bps": quote_deviation_bps,
                "leader_exchange_ts": exchange_at or None,
                "leader_detected_ts": detected_at or None,
                "leader_signal_ts": leader_event_at or None,
                "cluster_notional_usdc": round(cluster_notional, 6),
                "leader_reference_price": round(leader_reference_price, 8),
                "signal_freshness_score": score.signal_freshness_score,
                "consensus_wallets": score.consensus_wallets,
                "consensus_wallets_csv": str(consensus["wallets_csv"]),
                "consensus_cluster_id": str(consensus["cluster_id"]),
                "consensus_first_seen_ms": int(consensus["first_seen_ms"] or 0),
                "consensus_last_seen_ms": int(consensus["last_seen_ms"] or 0),
                "position_mode": "CONSENSUS_CLUSTER" if consensus_count >= 2 else "SINGLE_LEADER",
                "leader_expected_edge_bps": score.leader_expected_edge_bps or 0.0,
                "leader_consistency_factor": score.leader_consistency_factor,
                "consensus_factor": score.consensus_factor,
                "liquidity_score": score.liquidity_score,
                "leader_score": score.leader_score,
                "copy_degradation_bps": score.copy_degradation_bps,
                "edge_remaining_bps": score.edge_remaining_bps,
                "opportunity_score": score.opportunity_score,
                "risk_score": score.risk_score,
                "price_deviation_bps": score.price_deviation_bps,
                "adverse_price_move_bps": score.adverse_price_move_bps,
                "simulated_notional_usdt": score.simulated_notional_usdt,
                "decision_reason": decision_reason,
                # D'OU vient l'edge d'entree. "TABLE_MESUREE" = mesure ; sinon la raison du refus
                # (bucket vide, table absente, signal trop recent pour la table...). Un refus qui
                # ne dit pas POURQUOI est un refus qu'on finira par contourner.
                "leader_edge_source": leader_edge_source,
            }

        allow_add_as_entry = calibrated_bool_env(
            "HYPERSMART_SIMULATION_ALLOW_ADD_AS_ENTRY",
            DEFAULT_SIMULATION_ALLOW_ADD_AS_ENTRY,
        )
        fill_admission_config = FillAdmissionConfig(
            max_signal_age_ms=max_signal_age_ms,
            hard_backfill_age_ms=max_signal_age_ms * 2,
            allow_add_as_entry=allow_add_as_entry,
            allow_exotic_markets=bool(settings.market_universe.include_builder_and_rwa_perps),
            future_tolerance_ms=max(15_000, max_signal_age_ms),
        )

        for row in chronological:
            current_delta_key = simulation_delta_identity(row)
            if current_delta_key in processed_keys:
                filter_diagnostics["duplicate_delta_skipped"] += 1
                continue

            if should_skip_exotic_for_copy(
                row.coin,
                include_builder_and_rwa_perps=bool(settings.market_universe.include_builder_and_rwa_perps),
            ):
                filter_diagnostics["exotic_market_skipped"] += 1
                record_prefilter_skip(row, reason="EXOTIC_MARKET_SKIPPED", detail="coin excluded from copy simulation universe")
                continue

            action = copy_delta_action(row)
            direction = copy_delta_direction(row, action)
            signal_time_ms = copy_signal_time_ms(row)
            admission_position_key = (
                position_key_for_row(row, direction, action, None)
                if direction is not None and action != "UNKNOWN"
                else None
            )
            admission_has_position = (
                admission_position_key is not None
                and admission_position_key in positions
                and float(positions[admission_position_key].get("size") or 0.0) > 0
            )
            admission_key = fill_identity(
                wallet_address=str(row.wallet_address or ""),
                coin=str(row.coin or ""),
                side=str(direction or ""),
                action_type=action,
                price=safe_float(row.price, 0.0),
                size=abs(safe_float(row.delta_size, 0.0) or safe_float(row.fill_size, 0.0)),
                ts_ms=signal_time_ms,
            )
            admission = admit_live_fill(
                action_type=action,
                coin=str(row.coin or ""),
                fill_ts_ms=signal_time_ms,
                now_ms=current_ms,
                already_seen=admission_key in processed_keys,
                has_matching_paper_position=admission_has_position,
                leader_price=safe_float(row.price, 0.0),
                config=fill_admission_config,
            )
            fresh_entry_diagnostics["admission_candidates_seen"] += 1
            if admission.kind == KIND_ENTRY:
                fresh_entry_diagnostics["admission_entries_seen"] += 1
                if admission.is_fresh:
                    fresh_entry_diagnostics["admission_fresh_entries_seen"] += 1
            elif admission.kind == KIND_EXIT:
                fresh_entry_diagnostics["admission_exits_seen"] += 1
            if not admission.admit:
                filter_diagnostics[f"admission_{admission.reason.lower()}"] += 1
                if admission.reason == "STALE_BACKFILL":
                    filter_diagnostics["hard_stale_entry_skipped"] += 1
                    fresh_entry_diagnostics["entry_candidates_hard_stale"] += 1
                elif admission.reason == "NO_PAPER_POSITION_FOR_EXIT":
                    filter_diagnostics["orphan_exit_skipped"] += 1
                elif admission.reason == "DUPLICATE_FILL":
                    filter_diagnostics["duplicate_delta_skipped"] += 1
                elif admission.reason == "EXOTIC_MARKET":
                    filter_diagnostics["exotic_market_skipped"] += 1
                elif admission.reason == "UNKNOWN_DELTA":
                    filter_diagnostics["unknown_delta_skipped"] += 1
                record_prefilter_skip(
                    row,
                    reason=(
                        "NO_MATCHING_PAPER_POSITION_FOR_CLOSE"
                        if admission.reason == "NO_PAPER_POSITION_FOR_EXIT"
                        else admission.reason
                    ),
                    action=action,
                    direction=direction,
                    signal_time_ms=signal_time_ms,
                    detail=f"fill admission rejected before ledger; kind={admission.kind}",
                )
                processed_keys.add(current_delta_key)
                continue
            processed_keys.add(admission_key)
            processed_keys.add(current_delta_key)
            if action in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"}:
                fresh_entry_diagnostics["entry_candidates_seen"] += 1
                if is_hard_stale_signal(
                    signal_time_ms=signal_time_ms,
                    now_ms=current_ms,
                    max_signal_age_ms=max_signal_age_ms,
                ):
                    filter_diagnostics["hard_stale_entry_skipped"] += 1
                    fresh_entry_diagnostics["entry_candidates_hard_stale"] += 1
                    record_prefilter_skip(
                        row,
                        reason="HARD_STALE_ENTRY",
                        action=action,
                        direction=direction,
                        signal_time_ms=signal_time_ms,
                        detail="entry was detected but older than the hard stale copy window",
                    )
                    processed_keys.add(current_delta_key)
                    continue
                fresh_entry_diagnostics["entry_candidates_scored"] += 1

            _coin_up = row.coin.upper() if row.coin else ""
            if _coin_up and (_coin_up in (settings.market_universe.excluded_coins or [])
                             or any(_mk in _coin_up for _mk in (":", "@", "#"))):
                event = {
                    "delta_key": current_delta_key,
                    "wallet_address": row.wallet_address,
                    "coin": row.coin,
                    "leader_action": action,
                    "leader_side": direction,
                    "observed_at_ms": delta_event_time_ms(row),
                    "bot_replay_action": "NO_TRADE",
                    "status": "REFUSED",
                    "reason": ("EXOTIC_MARKET_SKIPPED" if any(_mk in _coin_up for _mk in (":", "@", "#")) else "COIN_BLACKLISTED"),
                    "research_only": True,
                    "paper_mode": "PAPER_LOCAL_USDT_ONLY",
                    "simulation_only": True,
                    "read_only": True,
                    "external_action": False,
                    "execution": "forbidden",
                    "venue_endpoint": None,
                    "secret_material_used": False,
                }
                ledger_events.append(event)
                continue

            event: dict[str, Any] = {
                "delta_key": current_delta_key,
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "leader_action": action,
                "leader_side": direction,
                "observed_at_ms": delta_event_time_ms(row),
                "leader_price": row.price,
                "leader_delta_size": row.delta_size,
                "leader_notional_usdc": row.delta_notional_usdc,
                "bot_replay_action": "NO_TRADE",
                "status": "REFUSED",
                "estimated_net_pnl_usdc": None,
                "bot_position_size_after": None,
                "reason": None,
                "research_only": True,
                "paper_mode": "PAPER_LOCAL_USDT_ONLY",
                "simulation_only": True,
                "read_only": True,
                "external_action": False,
                "execution": "forbidden",
                "venue_endpoint": None,
                "secret_material_used": False,
            }
            if action == "UNKNOWN" or direction is None:
                filter_diagnostics["unknown_delta_skipped"] += 1
                record_prefilter_skip(
                    row,
                    reason="UNKNOWN_DELTA",
                    action=action,
                    direction=direction,
                    signal_time_ms=signal_time_ms,
                    detail="delta direction/action could not be classified safely",
                )
                continue
            if action in {"REDUCE", "CLOSE_LONG", "CLOSE_SHORT"}:
                preliminary_key = position_key_for_row(row, direction, action, None)
                previous_position = positions.get(preliminary_key)
                if should_skip_orphan_exit_or_unknown(action, previous_position is not None and previous_position["size"] > 0):
                    filter_diagnostics["orphan_exit_skipped"] += 1
                    record_prefilter_skip(
                        row,
                        reason="NO_MATCHING_PAPER_POSITION_FOR_CLOSE",
                        action=action,
                        direction=direction,
                        signal_time_ms=signal_time_ms,
                        detail="leader exit/reduce seen but no matching local virtual position exists",
                    )
                    continue
            if row.price is None or row.price <= 0:
                event["reason"] = "PRICE_MISSING"
                ledger_events.append(event)
                continue

            metrics = opportunity_metrics(row, direction)
            key = position_key_for_row(row, direction, action, metrics)
            event.update(metrics)
            if event.get("edge_remaining_bps") is None and action in {"REDUCE", "CLOSE_LONG", "CLOSE_SHORT"}:
                event["edge_remaining_bps"] = 0.0
                event["edge_context"] = "EXIT_SIGNAL_FOLLOWS_LEADER_POSITION_NOT_ENTRY_EDGE_GATE"
            event["matched_position_key"] = encode_position_key(*key)
            signal_age_value = metrics.get("signal_age_ms")
            if action in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"} and metrics["decision_reason"] != "EDGE_OK_FOR_LOCAL_SIMULATION":
                event["reason"] = str(metrics["decision_reason"])
                ledger_events.append(event)
                continue

            if action in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"}:
                # Consensus clusters are represented by one shared paper
                # position. After the first member opens that cluster, the
                # remaining member deltas should enrich the leader list, not go
                # through entry gates again as noisy NO_TRADE refusals. Those
                # duplicate refusals were polluting the UI and making the
                # decision stream look broken even when the cluster had already
                # been handled.
                early_key = position_key_for_row(row, direction, action, metrics)
                early_previous = positions.get(early_key)
                early_position_mode = str(metrics.get("position_mode") or "SINGLE_LEADER")
                early_cluster_id = str(metrics.get("consensus_cluster_id") or "").lower()
                if (
                    early_position_mode == "CONSENSUS_CLUSTER"
                    and early_previous is not None
                    and float(early_previous.get("size") or 0.0) > 0
                    and early_cluster_id
                    and early_cluster_id in csv_to_set(early_previous.get("seen_cluster_ids_csv"))
                ):
                    leader_wallets = csv_to_set(early_previous.get("leader_wallets_csv"))
                    leader_wallets.update(csv_to_set(metrics.get("consensus_wallets_csv")))
                    leader_wallets.add(row.wallet_address.lower())
                    early_previous["leader_wallets_csv"] = set_to_csv(leader_wallets)
                    processed_keys.add(current_delta_key)
                    continue
                adaptive_risk_reason = adaptive_session_risk_reason(row, metrics)
                if adaptive_risk_reason:
                    event["reason"] = adaptive_risk_reason
                    event["coin_session_pnl_usdc"] = round(session_pnl_for(coin=row.coin), 6)
                    event["leader_session_pnl_usdc"] = round(session_pnl_for(wallet=row.wallet_address), 6)
                    ledger_events.append(event)
                    continue
                try:
                    from hl_observer.simulation.session_memory import evaluate_coin_side_session_memory

                    session_memory = evaluate_coin_side_session_memory(
                        events=ledger_events,
                        coin=str(row.coin or ""),
                        side=str(direction or ""),
                        edge_remaining_bps=safe_float(metrics.get("edge_remaining_bps"), 0.0),
                        min_edge_required_bps=min_edge_required_bps,
                        consensus_wallets=int(metrics.get("consensus_wallets") or 0),
                        liquidity_score=safe_float(metrics.get("liquidity_score"), 0.0),
                        starting_equity_usdt=starting_equity_usdt,
                        cooldown_usdc=calibrated_float_env(
                            "HYPERSMART_COIN_SIDE_LOSS_COOLDOWN_USDC",
                            max(0.20, starting_equity_usdt * 0.00025),
                        ),
                        extra_edge_after_loss_bps=calibrated_float_env(
                            "HYPERSMART_COIN_SIDE_LOSS_RECOVERY_EXTRA_EDGE_BPS",
                            35.0,
                        ),
                        min_consensus_after_loss=int(
                            calibrated_float_env("HYPERSMART_COIN_SIDE_LOSS_MIN_CONSENSUS", 3.0)
                        ),
                        min_liquidity_after_loss=calibrated_float_env(
                            "HYPERSMART_COIN_SIDE_LOSS_MIN_LIQUIDITY",
                            0.55,
                        ),
                    )
                    event.update(session_memory.to_log_fields())
                    if not session_memory.allow_entry:
                        event["reason"] = session_memory.reason
                        ledger_events.append(event)
                        continue
                except Exception as exc:
                    event["session_memory_error"] = f"{exc.__class__.__name__}: {exc}"
                    event["reason"] = "SESSION_MEMORY_FAILED_CLOSED"
                    ledger_events.append(event)
                    continue
                session_guard = evaluate_session_pnl_guard(
                    session_pnl_usdc=simulated_equity_so_far() - starting_equity_usdt,
                    starting_equity_usdt=starting_equity_usdt,
                    edge_remaining_bps=safe_float(metrics.get("edge_remaining_bps"), 0.0),
                    min_edge_required_bps=min_edge_required_bps,
                    consensus_wallets=int(metrics.get("consensus_wallets") or 0),
                    liquidity_score=safe_float(metrics.get("liquidity_score"), 0.0),
                    soft_loss_usdc=calibrated_float_env(
                        "HYPERSMART_SESSION_GUARD_SOFT_LOSS_USDC",
                        max(0.50, starting_equity_usdt * 0.0005),
                    ),
                    hard_loss_usdc=calibrated_float_env(
                        "HYPERSMART_SESSION_GUARD_HARD_LOSS_USDC",
                        max(2.50, starting_equity_usdt * 0.0025),
                    ),
                    extra_edge_after_loss_bps=calibrated_float_env(
                        "HYPERSMART_SESSION_GUARD_EXTRA_EDGE_BPS",
                        25.0,
                    ),
                    min_consensus_after_loss=int(
                        calibrated_float_env("HYPERSMART_SESSION_GUARD_MIN_CONSENSUS", 3.0)
                    ),
                    min_liquidity_after_loss=calibrated_float_env(
                        "HYPERSMART_SESSION_GUARD_MIN_LIQUIDITY",
                        0.55,
                    ),
                )
                event.update(session_guard.to_log_fields())
                if not session_guard.allow_entry:
                    event["reason"] = session_guard.reason
                    ledger_events.append(event)
                    continue
                desired_notional = float(metrics.get("simulated_notional_usdt") or 0.0)
                if desired_notional <= 0:
                    event["reason"] = "MAX_EXPOSURE_REACHED"
                    ledger_events.append(event)
                    continue
                try:
                    from hl_observer.simulation.adaptive_paper_sizing import adaptive_paper_margin

                    adaptive_size = adaptive_paper_margin(
                        requested_margin_usdt=desired_notional,
                        equity_usdt=simulated_equity_so_far(),
                        recent_events=ledger_events,
                        edge_remaining_bps=safe_float(metrics.get("edge_remaining_bps"), 0.0),
                        liquidity_score=safe_float(metrics.get("liquidity_score"), 0.0),
                        consensus_wallets=int(metrics.get("consensus_wallets") or 0),
                        min_margin_usdt=realtime_score_config.min_position_notional_usdt,
                        max_margin_usdt=realtime_score_config.max_position_notional_usdt,
                        enabled=calibrated_bool_env("HYPERSMART_ADAPTIVE_PAPER_SIZING", True),
                    )
                    event.update(adaptive_size.to_log_fields())
                    if adaptive_size.final_margin_usdt <= 0:
                        event["reason"] = adaptive_size.reason
                        ledger_events.append(event)
                        continue
                    desired_notional = adaptive_size.final_margin_usdt
                except Exception as exc:
                    event["adaptive_sizing_error"] = f"{exc.__class__.__name__}: {exc}"
                    event["reason"] = "ADAPTIVE_SIZING_FAILED_CLOSED"
                    ledger_events.append(event)
                    continue
                entry_cost_guard = evaluate_entry_cost_guard(
                    coin=str(row.coin or ""),
                    wallet=str(row.wallet_address or ""),
                    notional_usdt=desired_notional,
                    edge_net_bps=safe_float(metrics.get("edge_remaining_bps"), None),
                    context=session_entry_risk_context(),
                    config=EntryCostGuardConfig(
                        # The live simulator already has expected-dollar-edge and
                        # adaptive-size guards. Keep this baseline permissive so
                        # fresh first entries are not starved; raise the minimum
                        # only when fee drag/loss buckets prove the session is
                        # cost-dominated.
                        min_notional_usdt=calibrated_float_env("HYPERSMART_ENTRY_GUARD_MIN_NOTIONAL_USDT", 0.0),
                        fee_drag_ratio_threshold=calibrated_float_env("HYPERSMART_ENTRY_GUARD_FEE_DRAG_RATIO", 0.35),
                        fee_drag_min_notional_usdt=calibrated_float_env("HYPERSMART_ENTRY_GUARD_FEE_DRAG_MIN_NOTIONAL_USDT", 40.0),
                        fee_drag_min_edge_bps=calibrated_float_env("HYPERSMART_ENTRY_GUARD_FEE_DRAG_MIN_EDGE_BPS", 35.0),
                        loss_streak_threshold=int(calibrated_float_env("HYPERSMART_ENTRY_GUARD_LOSS_STREAK", 3.0)),
                        loss_streak_min_edge_bps=calibrated_float_env("HYPERSMART_ENTRY_GUARD_LOSS_STREAK_MIN_EDGE_BPS", 45.0),
                        losing_bucket_threshold_usdc=calibrated_float_env("HYPERSMART_ENTRY_GUARD_LOSING_BUCKET_USDC", -0.05),
                        coin_quarantine_min_edge_bps=calibrated_float_env("HYPERSMART_ENTRY_GUARD_COIN_MIN_EDGE_BPS", 50.0),
                        wallet_quarantine_min_edge_bps=calibrated_float_env("HYPERSMART_ENTRY_GUARD_WALLET_MIN_EDGE_BPS", 50.0),
                    ),
                )
                entry_cost_guard_payload = entry_cost_guard.as_dict()
                event["entry_cost_guard"] = entry_cost_guard_payload
                event["entry_cost_guard_reasons"] = "|".join(entry_cost_guard.reason_codes)
                event["entry_cost_guard_required_min_notional_usdt"] = entry_cost_guard.required_min_notional_usdt
                event["entry_cost_guard_required_min_edge_bps"] = entry_cost_guard.required_min_edge_bps
                event["entry_cost_guard_fee_drag_ratio"] = entry_cost_guard_payload["evidence"].get("fee_drag_ratio")
                if not entry_cost_guard.accepted:
                    event["reason"] = "ENTRY_COST_GUARD:" + "|".join(entry_cost_guard.reason_codes)
                    ledger_events.append(event)
                    continue
                free_cash_before_entry = max(0.0, simulated_equity_so_far() - current_open_exposure_usdt())
                if desired_notional > free_cash_before_entry:
                    event["reason"] = "INSUFFICIENT_SIMULATED_USDT"
                    event["available_simulated_usdt"] = round(free_cash_before_entry, 6)
                    event["requested_notional_usdt"] = round(desired_notional, 6)
                    ledger_events.append(event)
                    continue
                # PERP LEVERAGE: desired_notional is the MARGIN (stake); the position controls
                # margin*leverage of notional. size is the leveraged coin qty so PnL = size*Δprice
                # scales with leverage (real Hyperliquid behaviour). Fees are charged on the FULL
                # leveraged notional. Exposure/cash stay in margin terms (caps still protect 100$).
                notional = desired_notional * simulation_leverage
                coin_key_for_book = str(row.coin or "").upper()
                book = orderbooks_by_coin.get(coin_key_for_book)
                depth_guard_enabled = calibrated_bool_env("HYPERSMART_RUNTIME_DEPTH_FILL_GUARD", True)
                micro_guard_authoritative = calibrated_bool_env(
                    "HYPERSMART_RUNTIME_MICROSTRUCTURE_AUTHORITATIVE", True
                )
                if depth_guard_enabled or (
                    calibrated_bool_env("HYPERSMART_RUNTIME_MICROSTRUCTURE_GUARD", True)
                    and micro_guard_authoritative
                ):
                    max_book_age_ms = max(
                        1,
                        int(calibrated_float_env("HYPERSMART_RUNTIME_L2_MAX_AGE_MS", 30_000.0)),
                    )
                    book_ts = int((book or {}).get("received_at_ms") or 0)
                    book_age_ms = int(now_timestamp_ms or 0) - book_ts
                    book_fresh = (
                        book is not None
                        and book_ts > 0
                        and -1_000 <= book_age_ms <= max_book_age_ms
                    )
                    if not book_fresh:
                        event["depth_fill_guard_checked"] = False
                        event["depth_snapshot_received_at_ms"] = book_ts or None
                        event["depth_snapshot_age_ms"] = book_age_ms if book_ts else None
                        event["reason"] = (
                            "DEPTH_FILL_GUARD_L2_BOOK_STALE"
                            if book is not None and book_ts > 0
                            else "DEPTH_FILL_GUARD_NO_RECENT_L2BOOK"
                        )
                        ledger_events.append(event)
                        continue
                if depth_guard_enabled:
                    if book is not None:
                        try:
                            from hl_observer.signals.depth_guard import depth_fill_guard

                            depth_mid = safe_float(
                                (mid_prices or {}).get(coin_key_for_book),
                                safe_float(row.price),
                            )
                            depth_ok, depth_reason, depth_result = depth_fill_guard(
                                side=direction,
                                needed_usd=notional,
                                mid_price=depth_mid,
                                asks=book.get("asks") or (),
                                bids=book.get("bids") or (),
                                min_fill_ratio=calibrated_float_env("HYPERSMART_RUNTIME_DEPTH_MIN_FILL_RATIO", 0.85),
                                max_slippage_bps=calibrated_float_env("HYPERSMART_RUNTIME_DEPTH_MAX_SLIPPAGE_BPS", 20.0),
                            )
                            event.update(
                                {
                                    "depth_fill_guard_checked": True,
                                    "depth_snapshot_id": book.get("snapshot_id"),
                                    "depth_snapshot_exchange_ts": book.get("exchange_ts"),
                                    "depth_requested_notional_usdc": round(notional, 6),
                                    "depth_filled_notional_usdc": round(depth_result.filled_notional_usdc, 6),
                                    "depth_fill_ratio": round(depth_result.fill_ratio, 6),
                                    "depth_slippage_bps": round(depth_result.slippage_bps, 6),
                                    "depth_levels_consumed": depth_result.levels_consumed,
                                    "depth_guard_reason": depth_reason or depth_result.reason,
                                }
                            )
                            if not depth_ok:
                                event["reason"] = depth_reason or depth_result.reason
                                ledger_events.append(event)
                                continue
                        except Exception as exc:
                            event["depth_fill_guard_error"] = f"{exc.__class__.__name__}: {exc}"
                            event["reason"] = "DEPTH_FILL_GUARD_UNAVAILABLE"
                            ledger_events.append(event)
                            continue
                    else:
                        event["depth_fill_guard_checked"] = False
                        event["depth_guard_reason"] = "NO_RECENT_L2BOOK_FOR_COIN"
                        event["reason"] = "DEPTH_FILL_GUARD_NO_RECENT_L2BOOK"
                        ledger_events.append(event)
                        continue
                if calibrated_bool_env("HYPERSMART_RUNTIME_MICROSTRUCTURE_GUARD", True):
                    try:
                        from hl_observer.risk.microstructure_guard import (
                            MicrostructureGuardConfig,
                            evaluate_microstructure_guard,
                        )

                        guard_config = MicrostructureGuardConfig(
                            min_top1_usd=calibrated_float_env("HYPERSMART_MICRO_MIN_TOP1_USD", 20.0),
                            min_top3_usd=calibrated_float_env("HYPERSMART_MICRO_MIN_TOP3_USD", 60.0),
                            min_book_depth_usd=calibrated_float_env("HYPERSMART_MICRO_MIN_BOOK_DEPTH_USD", 200.0),
                            max_consume_fraction=calibrated_float_env("HYPERSMART_MICRO_MAX_CONSUME_FRACTION", 0.25),
                            max_spread_bps=calibrated_float_env("HYPERSMART_MICRO_MAX_SPREAD_BPS", 80.0),
                            obi_conflict_strength=calibrated_float_env("HYPERSMART_MICRO_OBI_CONFLICT_STRENGTH", 0.35),
                            min_calibration_samples=int(calibrated_float_env("HYPERSMART_MICRO_MIN_CALIBRATION_SAMPLES", 20.0)),
                            max_calibration_error=calibrated_float_env("HYPERSMART_MICRO_MAX_CALIBRATION_ERROR", 0.30),
                            max_var_fraction=calibrated_float_env("HYPERSMART_MICRO_MAX_VAR_FRACTION", 0.015),
                            max_cvar_fraction=calibrated_float_env("HYPERSMART_MICRO_MAX_CVAR_FRACTION", 0.025),
                        )
                        micro_decision = evaluate_microstructure_guard(
                            side=direction,
                            needed_usd=notional,
                            asks=(book or {}).get("asks") or (),
                            bids=(book or {}).get("bids") or (),
                            spread_bps=(book or {}).get("spread_bps") if book is not None else None,
                            recent_returns=recent_paper_return_fractions(),
                            confidence_samples=recent_confidence_samples(),
                            config=guard_config,
                        )
                        event.update(micro_decision.to_log_fields())
                        event["microstructure_snapshot_id"] = (book or {}).get("snapshot_id")
                        event["microstructure_snapshot_exchange_ts"] = (book or {}).get("exchange_ts")
                        if (
                            book is None
                            and micro_guard_authoritative
                        ):
                            event["reason"] = "MICROSTRUCTURE_BOOK_UNAVAILABLE"
                            ledger_events.append(event)
                            continue
                        if (
                            micro_guard_authoritative
                            and not micro_decision.authoritative_ok
                        ):
                            event["reason"] = "MICROSTRUCTURE_GUARD:" + "|".join(micro_decision.authoritative_reasons)
                            ledger_events.append(event)
                            continue
                    except Exception as exc:
                        event["microstructure_guard_error"] = f"{exc.__class__.__name__}: {exc}"
                        if micro_guard_authoritative:
                            event["reason"] = "MICROSTRUCTURE_GUARD_UNAVAILABLE"
                            ledger_events.append(event)
                            continue
                size = notional / float(row.price)
                cost = notional * cost_bps / 10_000.0
                expected_net_edge_usdt = notional * safe_float(metrics.get("edge_remaining_bps"), 0.0) / 10_000.0
                roundtrip_cost_estimate_usdt = cost * 2.0
                # edge_remaining_bps is already net of fee/spread/slippage in
                # the realtime scorer. Do not require the same round-trip cost
                # a second time here, otherwise valid small-notional 1000 USDT
                # simulation entries are rejected even after the edge gate has
                # accepted them.
                # V9: edge_remaining_bps is the primary gate. Keep a dust guard,
                # but make it small enough for a 100 USDT paper account to
                # take bounded consensus opportunities instead of starving.
                minimum_edge_usdt = calibrated_float_env(
                    "HYPERSMART_SIMULATION_MIN_EXPECTED_EDGE_USDT",
                    max(0.005, starting_equity_usdt * 0.000005),
                )
                if expected_net_edge_usdt < minimum_edge_usdt:
                    event.update(
                        {
                            "reason": "EXPECTED_NET_EDGE_TOO_SMALL_AFTER_COSTS",
                            "expected_net_edge_usdt": round(expected_net_edge_usdt, 6),
                            "roundtrip_cost_estimate_usdt": round(roundtrip_cost_estimate_usdt, 6),
                            "minimum_edge_usdt": round(minimum_edge_usdt, 6),
                            "fee_drag_guard": True,
                        }
                    )
                    ledger_events.append(event)
                    continue
                previous = positions.get(key, {"size": 0.0, "avg_price": 0.0, "entry_costs": 0.0})
                previous_key_existed = key in positions
                previous_snapshot = dict(previous)
                was_existing_position = float(previous.get("size") or 0.0) > 0
                position_mode = str(metrics.get("position_mode") or "SINGLE_LEADER")
                cluster_id = str(metrics.get("consensus_cluster_id") or "").lower()
                previous_clusters = csv_to_set(previous.get("seen_cluster_ids_csv"))
                if position_mode == "CONSENSUS_CLUSTER" and previous["size"] > 0 and cluster_id in previous_clusters:
                    leader_wallets = csv_to_set(previous.get("leader_wallets_csv"))
                    leader_wallets.update(csv_to_set(metrics.get("consensus_wallets_csv")))
                    leader_wallets.add(row.wallet_address.lower())
                    previous["leader_wallets_csv"] = set_to_csv(leader_wallets)
                    event.update(
                        {
                            "bot_replay_action": "CONSENSUS_DUPLICATE_IGNORED",
                            "status": "REFUSED",
                            "estimated_net_pnl_usdc": None,
                            "bot_position_size_after": round(float(previous["size"]), 10),
                            "reason": "CONSENSUS_CLUSTER_ALREADY_OPEN_NO_EXTRA_SIZE",
                        }
                    )
                    ledger_events.append(event)
                    continue
                signal_age_for_join = (
                    max_signal_age_ms + 1
                    if signal_age_value is None
                    else int(signal_age_value)
                )
                join_add_as_entry = (
                    allow_add_as_entry
                    and action in {"ADD", "INCREASE"}
                    and previous["size"] <= 0
                    and int(metrics.get("consensus_wallets") or 0) >= 3
                    and signal_age_for_join <= max_signal_age_ms
                    and metrics.get("decision_reason") == "EDGE_OK_FOR_LOCAL_SIMULATION"
                )
                if action in {"ADD", "INCREASE"} and previous["size"] <= 0 and not join_add_as_entry:
                    event["reason"] = "ADD_WITHOUT_ORIGINAL_OPEN_REFUSED"
                    ledger_events.append(event)
                    continue
                elif len(positions) >= max_open_positions and previous["size"] <= 0:
                    event["reason"] = "MAX_VIRTUAL_POSITIONS_REACHED"
                    ledger_events.append(event)
                    continue
                new_size = previous["size"] + size
                avg_price = (
                    ((previous["avg_price"] * previous["size"]) + (float(row.price) * size)) / new_size
                    if new_size > 0
                    else float(row.price)
                )
                leader_wallets = csv_to_set(previous.get("leader_wallets_csv"))
                leader_wallets.update(csv_to_set(metrics.get("consensus_wallets_csv")))
                leader_wallets.add(row.wallet_address.lower())
                seen_cluster_ids = csv_to_set(previous.get("seen_cluster_ids_csv"))
                if cluster_id:
                    seen_cluster_ids.add(cluster_id)
                # PISTE 11 -- le moteur est POSE A LA SOURCE, une fois, a l'ouverture.
                # Une position qu'on renforce GARDE le moteur de sa premiere entree.
                _mode = str(previous.get("strategy_mode") or "") or classify_strategy_mode(
                    strategy_id=str(row.source or ""),
                    source=str(row.source or ""),
                    position_mode=position_mode,
                    leader_wallet=str(row.wallet_address or ""),
                )
                opened_at_ms = previous.get("opened_at_ms", delta_event_time_ms(row) or current_ms)
                source_delta_key = previous.get("source_delta_key") or current_delta_key
                position_instance_id = previous.get("paper_position_instance_id") or paper_position_instance_id(
                    encode_position_key(*key), str(source_delta_key or ""), opened_at_ms
                )
                decision_confidence = previous.get("paper_decision_confidence")
                if decision_confidence is None and not was_existing_position:
                    decision_confidence = decision_confidence_from_event(event)
                positions[key] = {
                    "strategy_mode": _mode,
                    "size": new_size,
                    "avg_price": avg_price,
                    "entry_costs": previous["entry_costs"] + cost,
                    "highest_price": max(previous.get("highest_price", avg_price), float(row.price)),
                    "lowest_price": min(previous.get("lowest_price", avg_price), float(row.price)),
                    "opened_at_ms": opened_at_ms,
                    "last_update_at_ms": delta_event_time_ms(row) or current_ms,
                    "source_delta_key": source_delta_key,
                    "paper_position_instance_id": position_instance_id,
                    "paper_decision_confidence": decision_confidence,
                    "position_mode": position_mode,
                    "leader_wallets_csv": set_to_csv(leader_wallets),
                    "closed_wallets_csv": str(previous.get("closed_wallets_csv") or ""),
                    "seen_cluster_ids_csv": set_to_csv(seen_cluster_ids),
                    "last_cluster_id": cluster_id,
                    "last_reduce_fraction": float(previous.get("last_reduce_fraction") or 0.0),
                    "last_notional_closed_usdt": float(previous.get("last_notional_closed_usdt") or 0.0),
                    "entry_count": int(previous.get("entry_count") or 0) + (0 if was_existing_position else 1),
                    "increase_count": int(previous.get("increase_count") or 0) + (1 if was_existing_position else 0),
                    "reduce_count": int(previous.get("reduce_count") or 0),
                }
                for field in funding_position_fields:
                    if field in previous:
                        positions[key][field] = previous[field]
                if row.source == "fresh_opportunity_cluster_local_simulation":
                    raw_json = row.raw_json if isinstance(row.raw_json, dict) else {}
                    source_delta_keys = raw_json.get("cluster_source_delta_keys")
                    if isinstance(source_delta_keys, list):
                        for source_delta_key in source_delta_keys:
                            if isinstance(source_delta_key, str) and source_delta_key:
                                processed_keys.add(source_delta_key)
                if action.startswith("OPEN"):
                    replay_action = "PAPER_CONSENSUS_ENTRY_REPLAYED" if position_mode == "CONSENSUS_CLUSTER" else "PAPER_ENTRY_REPLAYED"
                    replay_reason = (
                        "CONSENSUS_CLUSTER_ENTRY_LOCAL_REPLAY_ONLY"
                        if position_mode == "CONSENSUS_CLUSTER"
                        else "LOCAL_REPLAY_ONLY_EDGE_GATE_REQUIRED_FOR_REAL_PAPER_INTENT"
                    )
                elif join_add_as_entry:
                    replay_action = "PAPER_CONSENSUS_ADD_ENTRY_REPLAYED" if position_mode == "CONSENSUS_CLUSTER" else "PAPER_JOIN_ADD_AS_ENTRY"
                    replay_reason = (
                        "JOINED_MULTI_WALLET_CONSENSUS_CLUSTER_AS_LOCAL_ENTRY_NOT_ORDER"
                        if position_mode == "CONSENSUS_CLUSTER"
                        else "JOINED_MULTI_WALLET_CONSENSUS_ADD_AS_LOCAL_ENTRY_NOT_ORDER"
                    )
                else:
                    replay_action = "PAPER_CONSENSUS_ADD_REPLAYED" if position_mode == "CONSENSUS_CLUSTER" else "PAPER_ADD_REPLAYED"
                    replay_reason = (
                        "CONSENSUS_CLUSTER_ADD_LOCAL_REPLAY_ONLY"
                        if position_mode == "CONSENSUS_CLUSTER"
                        else "LOCAL_REPLAY_ONLY_EDGE_GATE_REQUIRED_FOR_REAL_PAPER_INTENT"
                    )
                event.update(
                    {
                        "bot_replay_action": replay_action,
                        "status": "LOCAL_REPLAY",
                        "estimated_net_pnl_usdc": round(-cost, 6),
                        "paper_cash_delta_usdc": round(-cost, 6),
                        "pnl_strict": True,
                        "pnl_accounting_status": "ENTRY_FEE_REALIZED",
                        "fee_cost_usdc": round(cost, 6),
                        "bot_position_size_after": round(new_size, 10),
                        "copied_notional_usdt": round(notional, 6),
                        "reason": event.get("reason") or replay_reason,
                        "position_mode": position_mode,
                        "leader_wallets_csv": set_to_csv(leader_wallets),
                        "strategy_mode": _mode,
                        "paper_action_type": "INCREASE" if was_existing_position else "OPEN",
                        "entry_price": round(float(row.price), 8),
                        "average_entry_price": round(avg_price, 8),
                        "avg_entry_price_after": round(avg_price, 8),
                        "position_notional_usdt": round(new_size * avg_price, 6),
                        "size_before": round(float(previous.get("size") or 0.0), 10),
                        "size_added": round(size, 10),
                        "size_after": round(new_size, 10),
                        "paper_position_instance_id": position_instance_id,
                        "paper_decision_confidence": decision_confidence,
                    }
                )
                enrich_replay_evidence(event, position_key=key, replay_action=replay_action)
                is_fresh_opportunity_replay = row.source == "fresh_opportunity_cluster_local_simulation"
                v9_decision_text = str(event.get("v9_decision") or "").upper()
                explicit_expected_edge_guard = "HYPERSMART_SIMULATION_MIN_EXPECTED_EDGE_USDT" in os.environ
                if (
                    v9_pipeline_authoritative
                    and event.get("v9_accepted") is False
                    and is_fresh_opportunity_replay
                    and not (explicit_expected_edge_guard and v9_decision_text == "REJECT_EDGE_TOO_SMALL")
                ):
                    # The fresh-opportunity engine already applied the real-time
                    # edge/degradation/liquidity gate before creating this local
                    # replay row. V9 remains attached as evidence, but it must not
                    # erase the paper position solely because its secondary market
                    # feature vector is incomplete in the UI endpoint.
                    event["v9_authoritative"] = False
                    event["v9_override_reason"] = "FRESH_OPPORTUNITY_CLUSTER_ALREADY_ACCEPTED_FOR_LOCAL_SIMULATION"
                elif v9_pipeline_authoritative and event.get("v9_accepted") is False:
                    if previous_key_existed:
                        positions[key] = previous_snapshot
                    else:
                        positions.pop(key, None)
                    v9_reason = (
                        "EXPECTED_NET_EDGE_TOO_SMALL_AFTER_COSTS"
                        if v9_decision_text == "REJECT_EDGE_TOO_SMALL"
                        else "V9_PIPELINE_REFUSED_ENTRY"
                    )
                    event.update(
                        {
                            "bot_replay_action": "NO_TRADE",
                            "status": "REFUSED",
                            "estimated_net_pnl_usdc": None,
                            "fee_cost_usdc": 0.0,
                            "bot_position_size_after": round(float(previous_snapshot.get("size") or 0.0), 10),
                            "reason": v9_reason,
                            "v9_authoritative": True,
                            "paper_action_type": "NO_TRADE",
                        }
                    )
                    ledger_events.append(event)
                    continue
                positions[key]["last_replay_action"] = replay_action
                positions[key]["last_evidence_hash"] = str(event.get("evidence_hash") or "")
                positions[key]["last_paper_ref"] = str(event.get("paper_ref") or "")
                positions[key]["last_v9_decision"] = str(event.get("v9_decision") or "")
                positions[key]["last_v9_evidence_hash"] = str(event.get("v9_evidence_hash") or "")
                positions[key]["last_v9_reasons"] = list(event.get("v9_reasons") or [])
                ledger_events.append(event)
                continue

            if action in {"REDUCE", "CLOSE_LONG", "CLOSE_SHORT"}:
                key = position_key_for_row(row, direction, action, metrics)
                event["matched_position_key"] = encode_position_key(*key)
                previous = positions.get(key)
                if previous is None or previous["size"] <= 0:
                    event["reason"] = "NO_MATCHING_PAPER_POSITION_FOR_CLOSE"
                    ledger_events.append(event)
                    continue
                signal_age_for_exit = (
                    max_signal_age_ms + 1
                    if signal_age_value is None
                    else int(signal_age_value)
                )
                # Exit signals are allowed with a much larger window (10x) vs entries:
                # once the bot has an open paper position, it must be able to close it
                # when the leader closes, regardless of how old the signal is.
                if signal_age_for_exit > max_signal_age_ms * 10:
                    event["reason"] = "STALE_EXIT_SIGNAL"
                    ledger_events.append(event)
                    continue
                position_mode = str(previous.get("position_mode") or ("CONSENSUS_CLUSTER" if key[0] == "__consensus__" else "SINGLE_LEADER"))
                leader_wallets = csv_to_set(previous.get("leader_wallets_csv"))
                closed_wallets = csv_to_set(previous.get("closed_wallets_csv"))
                if position_mode == "CONSENSUS_CLUSTER" and leader_wallets and row.wallet_address.lower() not in leader_wallets:
                    event["reason"] = "NO_MATCHING_CONSENSUS_LEADER_FOR_CLOSE"
                    ledger_events.append(event)
                    continue
                size = abs(float(row.delta_size or row.fill_size or previous["size"]))
                if position_mode == "CONSENSUS_CLUSTER":
                    remaining_leaders = leader_wallets - closed_wallets if leader_wallets else set()
                    remaining_count = max(1, len(remaining_leaders))
                    if action.startswith("CLOSE"):
                        closed_after = set(closed_wallets)
                        closed_after.add(row.wallet_address.lower())
                        close_size = previous["size"] if leader_wallets and leader_wallets.issubset(closed_after) else previous["size"] / remaining_count
                        closed_wallets = closed_after
                    else:
                        leader_reduce_fraction = (
                            min(1.0, max(0.05, size / abs(float(row.previous_size or 0.0))))
                            if row.previous_size
                            else 0.5
                        )
                        close_size = min(previous["size"], (previous["size"] / remaining_count) * leader_reduce_fraction)
                else:
                    if action == "REDUCE" and row.previous_size:
                        leader_reduce_fraction = min(
                            1.0,
                            max(0.0, size / abs(float(row.previous_size or 0.0))),
                        )
                        close_size = min(previous["size"], previous["size"] * leader_reduce_fraction)
                    else:
                        close_size = previous["size"] if action.startswith("CLOSE") or size <= 0 else min(previous["size"], size)
                if direction == "LONG":
                    gross_pnl = (float(row.price) - previous["avg_price"]) * close_size
                else:
                    gross_pnl = (previous["avg_price"] - float(row.price)) * close_size
                exit_cost = close_size * float(row.price) * cost_bps / 10_000.0
                allocated_entry_cost = previous["entry_costs"] * (close_size / previous["size"])
                # Entry fees were already booked as realized cash cost at OPEN/ADD.
                # Do not subtract them again from the close delta or open MTM. Keep
                # round-trip PnL separately for per-position win/loss statistics.
                funding_cost = None
                funding_status = "FUNDING_SETTLEMENT_EVIDENCE_UNMEASURABLE"
                funding_evidence_count = 0
                try:
                    from hl_observer.paper_trading.funding_settlement import decouper

                    opened_ms = int(float(previous.get("opened_at_ms") or 0))
                    settlement_position = dict(previous)
                    settlement_position.setdefault("entry_ts_ms", opened_ms)
                    funding_evidence = decouper(
                        settlement_position,
                        now_ms=int(delta_event_time_ms(row) or current_ms),
                    )
                    funding_evidence_count = int(funding_evidence.get("settlement_evidence_count") or 0)
                    if opened_ms > 0 and funding_evidence.get("funding_certified") is True:
                        # The settlement module reports net funding PnL (+ received,
                        # - charged); accounting_truth expects a signed cost to subtract.
                        candidate_cost = -float(funding_evidence.get("net_funding_settled"))
                        if math.isfinite(candidate_cost):
                            funding_cost = candidate_cost
                            funding_status = "FUNDING_SETTLEMENTS_CERTIFIED"
                except Exception:
                    funding_cost = None
                partial_close_with_settlements = (
                    previous.get("funding_allocation_invalid") is True
                    or (close_size < previous["size"] - 1e-12 and funding_evidence_count > 0)
                )
                if partial_close_with_settlements:
                    # The current position model has no per-settlement quantity
                    # timeline, so it cannot allocate past settlements exactly
                    # across a partial close. Keep the close visible, but refuse
                    # to certify either partial or future aggregate PnL from it.
                    funding_cost = None
                    funding_status = "PARTIAL_CLOSE_FUNDING_ALLOCATION_UNMEASURABLE"
                close_delta_pnl = (
                    gross_pnl - exit_cost - funding_cost
                    if funding_cost is not None
                    else None
                )
                round_trip_net_pnl = (
                    gross_pnl - allocated_entry_cost - exit_cost - funding_cost
                    if funding_cost is not None
                    else None
                )
                notional_to_close = close_size * float(row.price)
                if action == "REDUCE":
                    refusal_reason = ""
                    if signal_age_for_exit > reduce_max_signal_age_ms:
                        refusal_reason = "STALE_REDUCE_REFUSED"
                    elif notional_to_close < min_reduce_notional_usdt:
                        refusal_reason = "MICRO_REDUCE_FEE_BLEED_REFUSED"
                    if refusal_reason:
                        event.update(
                            {
                                "bot_replay_action": "NO_TRADE",
                                "status": "REFUSED",
                                "estimated_net_pnl_usdc": None,
                                "gross_pnl_usdc": round(gross_pnl, 6),
                                "fee_cost_usdc": 0.0,
                                "bot_position_size_after": round(float(previous["size"]), 10),
                                "copied_notional_usdt": round(notional_to_close, 6),
                                "reason": refusal_reason,
                                "position_mode": position_mode,
                                "leader_wallets_csv": set_to_csv(leader_wallets),
                                "closed_wallets_csv": set_to_csv(closed_wallets),
                                "paper_action_type": "NO_TRADE",
                                "average_entry_price": round(float(previous["avg_price"]), 8),
                                "exit_price": round(float(row.price), 8),
                                "notional_closed_usdt": 0.0,
                                "remaining_notional_usdt": round(float(previous["size"]) * float(row.price), 6),
                                "reduce_fraction": 0.0,
                                "size_before": round(float(previous["size"]), 10),
                                "size_closed": 0.0,
                                "size_after": round(float(previous["size"]), 10),
                            }
                        )
                        enrich_replay_evidence(event, position_key=key, replay_action="NO_TRADE")
                        ledger_events.append(event)
                        continue
                remaining_size = max(0.0, previous["size"] - close_size)
                close_fraction = (close_size / previous["size"]) if previous["size"] > 0 else 0.0
                if remaining_size <= 1e-12:
                    positions.pop(key, None)
                else:
                    positions[key] = {
                        "strategy_mode": mode_of_position(previous),
                        "size": remaining_size,
                        "avg_price": previous["avg_price"],
                        "entry_costs": previous["entry_costs"] - allocated_entry_cost,
                        "highest_price": previous.get("highest_price", previous["avg_price"]),
                        "lowest_price": previous.get("lowest_price", previous["avg_price"]),
                        "opened_at_ms": previous.get("opened_at_ms", delta_event_time_ms(row) or current_ms),
                        "last_update_at_ms": delta_event_time_ms(row) or current_ms,
                        "source_delta_key": previous.get("source_delta_key", ""),
                        "paper_position_instance_id": previous.get("paper_position_instance_id"),
                        "paper_decision_confidence": previous.get("paper_decision_confidence"),
                        "position_mode": position_mode,
                        "leader_wallets_csv": set_to_csv(leader_wallets),
                        "closed_wallets_csv": set_to_csv(closed_wallets),
                        "seen_cluster_ids_csv": str(previous.get("seen_cluster_ids_csv") or ""),
                        "last_cluster_id": str(previous.get("last_cluster_id") or ""),
                        "last_reduce_fraction": close_fraction,
                        "last_notional_closed_usdt": close_size * float(row.price),
                        "entry_count": int(previous.get("entry_count") or 0),
                        "increase_count": int(previous.get("increase_count") or 0),
                        "reduce_count": int(previous.get("reduce_count") or 0) + 1,
                    }
                    for field in funding_position_fields:
                        if field in previous:
                            positions[key][field] = previous[field]
                    if partial_close_with_settlements:
                        positions[key]["funding_allocation_invalid"] = True
                replay_action = (
                    "PAPER_CONSENSUS_CLOSE_REPLAYED"
                    if action.startswith("CLOSE") and position_mode == "CONSENSUS_CLUSTER"
                    else "PAPER_CLOSE_REPLAYED"
                    if action.startswith("CLOSE")
                    else "PAPER_CONSENSUS_REDUCE_REPLAYED"
                    if position_mode == "CONSENSUS_CLUSTER"
                    else "PAPER_REDUCE_REPLAYED"
                )
                event.update(
                    {
                        "bot_replay_action": replay_action,
                        "status": "LOCAL_REPLAY",
                        # Round-trip result for episode statistics. The separate cash delta
                        # below excludes entry fees already debited when the position opened.
                        "estimated_net_pnl_usdc": round(round_trip_net_pnl, 6) if round_trip_net_pnl is not None else None,
                        "paper_cash_delta_usdc": round(close_delta_pnl, 6) if close_delta_pnl is not None else None,
                        "close_delta_pnl_usdc": round(close_delta_pnl, 6) if close_delta_pnl is not None else None,
                        "known_cost_net_pnl_usdc": round(gross_pnl - allocated_entry_cost - exit_cost, 6),
                        "round_trip_net_pnl_usdc": round(round_trip_net_pnl, 6) if round_trip_net_pnl is not None else None,
                        "pnl_strict": close_delta_pnl is not None and round_trip_net_pnl is not None,
                        "pnl_accounting_status": (
                            "STRICT_ALL_COSTS_KNOWN"
                            if close_delta_pnl is not None and round_trip_net_pnl is not None
                            else funding_status
                        ),
                        "funding_cost_usdc": funding_cost,
                        "funding_settlement_evidence_count": funding_evidence_count,
                        "gross_pnl_usdc": round(gross_pnl, 6),
                        "fee_cost_usdc": round(exit_cost, 6),
                        "entry_cost_carried_usdc": round(allocated_entry_cost, 6),
                        "total_round_trip_cost_usdc": round(allocated_entry_cost + exit_cost, 6),
                        "fee_already_embedded_in_entry_price": False,
                        "fee_already_embedded_in_exit_price": False,
                        "bot_position_size_after": round(remaining_size, 10),
                        "copied_notional_usdt": round(close_size * float(row.price), 6),
                        "reason": "LOCAL_REPLAY_ONLY_NOT_AN_ORDER",
                        "position_mode": position_mode,
                        "leader_wallets_csv": set_to_csv(leader_wallets),
                        "closed_wallets_csv": set_to_csv(closed_wallets),
                        "strategy_mode": mode_of_position(previous),
                        "paper_action_type": "CLOSE" if action.startswith("CLOSE") else "REDUCE",
                        "average_entry_price": round(float(previous["avg_price"]), 8),
                        "exit_price": round(float(row.price), 8),
                        "notional_closed_usdt": round(close_size * float(row.price), 6),
                        "remaining_notional_usdt": round(remaining_size * float(row.price), 6),
                        "reduce_fraction": round(close_fraction, 6),
                        "size_before": round(float(previous["size"]), 10),
                        "size_closed": round(close_size, 10),
                        "size_after": round(remaining_size, 10),
                        "paper_position_instance_id": previous.get("paper_position_instance_id"),
                        "paper_decision_confidence": previous.get("paper_decision_confidence"),
                    }
                )
                enrich_replay_evidence(event, position_key=key, replay_action=replay_action)
                if key in positions:
                    positions[key]["last_replay_action"] = replay_action
                    positions[key]["last_evidence_hash"] = str(event.get("evidence_hash") or "")
                    positions[key]["last_paper_ref"] = str(event.get("paper_ref") or "")
                    positions[key]["last_v9_decision"] = str(event.get("v9_decision") or "")
                    positions[key]["last_v9_evidence_hash"] = str(event.get("v9_evidence_hash") or "")
                    positions[key]["last_v9_reasons"] = list(event.get("v9_reasons") or [])
                ledger_events.append(event)
                continue

            event["reason"] = "UNSUPPORTED_DELTA_FOR_REPLAY"
            ledger_events.append(event)

        mid_prices = mid_prices or {}
        # V9 — sortie disciplinee SL/TP (scalping) au PRIX REEL, independante du leader: encaisse
        # vite un petit gain (take-profit) et coupe vite une perte (stop-loss), pour la distribution
        # "beaucoup de petits gains". Le PnL est realise au vrai mid courant (= ce qu'un ordre TP/SL
        # aurait capture), donc honnete. Non bloquant. Pilotable par env HYPERSMART_SLTP_*.
        # Desactive par defaut en V12: la simulation baseline suit les reduce/close leaders.
        sltp_runtime_cfg = None
        try:
            from hl_observer.paper_trading.sltp_runtime import sltp_config_from_env

            # V26 L2 : wrapper barrieres ajustees a la volatilite (flag OFF = passthrough exact)
            from hl_observer.paper_trading.vol_adjusted_barriers import (
                apply_sltp_exits_vol_adjusted as apply_sltp_exits,
            )
            sltp_runtime_cfg = sltp_config_from_env()
            apply_sltp_exits(positions, ledger_events, mid_prices, cost_bps=cost_bps, now_ms=current_ms, config=sltp_runtime_cfg)
        except Exception:
            sltp_runtime_cfg = None
            pass
        open_positions: list[dict[str, Any]] = []
        unrealized_pnl = 0.0
        open_exposure_usdt = 0.0
        open_notional_usdt = 0.0
        persisted_positions: dict[str, dict[str, Any]] = {}
        for (wallet, coin, direction), position in positions.items():
            mark_price = mid_prices.get(coin)
            if mark_price is None:
                mark_price = position["avg_price"]
            position_notional = abs(position["size"] * mark_price)      # leveraged notional (true HL size)
            position_margin = position_notional / simulation_leverage    # capital deployed (margin at risk)
            open_exposure_usdt += position_margin
            open_notional_usdt += position_notional
            if direction == "LONG":
                gross_unrealized = (mark_price - position["avg_price"]) * position["size"]
            else:
                gross_unrealized = (position["avg_price"] - mark_price) * position["size"]
            exit_cost_estimate = abs(position["size"] * mark_price) * cost_bps / 10_000.0
            # Entry fees were already debited from cash at OPEN/ADD. Only the unrealized
            # gross move and an estimated exit fee belong in current equity from here.
            net_unrealized = gross_unrealized - exit_cost_estimate
            unrealized_pnl += net_unrealized
            open_positions.append(
                {
                    "wallet_address": wallet,
                    "coin": coin,
                    "direction": direction,
                    "position_mode": position.get("position_mode") or ("CONSENSUS_CLUSTER" if wallet == "__consensus__" else "SINGLE_LEADER"),
                    "leader_wallets_count": len(csv_to_set(position.get("leader_wallets_csv"))),
                    "closed_wallets_count": len(csv_to_set(position.get("closed_wallets_csv"))),
                    "size": round(position["size"], 10),
                    "avg_entry_price": round(position["avg_price"], 8),
                    "mark_price": round(mark_price, 8),
                    "notional_usdt": round(position_notional, 6),
                    "margin_usdt": round(position_margin, 6),
                    "leverage": round(simulation_leverage, 2),
                    "entry_costs_remaining": round(position["entry_costs"], 6),
                    "unrealized_pnl_usdc": round(net_unrealized, 6),
                    "opened_at_ms": int(position.get("opened_at_ms") or 0),
                    "last_update_at_ms": int(position.get("last_update_at_ms") or 0),
                    "source_delta_key": str(position.get("source_delta_key") or ""),
                    "paper_position_instance_id": position.get("paper_position_instance_id"),
                    "paper_decision_confidence": position.get("paper_decision_confidence"),
                    "last_replay_action": str(position.get("last_replay_action") or ""),
                    "last_evidence_hash": str(position.get("last_evidence_hash") or ""),
                    "last_paper_ref": str(position.get("last_paper_ref") or ""),
                    "last_v9_decision": str(position.get("last_v9_decision") or ""),
                    "last_v9_evidence_hash": str(position.get("last_v9_evidence_hash") or ""),
                    "last_v9_reasons": list(position.get("last_v9_reasons") or []),
                    "last_reduce_fraction": round(float(position.get("last_reduce_fraction") or 0.0), 6),
                    "last_notional_closed_usdt": round(float(position.get("last_notional_closed_usdt") or 0.0), 6),
                    "entry_count": int(position.get("entry_count") or 0),
                    "increase_count": int(position.get("increase_count") or 0),
                    "reduce_count": int(position.get("reduce_count") or 0),
                    "research_only": True,
                }
            )
            persisted_positions[encode_position_key(wallet, coin, direction)] = {
                "wallet_address": wallet,
                "coin": coin,
                "direction": direction,
                "size": round(float(position["size"]), 12),
                "avg_price": round(float(position["avg_price"]), 12),
                "entry_costs": round(float(position["entry_costs"]), 12),
                "highest_price": round(float(position.get("highest_price", position["avg_price"])), 12),
                "lowest_price": round(float(position.get("lowest_price", position["avg_price"])), 12),
                "opened_at_ms": int(position.get("opened_at_ms") or 0),
                "last_update_at_ms": int(position.get("last_update_at_ms") or 0),
                "source_delta_key": str(position.get("source_delta_key") or ""),
                "paper_position_instance_id": position.get("paper_position_instance_id"),
                "paper_decision_confidence": position.get("paper_decision_confidence"),
                "position_mode": str(position.get("position_mode") or ("CONSENSUS_CLUSTER" if wallet == "__consensus__" else "SINGLE_LEADER")),
                "leader_wallets_csv": str(position.get("leader_wallets_csv") or wallet),
                "closed_wallets_csv": str(position.get("closed_wallets_csv") or ""),
                "seen_cluster_ids_csv": str(position.get("seen_cluster_ids_csv") or ""),
                "last_cluster_id": str(position.get("last_cluster_id") or ""),
                "last_replay_action": str(position.get("last_replay_action") or ""),
                "last_evidence_hash": str(position.get("last_evidence_hash") or ""),
                "last_paper_ref": str(position.get("last_paper_ref") or ""),
                "last_v9_decision": str(position.get("last_v9_decision") or ""),
                "last_v9_evidence_hash": str(position.get("last_v9_evidence_hash") or ""),
                "last_v9_reasons": list(position.get("last_v9_reasons") or []),
                "last_reduce_fraction": round(float(position.get("last_reduce_fraction") or 0.0), 12),
                "last_notional_closed_usdt": round(float(position.get("last_notional_closed_usdt") or 0.0), 12),
                "entry_count": int(position.get("entry_count") or 0),
                "increase_count": int(position.get("increase_count") or 0),
                "reduce_count": int(position.get("reduce_count") or 0),
            }
        open_positions.sort(key=lambda item: abs(float(item["unrealized_pnl_usdc"])), reverse=True)
        display_ledger_events = ledger_events[-max_events:]
        important_ledger_events = [
            row
            for row in ledger_events
            if row.get("status") == "LOCAL_REPLAY"
        ][-120:]
        new_ledger_events = ledger_events[initial_ledger_length:]
        new_realized_delta, new_cash_accounting_complete = sum_local_paper_cash_deltas(new_ledger_events)
        cash_accounting_complete = cash_accounting_complete and new_cash_accounting_complete
        realized_net_pnl = float(existing_realized_pnl_usdc or 0.0) + new_realized_delta
        new_entry_costs_paid = sum(
            float(row.get("fee_cost_usdc") or 0.0)
            for row in new_ledger_events
            if row.get("bot_replay_action") in entry_replay_actions
        )
        new_exit_costs_paid = sum(
            float(row.get("fee_cost_usdc") or 0.0)
            for row in new_ledger_events
            if row.get("bot_replay_action") in exit_replay_actions
        )
        entry_costs_paid = float(existing_entry_costs_paid_usdc or 0.0) + new_entry_costs_paid
        exit_costs_paid = float(existing_exit_costs_paid_usdc or 0.0) + new_exit_costs_paid
        new_reproduced_entries = sum(
            1
            for row in new_ledger_events
            if row.get("bot_replay_action") in entry_replay_actions
        )
        new_reproduced_exits = sum(
            1
            for row in new_ledger_events
            if row.get("bot_replay_action") in exit_replay_actions
        )
        reproduced_entries = int(existing_reproduced_entries_total or 0) + new_reproduced_entries
        reproduced_exits = int(existing_reproduced_exits_total or 0) + new_reproduced_exits
        refused = sum(1 for row in ledger_events if row.get("status") == "REFUSED")
        # Chaque cout est deja compte UNE FOIS dans son chiffre : les frais d'ENTREE sont
        # dans l'unrealized tant que la position est ouverte, puis dans le realise des
        # qu'elle est fermee. Ne RIEN soustraire ici : `entry_costs_paid` est un indicateur
        # d'affichage, pas une charge supplementaire. (Le soustraire ici doublerait.)
        total_pnl = realized_net_pnl + unrealized_pnl
        current_equity_usdt = starting_equity_usdt + total_pnl
        free_equity_usdt = current_equity_usdt - open_exposure_usdt
        exposure_pct = (open_exposure_usdt / current_equity_usdt * 100.0) if current_equity_usdt > 0 else 0.0
        # Winrate par POSITION (round-trip), PAS par event. BUG 2026-06-26: on comptait chaque
        # REDUCE partiel comme un "trade" -> une position reduite 9x = 9 trades (souvent comptes
        # perdants) -> winrate FAUSSEMENT bas. Correct: on somme le PnL realise par
        # matched_position_key et on classe gagnant/perdant sur le TOTAL de la position.
        # A trade statistic represents one strictly measured opening-to-zero
        # episode. Partial reductions remain realized PnL, not closed trades.
        closed_episodes = closed_paper_episodes(ledger_events)
        _round_trip = [episode.net_pnl_usdc for episode in closed_episodes]
        winning_trades = sum(1 for _p in _round_trip if _p > 0)
        losing_trades = sum(1 for _p in _round_trip if _p < 0)
        closed_trades = sum(1 for _p in _round_trip if _p != 0)
        winrate_pct = round(winning_trades / closed_trades * 100.0, 1) if closed_trades else 0.0
        # Profit factor = gains totaux / pertes totales. C'est LA metrique qui compte pour une
        # strategie "coupe les perdants / laisse courir les gagnants": un winrate <50% est NORMAL
        # et RENTABLE tant que profit_factor > 1 (les gagnants pesent plus que les perdants).
        _gross_win = sum(_p for _p in _round_trip if _p > 0)
        _gross_loss = -sum(_p for _p in _round_trip if _p < 0)
        profit_factor = round(_gross_win / _gross_loss, 3) if _gross_loss > 0 else None
        avg_win_usdc = round(_gross_win / winning_trades, 6) if winning_trades else 0.0
        avg_loss_usdc = round(-_gross_loss / losing_trades, 6) if losing_trades else 0.0
        entry_cost_guard_reasons: Counter[str] = Counter()
        entry_cost_guard_blocks = 0
        for row in ledger_events:
            reason_text = str(row.get("reason") or "")
            has_guard = reason_text.startswith("ENTRY_COST_GUARD:") or bool(row.get("entry_cost_guard"))
            if not has_guard:
                continue
            if row.get("status") == "REFUSED":
                entry_cost_guard_blocks += 1
            guard_reason_text = str(row.get("entry_cost_guard_reasons") or "")
            if not guard_reason_text and reason_text.startswith("ENTRY_COST_GUARD:"):
                guard_reason_text = reason_text.split(":", 1)[1]
            for reason in guard_reason_text.replace(",", "|").split("|"):
                clean_reason = reason.strip()
                if clean_reason:
                    entry_cost_guard_reasons[clean_reason] += 1

        return {
            "events": list(reversed(display_ledger_events[-240:])),
            "important_events": list(reversed(important_ledger_events[-120:])),
            "ledger_events": ledger_events,
            "new_ledger_events": new_ledger_events,
            "processed_delta_keys": sorted(processed_keys)[-10_000:],
            "virtual_positions_state": persisted_positions,
            "reproduced_entries": reproduced_entries,
            "reproduced_exits": reproduced_exits,
            "refused": refused,
            "winning_trades": winning_trades,
            "losing_trades": losing_trades,
            "closed_trades": closed_trades,
            "winrate_pct": winrate_pct,
            "profit_factor": profit_factor,
            "avg_win_usdc": avg_win_usdc,
            "avg_loss_usdc": avg_loss_usdc,
            "entry_cost_guard_summary": {
                "active": entry_cost_guard_blocks > 0,
                "blocked_events": entry_cost_guard_blocks,
                "top_reasons": [
                    {"reason": reason, "count": count}
                    for reason, count in entry_cost_guard_reasons.most_common(12)
                ],
                "paper_only": True,
                "real_execution": False,
            },
            "open_local_positions": len(positions),
            "open_positions": open_positions[:25],
            "paper_cash_accounting_complete": cash_accounting_complete,
            "paper_cash_accounting_status": "COMPLETE" if cash_accounting_complete else "UNMEASURABLE_STRICT_LEDGER_CASH_DELTA",
            "realized_net_pnl_usdc": round(realized_net_pnl, 6) if cash_accounting_complete else None,
            "unrealized_pnl_usdc": round(unrealized_pnl, 6),
            "estimated_net_pnl_usdc": round(total_pnl, 6) if cash_accounting_complete else None,
            "starting_equity_usdt": round(starting_equity_usdt, 6),
            "current_equity_usdt": round(current_equity_usdt, 6) if cash_accounting_complete else None,
            "free_equity_usdt": round(free_equity_usdt, 6) if cash_accounting_complete else None,
            "open_exposure_usdt": round(open_exposure_usdt, 6),
            "open_notional_usdt": round(open_notional_usdt, 6),
            "leverage": round(simulation_leverage, 2),
            "open_exposure_pct": round(exposure_pct, 6) if cash_accounting_complete else None,
            "entry_costs_paid_usdc": round(entry_costs_paid, 6),
            "exit_costs_paid_usdc": round(exit_costs_paid, 6),
            "total_costs_paid_usdc": round(entry_costs_paid + exit_costs_paid, 6),
            "new_realized_delta_usdc": round(new_realized_delta, 6) if cash_accounting_complete else None,
            "new_reproduced_entries": new_reproduced_entries,
            "new_reproduced_exits": new_reproduced_exits,
            "cost_model_bps": cost_bps,
            "filter_diagnostics": dict(filter_diagnostics),
            "fresh_entry_diagnostics": dict(fresh_entry_diagnostics),
            "prefilter_skips": prefilter_skips[-120:],
            "prefilter_skip_count": len(prefilter_skips),
            "magic_profile": {
                "mode": "fresh_leader_following_simulation",
                "starting_equity_usdt": starting_equity_usdt,
                "max_position_notional_usdt": max_position_notional_usdt,
                "max_open_positions": max_open_positions,
                "min_edge_required_bps": min_edge_required_bps,
                "max_signal_age_seconds": int(max_signal_age_ms / 1000),
                "consensus_window_seconds": int(consensus_window_ms / 1000),
                "consensus_policy": "boost if several leaders open same coin/side in the fresh window; 4s clusters are strongest; solo entries require stronger edge and fresh timing",
                "adaptive_loss_cooldown_policy": "new entries pause on coins/leaders losing in this session unless 3+ wallets form a fresh consensus",
                "consensus_position_policy": "one shared local position per coin/side consensus cluster; duplicate leaders confirm the cluster instead of multiplying exposure",
                "entries_allowed": (
                    ["OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"]
                    if allow_add_as_entry
                    else ["OPEN_LONG", "OPEN_SHORT"]
                ),
                "add_policy": (
                    "ADD/INCREASE can create a first local entry only when 3+ leaders form a fresh same-coin/same-side consensus and edge gates pass"
                    if allow_add_as_entry
                    else "ADD/INCREASE allowed only when the bot already has the matching virtual position; it cannot create an initial entry because the original open was missed"
                ),
                "holding_policy": "hold_until_matching_leader_reduce_or_close; calibrated local SL/TP can close paper positions at real marks when enabled",
                "stop_loss_policy": (
                    f"enabled_at_{sltp_runtime_cfg.stop_loss_bps}_bps_real_mark_local_paper"
                    if sltp_runtime_cfg
                    else "disabled; no local stop-loss without env opt-in"
                ),
                "take_profit_policy": (
                    f"enabled_at_{sltp_runtime_cfg.take_profit_bps}_bps_real_mark_local_paper"
                    if sltp_runtime_cfg
                    else "disabled; no local take-profit without env opt-in"
                ),
                "trailing_stop_policy": (
                    f"enabled_at_{sltp_runtime_cfg.trailing_stop_bps}_bps_real_mark_local_paper"
                    if sltp_runtime_cfg and sltp_runtime_cfg.trailing_stop_bps is not None
                    else "disabled; no local trailing stop without env opt-in"
                ),
                "red_pnl_exit_policy": "never_exit_only_because_unrealized_pnl_is_negative",
                "execution": "forbidden",
            },
            "message": "Simulation locale sans argent: le bot ouvre/ferme des positions virtuelles sur deltas leaders frais, exige un edge mesurable, applique les couts, sans execution reelle ni garantie.",
        }

    def build_bot_equity_candles(events: list[dict[str, Any]], *, max_points: int = 120) -> list[dict[str, Any]]:
        pnl_events = [
            row
            for row in sorted(events, key=lambda item: item.get("observed_at_ms") or 0)
            if row.get("status") == "LOCAL_REPLAY"
            and not pnl_row_is_non_strict(row)
            and paper_cash_delta_usdc(row) is not None
        ]
        if len(pnl_events) > max_points:
            pnl_events = pnl_events[-max_points:]
        candles: list[dict[str, Any]] = []
        equity = 0.0
        previous_ha_open: float | None = None
        previous_ha_close: float | None = None
        for index, row in enumerate(pnl_events):
            pnl = float(paper_cash_delta_usdc(row) or 0.0)
            open_value = equity
            close_value = equity + pnl
            high_value = max(open_value, close_value)
            low_value = min(open_value, close_value)
            ha_close = (open_value + high_value + low_value + close_value) / 4.0
            ha_open = (open_value + close_value) / 2.0 if previous_ha_open is None else (previous_ha_open + previous_ha_close) / 2.0
            ha_high = max(high_value, ha_open, ha_close)
            ha_low = min(low_value, ha_open, ha_close)
            equity = close_value
            previous_ha_open = ha_open
            previous_ha_close = ha_close
            candles.append(
                {
                    "index": index,
                    "wallet_address": row.get("wallet_address"),
                    "coin": row.get("coin"),
                    "timestamp_ms": row.get("observed_at_ms"),
                    "pnl_usdc": round(pnl, 6),
                    "equity_open": round(open_value, 6),
                    "equity_close": round(close_value, 6),
                    "ha_open": round(ha_open, 6),
                    "ha_high": round(ha_high, 6),
                    "ha_low": round(ha_low, 6),
                    "ha_close": round(ha_close, 6),
                    "color": "green" if pnl >= 0 else "red",
                    "source": row.get("bot_replay_action") or "local_reproduction_replay",
                }
            )
        return candles

    def compact_bot_simulation_for_api(bot: dict[str, Any]) -> dict[str, Any]:
        hidden_keys = {
            "ledger_events",
            "new_ledger_events",
            "processed_delta_keys",
            "virtual_positions_state",
        }
        compact = {
            key: value
            for key, value in bot.items()
            if key not in hidden_keys
        }
        compact["events"] = list(bot.get("events") or [])[:60]
        compact["open_positions"] = list(bot.get("open_positions") or [])[:25]
        compact["api_payload_compacted"] = True
        compact["full_details_location"] = "logs/logs a envoyer"
        return compact

    def initial_simulation_equity_point(timestamp_ms: int | None = None) -> dict[str, Any]:
        return {
            "timestamp_ms": int(timestamp_ms or state.simulation_started_at_ms or now_ms()),
            "current_pnl_usdc": 0.0,
            "current_equity_usdt": round(float(state.simulation_starting_equity_usdt or PAPER_EQUITY_USD), 6),
            "realized_pnl_usdc": 0.0,
            "unrealized_pnl_usdc": 0.0,
            "open_exposure_usdt": 0.0,
            "open_positions": 0,
            "source": "SESSION_START",
        }

    def simulation_equity_point(bot_simulation: dict[str, Any], timestamp_ms: int) -> dict[str, Any]:
        open_positions_count = int(bot_simulation.get("open_local_positions") or 0)
        return {
            "timestamp_ms": int(timestamp_ms),
            "current_pnl_usdc": round(float(bot_simulation.get("estimated_net_pnl_usdc") or 0.0), 6),
            "current_equity_usdt": round(float(bot_simulation.get("current_equity_usdt") or state.simulation_starting_equity_usdt), 6),
            "realized_pnl_usdc": round(float(bot_simulation.get("realized_net_pnl_usdc") or 0.0), 6),
            "unrealized_pnl_usdc": round(float(bot_simulation.get("unrealized_pnl_usdc") or 0.0), 6),
            "open_exposure_usdt": round(float(bot_simulation.get("open_exposure_usdt") or 0.0), 6),
            "open_positions": open_positions_count,
            "reproduced_entries": int(bot_simulation.get("reproduced_entries") or 0),
            "reproduced_exits": int(bot_simulation.get("reproduced_exits") or 0),
            "refused": int(bot_simulation.get("refused") or 0),
            "source": "MARK_TO_MARKET" if open_positions_count else "SESSION_EQUITY",
        }

    def append_simulation_equity_history(bot_simulation: dict[str, Any], timestamp_ms: int) -> None:
        if bot_simulation.get("paper_cash_accounting_complete") is False:
            return
        if not state.simulation_equity_history:
            state.simulation_equity_history.append(initial_simulation_equity_point(state.simulation_started_at_ms))

        # The lightweight /api/simulation/status endpoint is the authoritative
        # live mark-to-market source for simulation_v2.html. The heavier
        # /api/simulation/overview endpoint still computes useful diagnostics,
        # but it uses a different legacy exposure convention. Mixing its
        # MARK_TO_MARKET points with FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID
        # points makes the metagraph jump up/down with fake-looking spikes.
        # Once the fast source is active, overview must stop writing graph
        # points; the positions/ledger are still updated above.
        if any(
            isinstance(row, dict)
            and str(row.get("source") or "") == "FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID"
            for row in state.simulation_equity_history[-20:]
        ):
            return

        def append_point(point: dict[str, Any], *, force: bool = False) -> None:
            last = state.simulation_equity_history[-1]
            last_ts = int(last.get("timestamp_ms") or 0)
            point_ts = int(point.get("timestamp_ms") or timestamp_ms)
            if point_ts <= last_ts:
                point_ts = last_ts + 1
                point["timestamp_ms"] = point_ts
            changed = any(
                abs(float(point.get(key) or 0.0) - float(last.get(key) or 0.0)) > 1e-9
                for key in ("current_pnl_usdc", "current_equity_usdt", "realized_pnl_usdc", "unrealized_pnl_usdc", "open_exposure_usdt")
            ) or int(point.get("open_positions") or 0) != int(last.get("open_positions") or 0)
            elapsed_enough = point_ts - last_ts >= 1_000
            if force or changed or elapsed_enough:
                state.simulation_equity_history.append(point)
                state.simulation_equity_history[:] = state.simulation_equity_history[-5_000:]

        for event in sorted(bot_simulation.get("new_ledger_events") or [], key=lambda item: int(item.get("observed_at_ms") or 0)):
            if not isinstance(event, dict) or paper_cash_delta_usdc(event) is None:
                continue
            if event.get("status") != "LOCAL_REPLAY":
                continue
            previous = state.simulation_equity_history[-1]
            next_pnl = float(previous.get("current_pnl_usdc") or 0.0) + float(paper_cash_delta_usdc(event) or 0.0)
            append_point(
                {
                    "timestamp_ms": int(event.get("observed_at_ms") or timestamp_ms),
                    "current_pnl_usdc": round(next_pnl, 6),
                    "current_equity_usdt": round(float(state.simulation_starting_equity_usdt or PAPER_EQUITY_USD) + next_pnl, 6),
                    "realized_pnl_usdc": round(next_pnl, 6),
                    "unrealized_pnl_usdc": 0.0,
                    "open_exposure_usdt": previous.get("open_exposure_usdt") or 0.0,
                    "open_positions": previous.get("open_positions") or 0,
                    "source": event.get("bot_replay_action") or "LOCAL_REPLAY",
                    "source_delta_key": event.get("delta_key"),
                    "wallet_address": event.get("wallet_address"),
                    "coin": event.get("coin"),
                },
                force=True,
            )
        append_point(simulation_equity_point(bot_simulation, timestamp_ms))

    def build_session_equity_candles(history: list[dict[str, Any]], *, max_points: int = 240) -> list[dict[str, Any]]:
        points = [
            row
            for row in sorted(history, key=lambda item: int(item.get("timestamp_ms") or 0))
            if isinstance(row, dict) and row.get("current_pnl_usdc") is not None
        ]
        if len(points) < 2:
            return []
        if len(points) > max_points + 1:
            points = points[-(max_points + 1):]
        candles: list[dict[str, Any]] = []
        previous_ha_open: float | None = None
        previous_ha_close: float | None = None
        for index in range(1, len(points)):
            previous = points[index - 1]
            row = points[index]
            open_value = float(previous.get("current_pnl_usdc") or 0.0)
            close_value = float(row.get("current_pnl_usdc") or 0.0)
            high_value = max(open_value, close_value)
            low_value = min(open_value, close_value)
            ha_close = (open_value + high_value + low_value + close_value) / 4.0
            ha_open = (open_value + close_value) / 2.0 if previous_ha_open is None else (previous_ha_open + previous_ha_close) / 2.0
            ha_high = max(high_value, ha_open, ha_close)
            ha_low = min(low_value, ha_open, ha_close)
            previous_ha_open = ha_open
            previous_ha_close = ha_close
            candles.append(
                {
                    "index": len(candles),
                    "wallet_address": "simulation",
                    "coin": "PORTEFEUILLE",
                    "timestamp_ms": row.get("timestamp_ms"),
                    "pnl_usdc": round(close_value - open_value, 6),
                    "equity_open": round(open_value, 6),
                    "equity_close": round(close_value, 6),
                    "ha_open": round(ha_open, 6),
                    "ha_high": round(ha_high, 6),
                    "ha_low": round(ha_low, 6),
                    "ha_close": round(ha_close, 6),
                    "color": "green" if close_value >= open_value else "red",
                    "source": row.get("source") or "session_equity_history",
                    "current_equity_usdt": row.get("current_equity_usdt"),
                    "realized_pnl_usdc": row.get("realized_pnl_usdc"),
                    "unrealized_pnl_usdc": row.get("unrealized_pnl_usdc"),
                    "open_exposure_usdt": row.get("open_exposure_usdt"),
                }
            )
        return candles

    def build_pnl_consistency(equity: dict[str, Any]) -> dict[str, Any]:
        starting = safe_float(equity.get("starting_equity_usdt"), PAPER_EQUITY_USD)
        realized = safe_float(equity.get("realized_pnl_usdc"), 0.0)
        unrealized = safe_float(equity.get("unrealized_pnl_usdc"), 0.0)
        reported_total = safe_float(equity.get("current_pnl_usdc"), 0.0)
        reported_equity = safe_float(equity.get("current_equity_usdt"), starting)
        recomputed_total = round(realized + unrealized, 6)
        recomputed_equity = round(starting + recomputed_total, 6)
        pnl_delta = round(reported_total - recomputed_total, 6)
        equity_delta = round(reported_equity - recomputed_equity, 6)
        ok = abs(pnl_delta) <= 0.00001 and abs(equity_delta) <= 0.00001
        return {
            "status": "OK" if ok else "MISMATCH",
            "ok": ok,
            "starting_equity_usdt": round(starting, 6),
            "reported_total_pnl_usdc": round(reported_total, 6),
            "reported_equity_usdt": round(reported_equity, 6),
            "recomputed_total_pnl_usdc": recomputed_total,
            "recomputed_equity_usdt": recomputed_equity,
            "realized_pnl_usdc": round(realized, 6),
            "unrealized_pnl_usdc": round(unrealized, 6),
            "pnl_delta_usdc": pnl_delta,
            "equity_delta_usdt": equity_delta,
            "beginner_formula": "solde fictif = capital depart + gain/perte encaisse + gain/perte en cours",
            "display_note": (
                "Le solde affiche est coherent avec le PnL simule."
                if ok
                else "Incoherence detectee: verifier historique, positions ouvertes et logs avant interpretation."
            ),
        }

    def build_ledger_spike_links(
        history: list[dict[str, Any]],
        ledger_events: list[dict[str, Any]],
        *,
        threshold_usdc: float = 0.75,
        window_ms: int = 2_000,
    ) -> dict[str, Any]:
        points = [
            row
            for row in sorted(history, key=lambda item: int(item.get("timestamp_ms") or 0))
            if isinstance(row, dict) and row.get("current_equity_usdt") is not None
        ]
        typed_events = [
            row
            for row in ledger_events
            if isinstance(row, dict) and row.get("observed_at_ms") is not None
        ]
        spikes: list[dict[str, Any]] = []
        largest = 0.0
        for previous, current in zip(points, points[1:], strict=False):
            previous_equity = safe_float(previous.get("current_equity_usdt"), 0.0)
            current_equity = safe_float(current.get("current_equity_usdt"), previous_equity)
            jump = current_equity - previous_equity
            largest = max(largest, abs(jump))
            if abs(jump) < threshold_usdc:
                continue
            current_ts = int(current.get("timestamp_ms") or 0)
            nearby_context_events = [
                {
                    "delta_key": event.get("delta_key"),
                    "observed_at_ms": event.get("observed_at_ms"),
                    "coin": event.get("coin"),
                    "wallet_address": event.get("wallet_address"),
                    "bot_replay_action": event.get("bot_replay_action"),
                    "paper_action_type": event.get("paper_action_type"),
                    "status": event.get("status"),
                    "estimated_net_pnl_usdc": event.get("estimated_net_pnl_usdc"),
                    "fee_cost_usdc": event.get("fee_cost_usdc"),
                    "reason": event.get("reason"),
                    "evidence_hash": event.get("evidence_hash"),
                }
                for event in typed_events
                if abs(int(event.get("observed_at_ms") or 0) - current_ts) <= window_ms
            ][:8]
            nearby_pnl_events = [
                event for event in nearby_context_events if ledger_event_can_move_pnl(event)
            ]
            explained_by_market_mark = graph_spike_is_mark_to_market(previous, current)
            spikes.append(
                {
                    "timestamp_ms": current_ts,
                    "jump_usdc": round(jump, 6),
                    "from_equity_usdc": round(previous_equity, 6),
                    "to_equity_usdc": round(current_equity, 6),
                    "from_source": previous.get("source"),
                    "to_source": current.get("source"),
                    "nearby_ledger_events_count": len(nearby_pnl_events),
                    "nearby_ledger_events": nearby_pnl_events,
                    "nearby_context_events_count": len(nearby_context_events),
                    "nearby_context_events": nearby_context_events,
                    "explained_by_nearby_ledger_event": bool(nearby_pnl_events),
                    "explained_by_mark_to_market": explained_by_market_mark,
                    "explanation": (
                        "MARK_TO_MARKET_PRICE_MOVE_ON_OPEN_PAPER_POSITIONS"
                        if explained_by_market_mark
                        else ("LEDGER_EVENT_NEARBY" if nearby_pnl_events else "UNEXPLAINED")
                    ),
                    "explained": bool(nearby_pnl_events) or explained_by_market_mark,
                }
            )
        unexplained = [row for row in spikes if not row.get("explained")]
        return {
            "threshold_usdc": threshold_usdc,
            "window_ms": window_ms,
            "history_points": len(points),
            "ledger_events_checked": len(typed_events),
            "largest_abs_jump_usdc": round(largest, 6),
            "spike_count": len(spikes),
            "unexplained_spike_count": len(unexplained),
            "recent_spikes": spikes[-20:],
            "status": "OK" if not unexplained else "UNEXPLAINED_SPIKES_NEED_LEDGER_REVIEW",
            "read_only": True,
            "execution": "forbidden",
        }

    def graph_spike_is_mark_to_market(previous: dict[str, Any], current: dict[str, Any]) -> bool:
        previous_source = str(previous.get("source") or "")
        current_source = str(current.get("source") or "")
        if previous_source != "FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID":
            return False
        if current_source != "FAST_STATUS_MARK_TO_MARKET_HYPERLIQUID":
            return False
        try:
            previous_open = int(previous.get("open_positions") or 0)
        except (TypeError, ValueError):
            previous_open = 0
        try:
            current_open = int(current.get("open_positions") or 0)
        except (TypeError, ValueError):
            current_open = 0
        return max(previous_open, current_open) > 0

    def ledger_event_can_move_pnl(event: dict[str, Any]) -> bool:
        """Only PnL-affecting paper events may explain graph jumps."""

        replay_action = str(event.get("bot_replay_action") or "").upper()
        paper_action = str(event.get("paper_action_type") or "").upper()
        status = str(event.get("status") or "").upper()
        reason = str(event.get("reason") or "").upper()
        refusal_tokens = ("NO_TRADE", "REJECT", "REFUSED", "IGNORED", "SKIP")
        if any(token in replay_action for token in refusal_tokens):
            return False
        if any(token in paper_action for token in refusal_tokens):
            return False
        if any(token in status for token in refusal_tokens):
            return False
        if reason and any(token in reason for token in refusal_tokens):
            return False
        for numeric_key in ("paper_cash_delta_usdc", "estimated_net_pnl_usdc", "fee_cost_usdc", "funding_cost_usdc"):
            value = safe_float(event.get(numeric_key), 0.0)
            if abs(value) > 0.0:
                return True
        pnl_actions = (
            "OPEN",
            "ENTRY",
            "ADD",
            "INCREASE",
            "REDUCE",
            "CLOSE",
            "EXIT",
            "PARTIAL",
            "FEE",
            "FUNDING",
            "MARK",
            "PAPER",
        )
        combined = f"{paper_action} {replay_action}"
        return any(token in combined for token in pnl_actions)

    def build_decision_log_pnl_summary() -> dict[str, Any]:
        log_dir = Path(settings.logs_dir) / LOGS_TO_SEND_DIRNAME
        cache_path = log_dir / SUMMARY_CACHE_FILE
        if cache_path.exists():
            try:
                payload = json.loads(cache_path.read_text(encoding="utf-8-sig"))
                top_reasons = payload.get("top_refusal_reasons") or []
                return {
                    "source_dir": str(log_dir),
                    "events": int(payload.get("event_count") or 0),
                    "accepted": int(payload.get("accepted_count") or 0),
                    "refused": int(payload.get("refused_count") or 0),
                    "positive_events": int(payload.get("positive_count") or 0),
                    "negative_events": int(payload.get("negative_count") or 0),
                    "closed_log_event_pnl_usdc": safe_float(payload.get("total_estimated_pnl_usdc"), 0.0),
                    "fees_usdc": safe_float(payload.get("total_fees_usdc"), 0.0),
                    "top_refusal_reasons": [
                        {"reason": str(item[0]), "count": int(item[1])}
                        for item in top_reasons[:8]
                        if isinstance(item, list | tuple) and len(item) >= 2
                    ],
                    "scope": "complete local decision log cache, separate from fresh launcher session balance",
                    "summary_cache_used": True,
                    "summary_cache_path": str(cache_path),
                    "summary_cache_updated_at": int(cache_path.stat().st_mtime),
                    "read_only": True,
                    "execution": "forbidden",
                }
            except (OSError, json.JSONDecodeError, TypeError, ValueError, IndexError):
                _noter_echec("hl_observer/ui/routes.py:3097")
        analysis = analyze_decision_logs_summary(log_dir)
        return {
            "source_dir": str(log_dir),
            "events": analysis.event_count,
            "accepted": analysis.accepted_count,
            "refused": analysis.refused_count,
            "positive_events": analysis.positive_count,
            "negative_events": analysis.negative_count,
            "closed_log_event_pnl_usdc": analysis.total_estimated_pnl_usdc,
            "fees_usdc": analysis.total_fees_usdc,
            "top_refusal_reasons": [
                {"reason": reason, "count": count}
                for reason, count in analysis.top_refusal_reasons[:8]
            ],
            "scope": "complete local decision log, separate from fresh launcher session balance",
            "summary_cache_used": False,
            "read_only": True,
            "execution": "forbidden",
        }

    def build_loss_diagnostics(
        events: list[dict[str, Any]],
        *,
        equity: dict[str, Any],
        reasons: Counter[str],
    ) -> dict[str, Any]:
        loss_by_coin: dict[str, float] = defaultdict(float)
        loss_by_coin_side: dict[tuple[str, str], float] = defaultdict(float)
        gain_by_coin: dict[str, float] = defaultdict(float)
        gain_by_coin_side: dict[tuple[str, str], float] = defaultdict(float)
        loss_by_wallet: dict[str, float] = defaultdict(float)
        reason_counts: Counter[str] = Counter()
        stale_events = 0
        priced_events = 0
        negative_events = 0
        positive_events = 0
        total_event_pnl = 0.0
        for row in events:
            reason_text = str(row.get("reason") or "")
            if reason_text:
                for reason in reason_text.split("|"):
                    if reason:
                        reason_counts[reason] += 1
                        if reason == "STALE_SIGNAL":
                            stale_events += 1
            signal_age = row.get("signal_age_ms")
            if signal_age is not None:
                priced_events += 1
            if row.get("status") != "LOCAL_REPLAY" or pnl_row_is_non_strict(row):
                continue
            pnl_value = paper_cash_delta_usdc(row)
            if pnl_value is None:
                continue
            total_event_pnl += pnl_value
            coin = str(row.get("coin") or "UNKNOWN")
            side = str(row.get("leader_side") or row.get("side") or "UNKNOWN")
            wallet = str(row.get("wallet_address") or "UNKNOWN")
            if pnl_value < 0:
                negative_events += 1
                loss_by_coin[coin] += pnl_value
                loss_by_coin_side[(coin, side)] += pnl_value
                loss_by_wallet[wallet] += pnl_value
            elif pnl_value > 0:
                positive_events += 1
                gain_by_coin[coin] += pnl_value
                gain_by_coin_side[(coin, side)] += pnl_value
        stale_ratio = (stale_events / max(1, priced_events)) if priced_events else 0.0
        current_pnl = safe_float(equity.get("current_pnl_usdc"), 0.0)
        costs = safe_float(equity.get("bot_costs_paid_usdc"), 0.0)
        open_exposure = safe_float(equity.get("open_exposure_usdt"), 0.0)
        recommendations: list[str] = []
        if current_pnl < 0:
            recommendations.append(
                "Ne pas augmenter la taille: le PnL courant est negatif; priorite aux filtres fraicheur, consensus et couts."
            )
        if stale_ratio > 0.25 or reasons.get("STALE_SIGNAL"):
            recommendations.append(
                "Les entrees arrivent trop tard: consensus tres chaud vise 4 secondes, simulation autorisee seulement jusqu'a la fenetre fraiche configuree."
            )
        if costs > 0 and current_pnl < 0 and costs >= abs(current_pnl) * 0.35:
            recommendations.append("Les couts pèsent lourd: refuser les edges faibles et les coins avec spread/slippage defavorables.")
        if loss_by_coin:
            worst_coin = min(loss_by_coin.items(), key=lambda item: item[1])
            recommendations.append(f"Mettre {worst_coin[0]} en pause locale si la perte session continue ({worst_coin[1]:.4f} USDC).")
        if loss_by_coin_side:
            worst_coin_side = min(loss_by_coin_side.items(), key=lambda item: item[1])
            recommendations.append(
                f"Exiger un signal plus fort sur {worst_coin_side[0][0]} {worst_coin_side[0][1]} "
                f"apres perte session ({worst_coin_side[1]:.4f} USDC)."
            )
        if open_exposure > safe_float(equity.get("current_equity_usdt"), 100.0) * 0.5:
            recommendations.append("Exposition elevee: reduire le nombre de positions simultanees ou le notional par entree.")
        if not recommendations:
            recommendations.append("Aucune cause dominante: continuer a collecter des deltas frais et verifier le consensus multi-wallet.")
        try:
            from hl_observer.ui.v12_panels import build_no_trade_panel as _build_nt_panel
            _no_trade_explorer = _build_nt_panel(reasons)
        except Exception:
            _no_trade_explorer = None
        try:
            from hl_observer.sources.shared_recorder import get_shared_recorder as _gsr
            from hl_observer.ui.v12_panels import build_source_health_panel as _bshp
            _source_health = _bshp(_gsr())
        except Exception:
            _source_health = None
        try:
            from hl_observer.evidence.no_trade_evidence import no_trade_evidence_row as _ntev
            _no_trade_evidence = []
            for _code, _cnt in reasons.most_common(12):
                try:
                    _no_trade_evidence.append({**_ntev(_code), "count": _cnt})
                except Exception:
                    _noter_echec("hl_observer/ui/routes.py:3209")
        except Exception:
            _no_trade_evidence = None
        return {
            "current_session_pnl_usdc": round(current_pnl, 6),
            "total_event_pnl_usdc": round(total_event_pnl, 6),
            "negative_events": negative_events,
            "positive_events": positive_events,
            "stale_ratio": round(stale_ratio, 6),
            "costs_paid_usdc": round(costs, 6),
            "top_loss_reasons": [{"reason": key, "count": value} for key, value in reason_counts.most_common(12)],
            "top_no_trade_reasons": [{"reason": key, "count": value} for key, value in reasons.most_common(12)],
            "no_trade_explorer": _no_trade_explorer,
            "source_health": _source_health,
            "no_trade_evidence": _no_trade_evidence,
            "losing_coins": [
                {"coin": coin, "pnl_usdc": round(value, 6)}
                for coin, value in sorted(loss_by_coin.items(), key=lambda item: item[1])[:12]
            ],
            "losing_coin_sides": [
                {"coin": key[0], "side": key[1], "pnl_usdc": round(value, 6)}
                for key, value in sorted(loss_by_coin_side.items(), key=lambda item: item[1])[:12]
            ],
            "winning_coins": [
                {"coin": coin, "pnl_usdc": round(value, 6)}
                for coin, value in sorted(gain_by_coin.items(), key=lambda item: item[1], reverse=True)[:12]
            ],
            "winning_coin_sides": [
                {"coin": key[0], "side": key[1], "pnl_usdc": round(value, 6)}
                for key, value in sorted(gain_by_coin_side.items(), key=lambda item: item[1], reverse=True)[:12]
            ],
            "losing_wallets": [
                {"wallet_address": wallet, "pnl_usdc": round(value, 6)}
                for wallet, value in sorted(loss_by_wallet.items(), key=lambda item: item[1])[:12]
            ],
            "recommendations": recommendations,
            "research_only": True,
            "profit_guarantee": False,
            "execution": "forbidden",
        }

    @router.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse(template_path.read_text(encoding="utf-8"))

    @router.get("/api/status", response_model=UiStatus)
    async def status() -> UiStatus:
        audit = run_safety_audit(".")
        counts = {
            "wallets": safe_count(Wallet),
            "raw_events": safe_count(RawEvent),
            "signals": safe_count(Signal),
            "rejected_signals": safe_count(RejectedSignal),
            "paper_orders": safe_count(PaperOrderModel),
            "risk_events": safe_count(RiskEvent),
        }
        last_run: dict[str, Any] | None = None
        try:
            with session_factory() as session:
                run = session.scalar(select(CollectionRun).order_by(desc(CollectionRun.id)).limit(1))
                if run is not None:
                    last_run = {
                        "id": run.id,
                        "mode": run.mode,
                        "success": run.success,
                        "errors_count": run.errors_count,
                        "started_at_ms": run.started_at_ms,
                        "finished_at_ms": run.finished_at_ms,
                    }
        except SQLAlchemyError:
            last_run = None

        # 🔴 #292 / P6b -- ICI ETAIT LE MENSONGE (corrige le 2026-07-13) :
        #
        #     UiRiskGate(name="api stable", passed=True),      # <-- EN DUR. TOUJOURS VERT.
        #
        # Le panneau SECURITE annoncait « api stable ✓ » **que l'API soit stable ou non**. Ce
        # n'etait pas un controle : c'etait un voyant vert **soude en position verte**. Une donnee
        # FABRIQUEE presentee comme REELLE -- la seule chose que ce projet interdit absolument.
        #
        # 🚩 Et le module qui sait la verite existait depuis P12 (`realtime/source_health.py`,
        # « interdire le faux OK », marque completed) : **l'interface ne l'a jamais lu.**
        #
        # Desormais : un gate dont l'etat n'est pas MESURE est ROUGE, et il dit « NON_MESURE ».
        # Un « je ne sais pas » honnete fait chercher ; un « tout va bien » fabrique endort.
        from hl_observer.ui.safety_gates_truth import gates_de_securite as _gates_verite

        # La sante REELLE des sources -- le meme panneau que le dashboard calcule deja ailleurs.
        # Si on n'arrive pas a la lire : `None` -> le gate devient ROUGE « NON_MESURE ».
        # ⚠️ On ne « rattrape » PAS l'echec par un vert : c'est precisement le bug qu'on corrige.
        try:
            from hl_observer.sources.shared_recorder import get_shared_recorder as _gsr2
            from hl_observer.ui.v12_panels import build_source_health_panel as _bshp2
            _sante = _bshp2(_gsr2())
        except Exception:                                       # noqa: BLE001
            _sante = None

        _gates_vrais = _gates_verite(
            mainnet_execution_active=(
                settings.execution.enable_mainnet_execution
                or settings.environment == ExecutionEnvironment.MAINNET
            ),
            testnet_execution_active=settings.execution.enable_testnet_execution,
            est_en_mode_paper=settings.environment == ExecutionEnvironment.PAPER,
            kill_switch_actif=bool(state.kill_switch_active),
            base_lisible=(None if counts is None else True),
            sante_des_sources=_sante if isinstance(_sante, dict) else None,
        )
        gates = [
            UiRiskGate(name=g.name, passed=g.passed, detail=g.detail) for g in _gates_vrais
        ]
        safety_status = "STOPPED" if state.kill_switch_active else ("SAFE" if audit.ok else "WARNING")
        return UiStatus(
            app_name="Hyperliquid Smart-Wallet Observer",
            version=__version__,
            mode=settings.environment.value.upper(),
            db_path=settings.database_url,
            mainnet_enabled=settings.execution.enable_mainnet_execution,
            testnet_enabled=settings.execution.enable_testnet_execution,
            paper_enabled=settings.environment == ExecutionEnvironment.PAPER,
            safety_status=safety_status,
            last_collection_run=last_run,
            counts=counts,
            risk_gates=gates,
        )

    @router.get("/api/wallets", response_model=list[UiWalletRow])
    async def wallets() -> list[UiWalletRow]:
        rows: list[UiWalletRow] = []
        with session_factory() as session:
            known_wallets = session.scalars(select(Wallet).order_by(Wallet.created_at.desc()).limit(200)).all()
            for wallet in known_wallets:
                source = session.scalar(
                    select(WalletSource.source)
                    .where(WalletSource.wallet_address == wallet.address)
                    .order_by(WalletSource.created_at.desc())
                    .limit(1)
                )
                score = session.scalar(
                    select(WalletScoreModel.score)
                    .where(WalletScoreModel.wallet_address == wallet.address)
                    .order_by(WalletScoreModel.created_at.desc())
                    .limit(1)
                )
                rows.append(
                    UiWalletRow(
                        address=wallet.address,
                        label=wallet.label,
                        source=source,
                        score=score,
                        status=wallet.status,
                    )
                )
        return rows

    @router.get("/api/positions")
    async def positions(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(Position).order_by(Position.updated_at_ms.desc()).limit(limit)).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "side": row.side,
                "size": row.size,
                "entry_px_estimated": row.entry_px_estimated or row.entry_price,
                "last_px": row.last_px,
                "notional_usdc": row.notional_usdc,
                "source": row.source,
                "confidence_score": row.confidence_score,
                "status": row.status,
                "updated_at_ms": row.updated_at_ms,
            }
            for row in rows
        ]

    @router.get("/api/fills/recent")
    async def recent_fills(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(Fill).order_by(Fill.exchange_ts.desc()).limit(limit)).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "exchange_ts": row.exchange_ts,
                "side": row.side,
                "direction": row.direction,
                "price": row.price,
                "size": row.size,
                "closed_pnl": row.closed_pnl,
                "fee": row.fee,
            }
            for row in rows
        ]

    @router.get("/api/position-deltas/recent")
    async def recent_position_deltas(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(PositionDeltaModel).order_by(PositionDeltaModel.detected_at_ms.desc()).limit(limit)).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "action": row.action,
                "previous_side": row.previous_side,
                "new_side": row.new_side,
                "previous_size": row.previous_size,
                "new_size": row.new_size,
                "delta_size": row.delta_size,
                "delta_notional_usdc": row.delta_notional_usdc,
                "confidence_score": row.confidence_score,
                "detected_at_ms": row.detected_at_ms,
            }
            for row in rows
        ]

    @router.get("/api/open-orders")
    async def open_orders(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(OpenOrder).order_by(OpenOrder.created_at.desc()).limit(limit)).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "oid": row.oid,
                "cloid": row.cloid,
                "raw": row.raw_json,
            }
            for row in rows
        ]

    @router.get("/api/signals", response_model=list[UiSignalRow])
    async def signals() -> list[UiSignalRow]:
        rows: list[UiSignalRow] = []
        with session_factory() as session:
            signals_ = session.scalars(select(Signal).order_by(Signal.created_at.desc()).limit(100)).all()
            for signal in signals_:
                score = session.scalar(
                    select(SignalScoreModel.score)
                    .where(SignalScoreModel.signal_id == signal.id)
                    .order_by(SignalScoreModel.created_at.desc())
                    .limit(1)
                )
                edge = session.scalar(
                    select(EdgeMetric.edge_remaining_bps)
                    .where(EdgeMetric.signal_id == signal.id)
                    .order_by(EdgeMetric.created_at.desc())
                    .limit(1)
                )
                rejected = session.scalar(
                    select(RejectedSignal.reason)
                    .where(RejectedSignal.signal_id == signal.id)
                    .order_by(RejectedSignal.created_at.desc())
                    .limit(1)
                )
                rows.append(
                    UiSignalRow(
                        id=signal.id,
                        wallet=signal.source_wallet,
                        coin=signal.coin,
                        side=signal.side,
                        signal_type=signal.signal_type,
                        signal_score=score,
                        edge_remaining_bps=edge,
                        decision=signal.decision,
                        reject_reason=rejected,
                        created_at=str(signal.created_at),
                    )
                )
        return rows

    @router.get("/api/rejected-signals")
    async def rejected_signals() -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(RejectedSignal).order_by(RejectedSignal.created_at.desc()).limit(100)
            ).all()
            return [
                {
                    "signal_id": row.signal_id,
                    "reason": row.reason,
                    "avoided_loss_bps": None,
                    "missed_gain_bps": None,
                    "timestamp": str(row.created_at),
                }
                for row in rows
            ]

    @router.get("/api/paper")
    async def paper() -> dict[str, Any]:
        with session_factory() as session:
            orders = session.scalars(
                select(PaperOrderModel).order_by(PaperOrderModel.created_at.desc()).limit(100)
            ).all()
            fills = session.scalars(select(PaperFill).order_by(PaperFill.created_at.desc()).limit(100)).all()
        return {
            "paper_orders": [
                {
                    "id": order.id,
                    "signal_id": order.signal_id,
                    "coin": order.coin,
                    "side": order.side,
                    "notional_usdc": order.notional_usdc,
                    "requested_price": order.requested_price,
                    "simulated_fill_price": order.simulated_fill_price,
                    "decision": order.decision,
                }
                for order in orders
            ],
            "paper_fills": [
                {
                    "paper_order_id": fill.paper_order_id,
                    "fill_price": fill.fill_price,
                    "fill_size": fill.fill_size,
                    "fee_bps": fill.fee_bps,
                }
                for fill in fills
            ],
            "estimated_pnl": 0.0,
            "wins": 0,
            "losses": 0,
            "open_paper_positions": [],
        }

    @router.get("/api/copy/status")
    async def copy_status() -> dict[str, Any]:
        with session_factory() as session:
            leader_sample_limit = top_wallet_sample_limit()
            leader_rows = session.scalars(select(TopWallet).order_by(TopWallet.score.desc()).limit(leader_sample_limit)).all()
            decisions = session.scalars(select(FollowDecision).order_by(FollowDecision.computed_at_ms.desc()).limit(50)).all()
            paper_orders = session.scalars(
                select(PaperFollowOrder).order_by(PaperFollowOrder.created_at_ms.desc()).limit(50)
            ).all()
            deltas_count = int(session.scalar(select(func.count()).select_from(PositionDeltaModel)) or 0)
        leaders = unique_top_wallets(leader_rows, limit=settings.copy_trading.top_leaders)
        return {
            "mode": "PAPER_MOCK_USDC",
            "dry_run_only": True,
            "active_watch": True,
            "target_leaders": settings.copy_trading.top_leaders,
            "polling_interval_seconds": settings.copy_trading.default_interval_seconds,
            "leaders_followed": [
                {
                    "wallet_address": row.wallet_address,
                    "rank": row.rank,
                    "score": row.score,
                    "source": row.source,
                    "status": row.status,
                    "reason": row.notes,
                }
                for row in leaders
            ],
            "leaders_count": len(leaders),
            "leader_rows_sampled_before_dedupe": len(leader_rows),
            "leader_sample_limit": leader_sample_limit,
            "position_deltas_observed": deltas_count,
            "follow_decisions": len(decisions),
            "paper_follow_orders": len(paper_orders),
            "no_real_orders": True,
            "no_testnet_executor": True,
            "edge_remaining_bps_required": True,
            "message": "Observation/copy dry-run uniquement. Aucun ordre reel, aucun testnet executor, aucun mainnet.",
        }

    @router.get("/api/copy/leader-activity")
    async def copy_leader_activity(limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with session_factory() as session:
            leader_sample_limit = top_wallet_sample_limit()
            leader_rows = session.scalars(
                select(TopWallet)
                .where(or_(TopWallet.status.is_(None), TopWallet.status != "rejected"))
                .order_by(TopWallet.score.desc(), TopWallet.selected_at_ms.desc())
                .limit(leader_sample_limit)
            ).all()
            leaders = [row.wallet_address for row in unique_top_wallets(leader_rows, limit=settings.copy_trading.top_leaders)]
            query = select(PositionDeltaModel).order_by(PositionDeltaModel.detected_at_ms.desc()).limit(limit)
            if leaders:
                query = (
                    select(PositionDeltaModel)
                    .where(PositionDeltaModel.wallet_address.in_(leaders))
                    .order_by(PositionDeltaModel.detected_at_ms.desc())
                    .limit(limit)
                )
            rows = session.scalars(query).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "action": copy_delta_action(row),
                "raw_action": row.action,
                "delta_type": row.delta_type,
                "previous_size": row.previous_size,
                "new_size": row.new_size,
                "delta_size": row.delta_size,
                "price": row.price,
                "notional_usdc": row.delta_notional_usdc,
                "confidence_score": row.confidence_score,
                "detected_at_ms": row.detected_at_ms,
                "copyable": copy_delta_action(row) in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"},
            }
            for row in rows
        ]

    @router.get("/api/copy/no-trade-report")
    async def copy_no_trade_report(limit: int = 100) -> dict[str, Any]:
        limit = max(1, min(limit, 250))
        reasons: Counter[str] = Counter()
        samples: list[dict[str, Any]] = []
        with session_factory() as session:
            rejected = session.scalars(select(RejectedSignal).order_by(RejectedSignal.created_at.desc()).limit(limit)).all()
            decisions = session.scalars(select(FollowDecision).order_by(FollowDecision.computed_at_ms.desc()).limit(limit)).all()
            deltas = session.scalars(select(PositionDeltaModel).order_by(PositionDeltaModel.detected_at_ms.desc()).limit(limit)).all()

        for row in rejected:
            reason = row.reason or row.decision or "rejected_signal"
            reasons[reason] += 1
            samples.append({"source": "rejected_signal", "reason": reason, "signal_id": row.signal_id})
        for row in decisions:
            if row.allowed:
                continue
            row_reasons = row.reasons_json or [row.decision or "follow_decision_rejected"]
            for reason in row_reasons:
                reasons[str(reason)] += 1
                samples.append({"source": "follow_decision", "reason": str(reason), "signal_id": row.signal_id})
        for row in deltas:
            action = copy_delta_action(row)
            if action in {"REDUCE", "CLOSE_LONG", "CLOSE_SHORT", "UNKNOWN"}:
                reason = "leader_reduce_close_not_entry" if action != "UNKNOWN" else "delta_unknown_or_ambiguous"
                reasons[reason] += 1
                samples.append(
                    {
                        "source": "leader_delta",
                        "reason": reason,
                        "wallet_address": row.wallet_address,
                        "coin": row.coin,
                        "action": action,
                    }
                )
        return {
            "mode": "PAPER_MOCK_USDC",
            "dry_run_only": True,
            "edge_remaining_bps_required": True,
            "reasons": [{"reason": reason, "count": count} for reason, count in reasons.most_common()],
            "samples": samples[:limit],
            "message": "Chaque refus est conserve comme information de recherche. Aucun refus ne devient un ordre.",
        }

    @router.get("/api/v12/panels")
    async def v12_panels(limit: int = 200) -> dict[str, Any]:
        """Read-only V12 panels: Source Health + NO_TRADE Explorer + Decision Funnel.

        Aggregates ONLY real recorded values (recorder health, rejected/follow decisions).
        Pure read-only: never an order, never fabricates, honest empty state.
        """
        from collections import namedtuple

        limit = max(1, min(limit, 500))
        reasons: Counter[str] = Counter()
        _Dec = namedtuple("_Dec", ["accepted", "reason_code"])
        decisions: list[Any] = []
        try:
            with session_factory() as session:
                rejected = session.scalars(
                    select(RejectedSignal).order_by(RejectedSignal.created_at.desc()).limit(limit)
                ).all()
                follow = session.scalars(
                    select(FollowDecision).order_by(FollowDecision.computed_at_ms.desc()).limit(limit)
                ).all()
            for row in rejected:
                reasons[str(row.reason or row.decision or "rejected_signal")] += 1
            for row in follow:
                allowed = bool(getattr(row, "allowed", False))
                row_reasons = list(row.reasons_json or []) if not allowed else []
                code = (
                    str(row_reasons[0]) if row_reasons
                    else (None if allowed else str(row.decision or "follow_decision_rejected"))
                )
                decisions.append(_Dec(accepted=allowed, reason_code=code))
                for reason in row_reasons:
                    reasons[str(reason)] += 1
        except Exception:
            _noter_echec("hl_observer/ui/routes.py:3691")
        recorder = None
        try:
            from hl_observer.sources.shared_recorder import get_shared_recorder
            recorder = get_shared_recorder()
        except Exception:
            recorder = None
        now_ms = int(__import__("time").time() * 1000)
        try:
            from hl_observer.ui.v12_panels import build_v12_panels
            panels = build_v12_panels(
                recorder=recorder, reason_counts=reasons, decisions=decisions, now_ms=now_ms
            )
        except Exception as exc:  # pragma: no cover - defensive
            panels = {
                "error": str(exc),
                "source_health": None,
                "no_trade_explorer": None,
                "decision_funnel": None,
                "generated_at_ms": now_ms,
            }
        try:
            from hl_observer.ui.v12_extended_panels import build_extended_panels
            panels["extended"] = build_extended_panels()  # honest empty until live feeds attach
        except Exception:
            panels["extended"] = None
        try:
            import os as _os

            from hl_observer.ml.inference import get_model
            from hl_observer.ml.model_panel import build_model_panel
            _model_path = _os.environ.get("HYPERSMART_V13_MODEL_PATH") or "runtime/models/trade_model_v13.json"
            _report_path = _os.environ.get("HYPERSMART_V13_MODEL_REPORT") or (_model_path + ".report.json")
            panels["model"] = build_model_panel(
                get_model(),
                report_path=_report_path,
            )   # #149 read-only AI model status
        except Exception:
            panels["model"] = None
        try:
            from hl_observer.calibration.ledger_calibration_report import build_ledger_calibration_report
            _preds = []
            try:
                import os as _os

                from hl_observer.ml.inference import get_model as _gm
                from hl_observer.ml.ledger_extract import rows_outcomes_from_samples as _ros
                _m = _gm()
                if _m is not None:
                    _rows, _outs = _ros(_os.environ.get("HYPERSMART_V13_SAMPLES_PATH")
                                        or "runtime/ml/training_samples.jsonl")
                    _by = {o.decision_id: o for o in _outs}
                    for _r in _rows:
                        _o = _by.get(_r.decision_id)
                        if _o is not None:
                            _preds.append((_m.predict_proba_one(_r.features),
                                           1 if float(_o.realized_net_pnl_usdc) > 0 else 0))
            except Exception:
                _preds = []
            panels["calibration"] = build_ledger_calibration_report(predictions=_preds, block_reasons=reasons)  # #157
        except Exception:
            panels["calibration"] = None
        # #156 explanations: read the cache written by the background explain loop (Ollama when
        # enabled), instant. Fallback: rule-based per NO_TRADE reason. NEVER calls Ollama here
        # (no UI blocking).
        try:
            import json as _json
            import os as _os
            _cache = _os.environ.get("HYPERSMART_V13_EXPL_PATH") or "runtime/ml/explanations_latest.json"
            if _os.path.exists(_cache):
                with open(_cache, encoding="utf-8") as _explanations_file:
                    panels["explanations"] = _json.load(_explanations_file)
            else:
                from hl_observer.research.local_llm_explainer import explain as _ex
                _nt = panels.get("no_trade_explorer") or {}
                _items = [{"coin": "", "side": "", "reason": _c.get("reason_code"),
                           "text": _ex({"reason": _c.get("reason_code")}, use_llm=False)["text"],
                           "source": "regles"}
                          for _c in (_nt.get("by_code") or [])[:6]]
                panels["explanations"] = {"items": _items, "ollama_narrative": None, "ollama_enabled": False}
        except Exception:
            panels["explanations"] = None
        # #158 risk panel: real recent trade PnLs (training_samples) + open positions/equity
        # (live snapshot). Read-only, guarded, instant.
        try:
            import glob as _glob
            import json as _rj
            import os as _ro

            from hl_observer.risk.risk_panel import build_risk_panel, risk_context_from_snapshot
            _pnls = []
            _sp = _ro.environ.get("HYPERSMART_V13_SAMPLES_PATH") or "runtime/ml/training_samples.jsonl"
            if _ro.path.exists(_sp):
                with open(_sp, encoding="utf-8") as _samples_file:
                    for _ln in _samples_file:
                        _ln = _ln.strip()
                        if _ln:
                            try:
                                _sample = _rj.loads(_ln)
                                _raw_pnl = _sample.get("net_pnl_usdc") if isinstance(_sample, dict) else None
                                if isinstance(_raw_pnl, bool) or _raw_pnl is None:
                                    continue
                                _pnl = float(_raw_pnl)
                                if math.isfinite(_pnl):
                                    _pnls.append(_pnl)
                            except Exception:
                                _noter_echec("hl_observer/ui/routes.py:3786")
            _risk_context = {"available": False, "positions": None, "equity": None}
            _snaps = _glob.glob("logs/**/simulation_snapshot_latest.json", recursive=True)
            if _snaps:
                try:
                    _snapshot_path = max(_snaps, key=_ro.path.getmtime)
                    with open(_snapshot_path, encoding="utf-8") as _snapshot_file:
                        _snap = _rj.load(_snapshot_file)
                    _snapshot_age_ms = int(__import__("time").time() * 1000) - int(
                        _ro.path.getmtime(_snapshot_path) * 1000
                    )
                    _risk_context = risk_context_from_snapshot(
                        _snap,
                        snapshot_age_ms=_snapshot_age_ms,
                        max_mark_age_ms=LIVE_MARKS_MAX_STALE_MS,
                    )
                except Exception:
                    _noter_echec("hl_observer/ui/routes.py:3798")
            panels["risk"] = build_risk_panel(
                recent_trade_pnls=_pnls[-200:],
                open_positions=_risk_context.get("positions"),
                equity=_risk_context.get("equity"),
                positions_available=bool(_risk_context.get("available")),
                equity_available=bool(_risk_context.get("available")),
                valuation_unavailable_reason=(
                    None
                    if _risk_context.get("available")
                    else _risk_context.get("reason", "NO_FRESH_COMPLETE_SNAPSHOT")
                ),
            )
        except Exception:
            panels["risk"] = None
        # #166 freshness panel: per-stage latency + age histogram from the local decision logs.
        try:
            from hl_observer.realtime.freshness_audit import build_freshness_audit_from_logs
            from hl_observer.runtime.session_logs import default_logs_to_send_dir as _ld
            _fa = build_freshness_audit_from_logs(_ld(), stale_threshold_ms=15_000)
            panels["freshness"] = {
                "status": _fa.status,
                "samples": _fa.samples,
                "fresh_ratio": _fa.histogram.fresh_ratio,
                "stale_ratio": _fa.histogram.stale_ratio,
                "histogram": [{"label": b.label, "count": b.count} for b in _fa.histogram.buckets],
                "stages": [
                    {"name": s.name, "samples": s.samples, "p50_ms": s.p50_ms, "p95_ms": s.p95_ms, "max_ms": s.max_ms}
                    for s in _fa.stages
                ],
            }
        except Exception:
            panels["freshness"] = None
        panels["research_only"] = True
        panels["execution"] = "forbidden"
        return panels

    @router.get("/api/loop/dashboard")
    def loop_dashboard() -> dict[str, Any]:
        """Read-only loop-engineering status for dashboard/agent consumption."""
        return build_loop_dashboard_payload()

    @router.get("/metrics")
    def observability_metrics() -> Any:
        """#208 — read-only observability (Prometheus text): open positions + lag/throughput.
        No action, no order; counters default to 0 until wired to the live loop."""
        import glob as _g
        import json as _j
        import os as _o

        from fastapi.responses import PlainTextResponse

        from hl_observer.realtime.metrics_endpoint import build_metrics, format_metrics_prometheus
        _pos = 0
        try:
            _snaps = _g.glob("logs/**/simulation_snapshot_latest.json", recursive=True)
            if _snaps:
                _snapshot_path = max(_snaps, key=_o.path.getmtime)
                with open(_snapshot_path, encoding="utf-8") as _snapshot_file:
                    _snap = _j.load(_snapshot_file)
                _bs = _snap.get("bot_simulation") or {}
                _pos = len(_bs.get("open_positions") or [])
        except Exception:
            _pos = 0
        m = build_metrics(open_positions=_pos)
        return PlainTextResponse(format_metrics_prometheus(m))

    @router.get("/api/simulation/overview")
    def simulation_overview(limit: int = 500) -> dict[str, Any]:
        limit = max(1, min(limit, 2_000))
        current_time_ms = now_ms()
        fast_db_threshold_mb = calibrated_float_env("HYPERSMART_OVERVIEW_FAST_DB_THRESHOLD_MB", 1024.0)
        db_size = database_size_bytes()
        if (
            calibrated_bool_env("HYPERSMART_OVERVIEW_FAST_SNAPSHOT", True)
            and db_size >= int(max(1.0, fast_db_threshold_mb) * 1024 * 1024)
        ):
            fast_payload = latest_snapshot_overview_payload(
                limit=limit,
                current_time_ms=current_time_ms,
                reason=f"runtime_db_size_bytes={db_size}",
            )
            if fast_payload is not None:
                simulation_overview_cache["payload"] = fast_payload
                simulation_overview_cache["computed_at_ms"] = current_time_ms
                simulation_overview_cache["limit"] = limit
                return fast_payload
            fast_payload = current_state_fast_overview_payload(
                limit=limit,
                current_time_ms=current_time_ms,
                reason=f"runtime_db_size_bytes={db_size};snapshot_missing_or_stale",
            )
            simulation_overview_cache["payload"] = fast_payload
            simulation_overview_cache["computed_at_ms"] = current_time_ms
            simulation_overview_cache["limit"] = limit
            return fast_payload
        # Keep display bounded by `limit`, but always analyze a much wider
        # fresh slice. In live runs the latest rows can be reduce/close noise,
        # while the exploitable same-coin/same-side entry cluster sits a few
        # hundred or thousand rows back. Tying analysis depth to UI display
        # made the dashboard miss opportunities that the CLI scanner found.
        analysis_delta_limit = max(5_000, min(20_000, limit * 25))
        simulation_started_at_ms = state.simulation_started_at_ms
        cached_payload = simulation_overview_cache.get("payload")
        cached_at_ms = int(simulation_overview_cache.get("computed_at_ms") or 0)
        cached_limit = simulation_overview_cache.get("limit")
        if (
            limit >= 50
            and cached_limit == limit
            and isinstance(cached_payload, dict)
            and current_time_ms - cached_at_ms < 3_000
        ):
            payload_copy = dict(cached_payload)
            payload_copy["overview_cache_hit"] = True
            payload_copy["overview_cache_age_ms"] = current_time_ms - cached_at_ms
            payload_copy["current_time_ms"] = current_time_ms
            return payload_copy
        with session_factory() as session:
            leader_sample_limit = top_wallet_sample_limit()
            leader_rows = session.scalars(select(TopWallet).order_by(TopWallet.score.desc()).limit(leader_sample_limit)).all()
            leaderboard_candidate_rows = latest_leaderboard_candidate_rows(session, limit=500)
            max_signal_age_ms = simulation_max_signal_age_ms()
            entry_analysis_cutoff_ms = max(simulation_started_at_ms, current_time_ms - max_signal_age_ms)
            exit_analysis_cutoff_ms = max(simulation_started_at_ms, current_time_ms - max_signal_age_ms * 10)
            recent_delta_condition = or_(
                PositionDeltaModel.exchange_ts >= exit_analysis_cutoff_ms,
                PositionDeltaModel.detected_at_ms >= exit_analysis_cutoff_ms,
            )
            fresh_entry_condition = or_(
                PositionDeltaModel.exchange_ts >= entry_analysis_cutoff_ms,
                PositionDeltaModel.detected_at_ms >= entry_analysis_cutoff_ms,
            )
            fresh_delta_query = (
                select(PositionDeltaModel)
                .where(recent_delta_condition)
                .order_by(PositionDeltaModel.detected_at_ms.desc())
                .limit(analysis_delta_limit)
            )
            latest_deltas = session.scalars(fresh_delta_query).all()
            fresh_entry_query = (
                select(PositionDeltaModel)
                .where(
                    fresh_entry_condition,
                    PositionDeltaModel.delta_type.in_(("open_long", "open_short", "add_long", "add_short", "increase_long", "increase_short")),
                )
                .order_by(PositionDeltaModel.detected_at_ms.desc())
                .limit(analysis_delta_limit)
            )
            fresh_entry_deltas = session.scalars(fresh_entry_query).all()
            delta_by_key: dict[str, PositionDeltaModel] = {}
            for row in [*latest_deltas, *fresh_entry_deltas]:
                key = row.delta_hash or f"id:{row.id}" or f"{row.wallet_address}:{row.coin}:{row.detected_at_ms}:{row.delta_type}"
                delta_by_key[str(key)] = row
            deltas = sorted(
                delta_by_key.values(),
                key=lambda row: int(row.detected_at_ms or row.exchange_ts or 0),
                reverse=True,
            )[: max(analysis_delta_limit * 2, limit)]
            decisions = session.scalars(select(FollowDecision).order_by(FollowDecision.computed_at_ms.desc()).limit(limit)).all()
            paper_orders = session.scalars(select(PaperFollowOrder).order_by(PaperFollowOrder.created_at_ms.desc()).limit(limit)).all()
            pnl_fills = session.scalars(select(Fill).where(Fill.closed_pnl.is_not(None)).order_by(Fill.exchange_ts.asc()).limit(500)).all()
            latest_market_snapshots = session.scalars(
                select(MarketSnapshot).order_by(desc(MarketSnapshot.id)).limit(50)
            ).all()
            latest_orderbook_snapshots = session.scalars(
                select(OrderbookSnapshot).order_by(desc(OrderbookSnapshot.id)).limit(250)
            ).all()
            latest_public_trade_event = session.scalars(
                select(RawEvent)
                .where(RawEvent.source == "hyperliquid_ws_public_trades")
                .order_by(RawEvent.fetched_at_ms.desc())
                .limit(1)
            ).first()
            public_trade_wallets_seen = int(
                session.scalar(
                    select(func.count(func.distinct(WalletCandidateModel.address))).where(
                        WalletCandidateModel.source_name == "public_trades_ws"
                    )
                )
                or 0
            )
            public_trade_promoted = int(
                session.scalar(
                    select(func.count(func.distinct(TopWallet.wallet_address))).where(TopWallet.source == "public_trades_ws")
                )
                or 0
            )
            # Health coverage is not the same as the copy-entry freshness gate.
            # A full scan cycle can take longer than the 4s entry window, so a
            # 20s health window made the UI report "no fresh market prices"
            # immediately after a valid read-only scan. Entry scoring below
            # still uses the strict signal-age gate.
            fresh_coverage_window_ms = max(90_000, simulation_max_signal_age_ms())
            warehouse_report = build_warehouse_coverage_report(
                session,
                now_ms=current_time_ms,
                fresh_window_ms=fresh_coverage_window_ms,
            )
            fills_count = fast_table_count(session, Fill)
            positions_count = fast_table_count(session, Position)
            open_orders_count = fast_table_count(session, OpenOrder)
        leaders = unique_top_wallets(leader_rows, limit=settings.copy_trading.top_leaders)
        leaderboard_candidates = sorted(
            (candidate_from_persisted_row(row) for row in leaderboard_candidate_rows),
            key=lambda candidate: candidate.leaderboard_score,
            reverse=True,
        )
        leader_cards = [
            {
                "wallet_address": row.wallet_address,
                "rank": row.rank,
                "score": row.score,
                "source": row.source,
                "status": row.status,
                "notes": row.notes,
            }
            for row in leaders
        ]
        seen_leader_addresses = {row["wallet_address"].lower() for row in leader_cards}
        for candidate in leaderboard_candidates:
            if len(leader_cards) >= settings.copy_trading.top_leaders:
                break
            wallet_address = candidate.wallet_address.lower()
            if wallet_address in seen_leader_addresses:
                continue
            leader_cards.append(
                {
                    "wallet_address": candidate.wallet_address,
                    "rank": candidate.rank,
                    "score": candidate.leaderboard_score,
                    "source": "leaderboard_candidate",
                    "status": "selected_for_simulation_watch",
                    "notes": "complete_address_candidate;not_yet_promoted_to_top_wallet",
                }
            )
            seen_leader_addresses.add(wallet_address)
            if len(leader_cards) >= settings.copy_trading.top_leaders:
                break
        mid_prices, mid_price_sources, mid_price_timestamps_ms = latest_mark_prices_from_snapshots(
            list(latest_market_snapshots),
            now_ms=current_time_ms,
            max_age_ms=max_signal_age_ms,
        )
        latest_orderbooks_by_coin = latest_orderbook_levels_from_snapshots(list(latest_orderbook_snapshots))
        public_trade_activity: list[dict[str, Any]] = []
        if latest_public_trade_event is not None:
            raw_public_payload = latest_public_trade_event.response_payload_json
            if not isinstance(raw_public_payload, list):
                payload_json = latest_public_trade_event.payload_json
                if isinstance(payload_json, dict) and isinstance(payload_json.get("trades"), list):
                    raw_public_payload = payload_json.get("trades")
            if isinstance(raw_public_payload, list):
                for trade in raw_public_payload[-20:]:
                    if not isinstance(trade, dict):
                        continue
                    coin = str(trade.get("coin") or "").upper()
                    price = safe_float(trade.get("px"))
                    size = safe_float(trade.get("sz"))
                    users = trade.get("users")
                    public_trade_activity.append(
                        {
                            "coin": coin,
                            "price": price,
                            "size": size,
                            "notional_usdc": round(abs(price * size), 6),
                            "trade_time_ms": trade.get("time"),
                            "users_count": len(users) if isinstance(users, list) else 0,
                            "source": "hyperliquid_ws_public_trades",
                            "read_only": True,
                        }
                    )
                public_trade_activity.reverse()

        def row_copy_signal_time_ms(row: PositionDeltaModel) -> int:
            return copy_candidate_signal_time_ms(row)

        live_simulation_deltas = [
            row
            for row in deltas
            if delta_event_time_ms(row) >= exit_analysis_cutoff_ms
        ]
        old_deltas_ignored = max(0, len(deltas) - len(live_simulation_deltas))
        last_live_event_ms = max((delta_event_time_ms(row) for row in live_simulation_deltas), default=None)
        seconds_since_last_live_event = (
            max(0, int((current_time_ms - last_live_event_ms) / 1000))
            if last_live_event_ms is not None
            else None
        )
        max_live_signal_age_seconds = max(1, int(simulation_max_signal_age_ms() / 1000))
        live_data_stale = (
            seconds_since_last_live_event is not None
            and seconds_since_last_live_event > max_live_signal_age_seconds
        )

        entry_deltas = []
        ignored_deltas = 0
        stale_entry_deltas_count = 0

        for row in live_simulation_deltas:
            action = copy_delta_action(row)
            direction = copy_delta_direction(row, action)
            if action in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"} and direction is not None:
                leader_event_at = row_copy_signal_time_ms(row)
                if leader_event_at and current_time_ms - leader_event_at > max_live_signal_age_seconds * 1000:
                    stale_entry_deltas_count += 1
                entry_deltas.append(
                    {
                        "wallet_address": row.wallet_address,
                        "coin": row.coin,
                        "action": action,
                        "direction": direction,
                        "previous_size": row.previous_size,
                        "new_size": row.new_size,
                        "delta_size": row.delta_size,
                        "price": row.price,
                        "notional_usdc": row.delta_notional_usdc,
                        "confidence_score": row.confidence_score,
                        "detected_at_ms": row.detected_at_ms,
                        "research_only": True,
                    }
                )
            else:
                ignored_deltas += 1

        reasons: Counter[str] = Counter()
        for decision in decisions:
            if decision.allowed:
                continue
            for reason in decision.reasons_json or [decision.decision or "follow_decision_rejected"]:
                reasons[str(reason)] += 1
        if not leader_cards:
            reasons["NO_LEADER_WALLET_IMPORTED"] += 1
        if not deltas:
            reasons["NO_POSITION_DELTA_ANALYZED"] += 1
        if old_deltas_ignored:
            reasons["OLD_DELTA_IGNORED_FRESH_ONLY"] += old_deltas_ignored
        if not live_simulation_deltas and deltas:
            reasons["WAITING_FOR_FRESH_LEADER_EVENT"] += 1
        elif not entry_deltas and deltas:
            reasons["NO_ENTRY_DELTA_SIMULABLE"] += 1
        if live_data_stale:
            reasons["LIVE_DATA_STALE_WAITING_FOR_NEW_EVENTS"] += 1

        consensus_window_ms = 4_000
        consensus = build_position_consensus(live_simulation_deltas, window_ms=consensus_window_ms, min_wallets=2)
        existing_virtual_positions = state.simulation_virtual_positions or {}
        existing_open_exposure_usdt = 0.0
        for raw_position in existing_virtual_positions.values():
            if not isinstance(raw_position, dict):
                continue
            existing_open_exposure_usdt += abs(
                safe_float(raw_position.get("size"), 0.0)
                * safe_float(raw_position.get("avg_price"), 0.0)
            )
        paper_starting_equity = safe_float(state.simulation_starting_equity_usdt, 0.0)
        paper_available_equity = 0.0
        if abs(paper_starting_equity - PAPER_EQUITY_USD) <= 1e-9:
            paper_available_equity = paper_starting_equity + safe_float(
                state.simulation_realized_pnl_usdc,
                0.0,
            )
            history = state.simulation_equity_history or []
            if history and isinstance(history[-1], dict):
                paper_available_equity = min(
                    paper_available_equity,
                    safe_float(history[-1].get("current_equity_usdt"), paper_available_equity),
                )
            paper_available_equity = min(
                PAPER_EQUITY_USD,
                max(0.0, paper_available_equity),
            )
        fresh_opportunity_risk_config = RealtimeCopyRiskConfig(
            min_edge_required_bps=max(
                1.0,
                calibrated_float_env("HYPERSMART_SIMULATION_MIN_EDGE_BPS", DEFAULT_SIMULATION_MIN_EDGE_BPS),
            ),
            fee_bps=4.0,
            spread_bps=3.0,
            slippage_bps=5.0,
            max_signal_age_ms=simulation_max_signal_age_ms(),
            min_liquidity_score=calibrated_float_env(
                "HYPERSMART_SIMULATION_MIN_LIQUIDITY_SCORE",
                DEFAULT_SIMULATION_MIN_LIQUIDITY_SCORE,
            ),
            max_copy_degradation_bps=safe_float(
                os.environ.get("HYPERSMART_SIMULATION_MAX_COPY_DEGRADATION_BPS"),
                DEFAULT_SIMULATION_MAX_COPY_DEGRADATION_BPS,
            ),
            max_price_deviation_bps=safe_float(
                os.environ.get("HYPERSMART_SIMULATION_MAX_PRICE_DEVIATION_BPS"),
                8.0,
            ),
            starting_equity_usdt=min(PAPER_EQUITY_USD, max(0.0, paper_starting_equity)),
            max_position_notional_usdt=safe_float(
                os.environ.get("HYPERSMART_MAX_POSITION_USDT"),
                min(50.0, paper_available_equity),
            ),
            max_total_exposure_usdt=safe_float(
                os.environ.get("HYPERSMART_MAX_TOTAL_EXPOSURE_USDT"),
                min(MAX_GROSS_EXPOSURE_USD, paper_available_equity),
            ),
            single_wallet_min_edge_required_bps=safe_float(
                os.environ.get("HYPERSMART_SINGLE_WALLET_MIN_EDGE_BPS"),
                DEFAULT_SIMULATION_SINGLE_WALLET_MIN_EDGE_BPS,
            ),
        )
        fresh_opportunity_report = find_fresh_opportunities(
            live_simulation_deltas,
            leaders,
            now_timestamp_ms=current_time_ms,
            current_mids=mid_prices,
            active_window_ms=simulation_max_signal_age_ms(),
            consensus_window_ms=consensus_window_ms,
            min_wallets=max(2, int(safe_float(os.environ.get("HYPERSMART_FRESH_OPPORTUNITY_MIN_WALLETS"), 3))),
            max_opportunities=25,
            max_per_coin=max(1, int(safe_float(os.environ.get("HYPERSMART_FRESH_OPPORTUNITY_MAX_PER_COIN"), 3))),
            current_open_exposure_usdt=existing_open_exposure_usdt,
            current_open_positions=len(existing_virtual_positions),
            max_open_positions=int(safe_float(os.environ.get("HYPERSMART_MAX_OPEN_POSITIONS"), 6)),
            available_equity_usdt=paper_available_equity,
            risk_config=fresh_opportunity_risk_config,
        )
        accepted_opportunity_deltas = build_consensus_replay_deltas(
            list(fresh_opportunity_report.opportunities),
            live_simulation_deltas,
            allow_add_as_entry=calibrated_bool_env(
                "HYPERSMART_SIMULATION_ALLOW_ADD_AS_ENTRY",
                DEFAULT_SIMULATION_ALLOW_ADD_AS_ENTRY,
            ),
            processed_delta_keys=state.simulation_processed_delta_keys,
        )
        simulation_replay_deltas = [*accepted_opportunity_deltas, *live_simulation_deltas]
        # Rebuild cash equity from all local replay rows. A cash movement that
        # cannot be reconstructed makes the valuation unavailable after restart.
        existing_local_replay_rows = [
            item
            for item in state.simulation_ledger_events
            if isinstance(item, dict)
            and item.get("status") == "LOCAL_REPLAY"
        ]
        existing_ledger_realized_pnl_usdc, existing_cash_accounting_complete = sum_local_paper_cash_deltas(
            existing_local_replay_rows
        )
        if not existing_local_replay_rows:
            # Le ledger ci-dessus est aussi le ledger d'AFFICHAGE : il est purge (limite d'affichage,
            # fenetre de rafraichissement, flot d'evenements refuses). Quand il ne contient plus
            # aucune ligne locale, la reconstruction vaut 0 et EFFACERAIT une
            # comptabilite bien reelle. Une limite d'AFFICHAGE ne doit jamais changer la COMPTABILITE :
            # on retombe donc sur le scalaire persiste. La protection voulue ci-dessus reste entiere
            # des qu'une seule ligne stricte subsiste (c'est alors elle qui fait foi).
            existing_ledger_realized_pnl_usdc = safe_float(
                getattr(state, "simulation_realized_pnl_usdc", 0.0), 0.0
            )
            existing_cash_accounting_complete = True
        bot_simulation = build_bot_simulation(
            simulation_replay_deltas,
            mid_prices=mid_prices,
            mid_price_sources=mid_price_sources,
            mid_price_timestamps_ms=mid_price_timestamps_ms,
            orderbooks_by_coin=latest_orderbooks_by_coin,
            max_events=limit,
            now_timestamp_ms=current_time_ms,
            starting_equity_usdt=state.simulation_starting_equity_usdt,
            max_position_notional_usdt=safe_float(
                os.environ.get("HYPERSMART_MAX_POSITION_USDT"),
                max(25.0, state.simulation_starting_equity_usdt * 0.025),
            ),
            max_open_positions=int(safe_float(os.environ.get("HYPERSMART_MAX_OPEN_POSITIONS"), 6)),
            existing_positions=state.simulation_virtual_positions,
            existing_events=state.simulation_ledger_events,
            processed_delta_keys=state.simulation_processed_delta_keys,
            existing_realized_pnl_usdc=existing_ledger_realized_pnl_usdc,
            existing_cash_accounting_complete=existing_cash_accounting_complete,
            existing_entry_costs_paid_usdc=state.simulation_entry_costs_paid_usdc,
            existing_exit_costs_paid_usdc=state.simulation_exit_costs_paid_usdc,
            existing_reproduced_entries_total=state.simulation_reproduced_entries_total,
            existing_reproduced_exits_total=state.simulation_reproduced_exits_total,
        )
        state.simulation_virtual_positions = bot_simulation["virtual_positions_state"]
        state.simulation_ledger_events = bot_simulation["ledger_events"]
        state.simulation_processed_delta_keys = set(bot_simulation["processed_delta_keys"])
        if bot_simulation.get("paper_cash_accounting_complete") is True:
            state.simulation_realized_pnl_usdc = float(bot_simulation["realized_net_pnl_usdc"])
        state.simulation_entry_costs_paid_usdc = float(bot_simulation["entry_costs_paid_usdc"])
        state.simulation_exit_costs_paid_usdc = float(bot_simulation["exit_costs_paid_usdc"])
        state.simulation_reproduced_entries_total = int(bot_simulation["reproduced_entries"])
        state.simulation_reproduced_exits_total = int(bot_simulation["reproduced_exits"])
        append_simulation_equity_history(bot_simulation, current_time_ms)
        persist_simulation_state_safe("simulation_overview_refresh")
        for event in bot_simulation["events"]:
            if event.get("status") == "REFUSED" and event.get("reason"):
                for reason in str(event["reason"]).split("|"):
                    if reason:
                        reasons[reason] += 1
        for reason, count in fresh_opportunity_report.rejection_reasons:
            reasons[f"OPPORTUNITY_{reason}"] += count
        stale_signal_refusals = sum(
            1
            for event in bot_simulation["events"]
            if event.get("status") == "REFUSED" and "STALE_SIGNAL" in str(event.get("reason") or "")
        )
        stale_entry_signals_only = bool(
            entry_deltas
            and stale_signal_refusals >= len(entry_deltas)
            and bot_simulation["reproduced_entries"] == 0
        )
        live_data_stale = live_data_stale or stale_entry_signals_only
        if entry_deltas and stale_entry_deltas_count >= len(entry_deltas) and bot_simulation["reproduced_entries"] == 0:
            live_data_stale = True
        if stale_entry_signals_only:
            reasons["ALL_ENTRY_SIGNALS_TOO_OLD_FOR_COPY"] += 1
        if live_data_stale and stale_entry_deltas_count:
            reasons["ENTRY_DELTAS_TOO_OLD_FOR_COPY"] += stale_entry_deltas_count
        for bottleneck in warehouse_report.bottlenecks:
            reasons[f"FRESH_DATA_{bottleneck}"] += 1
        equity_candles = build_session_equity_candles(state.simulation_equity_history)
        bot_candles = equity_candles
        equity_close = equity_candles[-1]["equity_close"] if equity_candles else 0.0
        equity_high = max((row["ha_high"] for row in equity_candles), default=0.0)
        equity_low = min((row["ha_low"] for row in equity_candles), default=0.0)
        simulation_poll_interval_seconds = safe_int_env("HYPERSMART_SIMULATION_INTERVAL_SECONDS") or min(
            settings.copy_trading.default_interval_seconds,
            60,
        )
        if not leader_cards:
            readiness = "IMPORT_OR_DISCOVERY_REQUIRED"
            next_step = "Importer jusqu'a 50 wallets complets ou laisser la discovery read-only remplir la shortlist; le logiciel ne cree pas de faux wallets."
        elif not deltas:
            readiness = "BACKFILL_OR_COPY_LOOP_REQUIRED"
            next_step = "Collecter positions/fills read-only pour ces wallets, puis reconstruire les deltas."
        elif not live_simulation_deltas:
            readiness = "WAITING_FOR_FRESH_EVENTS"
            next_step = (
                "Simulation armee: les anciennes ouvertures sont ignorees. "
                "Le P&L part de 0 et bougera seulement quand un leader ouvre, augmente, reduit ou ferme apres ce lancement."
            )
        elif live_data_stale:
            readiness = "LIVE_DATA_STALE_WAITING_FOR_NEW_EVENTS"
            next_step = (
                "Le scanner n'a pas produit de delta leader exploitable depuis plus d'une minute. "
                "Le bot ne doit pas ouvrir de nouvelle position sur ces donnees perimees; relancer le lanceur/poller read-only si besoin."
            )
        elif not entry_deltas:
            readiness = "OBSERVATION_ONLY_NO_FRESH_ENTRY"
            next_step = (
                "Des evenements frais existent, mais aucun OPEN/ADD exploitable n'a passe les conditions. "
                "Les reductions/fermetures seules restent refusees sans position virtuelle locale."
            )
        else:
            readiness = "RESEARCH_SIMULATION_READY"
            next_step = "Comparer edge_remaining_bps, couts, delai et consensus avant toute simulation locale."

        fresh_diag = bot_simulation.get("fresh_entry_diagnostics") or {}
        filter_diag = bot_simulation.get("filter_diagnostics") or {}
        admission_candidates = int(fresh_diag.get("admission_candidates_seen") or 0)
        fresh_entries_seen = int(fresh_diag.get("admission_fresh_entries_seen") or 0)
        accepted_entries_this_cycle = int(bot_simulation.get("new_reproduced_entries") or 0)
        refused_entries_this_cycle = sum(
            1
            for row in bot_simulation.get("new_ledger_events") or []
            if row.get("status") == "REFUSED"
            and str(row.get("leader_action") or "").upper() in {"OPEN_LONG", "OPEN_SHORT", "ADD", "INCREASE"}
        )
        if admission_candidates <= 0:
            entry_supply_bottleneck = "NO_DATA"
            entry_supply_summary = "Aucun candidat frais dans ce cycle: collecte/WS/shortlist a verifier."
        elif accepted_entries_this_cycle > 0:
            entry_supply_bottleneck = "OK"
            entry_supply_summary = "Au moins une entree paper locale a ete acceptee sur donnees fraiches."
        elif fresh_entries_seen <= 0:
            entry_supply_bottleneck = "SUPPLY"
            entry_supply_summary = "Offre insuffisante: les deltas vus sont anciens, orphelins ou non simulables."
        else:
            entry_supply_bottleneck = "GATES"
            entry_supply_summary = "Des entrees fraiches existent, mais edge/liquidite/couts/risque les refusent."
        entry_supply_payload = {
            "bottleneck": entry_supply_bottleneck,
            "summary": entry_supply_summary,
            "candidates": admission_candidates,
            "fresh_entries": fresh_entries_seen,
            "accepted_entries": accepted_entries_this_cycle,
            "refused_entries": refused_entries_this_cycle,
            "prefilter_skips": int(bot_simulation.get("prefilter_skip_count") or 0),
            "skip_reasons": dict(sorted(filter_diag.items(), key=lambda item: int(item[1]), reverse=True)[:12]),
            "next_action": (
                "Augmenter la collecte read-only de donnees fraiches et verifier les timestamps."
                if entry_supply_bottleneck in {"NO_DATA", "SUPPLY"}
                else "Analyser edge_remaining_bps, spread, slippage, liquidite et consensus avant de modifier les seuils."
                if entry_supply_bottleneck == "GATES"
                else "Continuer a mesurer PnL/equity/drawdown en paper local."
            ),
            "read_only": True,
            "execution": "forbidden",
        }

        equity_payload = {
            "current_pnl_usdc": (
                None
                if bot_simulation.get("paper_cash_accounting_complete") is False
                else bot_simulation["estimated_net_pnl_usdc"]
                if bot_candles
                else round(float(equity_close), 6)
            ),
            "starting_equity_usdt": state.simulation_starting_equity_usdt,
            "current_equity_usdt": bot_simulation["current_equity_usdt"],
            "free_equity_usdt": bot_simulation["free_equity_usdt"],
            "open_exposure_usdt": bot_simulation["open_exposure_usdt"],
            "open_exposure_pct": bot_simulation["open_exposure_pct"],
            "realized_pnl_usdc": bot_simulation["realized_net_pnl_usdc"],
            "unrealized_pnl_usdc": bot_simulation["unrealized_pnl_usdc"],
            "high_pnl_usdc": round(float(equity_high), 6),
            "low_pnl_usdc": round(float(equity_low), 6),
            "candles_count": len(equity_candles),
            "source": "fresh bot virtual portfolio simulation from deltas detected after simulation start",
            "bot_net_pnl_usdc": bot_simulation["estimated_net_pnl_usdc"],
            "bot_cost_model_bps": bot_simulation["cost_model_bps"],
            "bot_costs_paid_usdc": bot_simulation["total_costs_paid_usdc"],
            "market_marks_available": len(mid_prices),
            "market_mark_sources": sorted(set(mid_price_sources.values())),
            "paper_cash_accounting_complete": bot_simulation.get("paper_cash_accounting_complete", True),
            "paper_cash_accounting_status": bot_simulation.get("paper_cash_accounting_status", "COMPLETE"),
        }
        decision_log_pnl = build_decision_log_pnl_summary()
        equity_payload["decision_log_total_pnl_usdc"] = decision_log_pnl["closed_log_event_pnl_usdc"]
        equity_payload["decision_log_events"] = decision_log_pnl["events"]
        pnl_consistency = build_pnl_consistency(equity_payload)
        pnl_consistency["scope_note"] = (
            "Gain/perte session = simulation fraiche depuis le lanceur. "
            "Journal decisions = tous les evenements locaux historiques; les deux scopes ne doivent pas etre additionnes."
        )
        pnl_consistency["decision_log_total_pnl_usdc"] = decision_log_pnl["closed_log_event_pnl_usdc"]
        loss_diagnostics = build_loss_diagnostics(
            bot_simulation["ledger_events"],
            equity=equity_payload,
            reasons=reasons,
        )
        runtime_diagnostics = build_runtime_diagnostics_payload()
        graph_diagnostics = {
            "authoritative_source": runtime_diagnostics["graph_authoritative_source"],
            "single_writer_ok": runtime_diagnostics["graph_single_writer_ok"],
            "equity_history_sources": runtime_diagnostics["equity_history_sources"],
            "legacy_mark_to_market_points": runtime_diagnostics["legacy_mark_to_market_points"],
            "fast_status_points": runtime_diagnostics["fast_status_points"],
        }
        paper_ledger = _paper_ledger_projection_from_status_state(
            state=state,
            starting_equity_usdt=state.simulation_starting_equity_usdt,
            marked={
                "positions": bot_simulation.get("open_positions") or [],
                "realized_pnl_usdc": bot_simulation["realized_net_pnl_usdc"],
                "unrealized_pnl_usdc": bot_simulation["unrealized_pnl_usdc"],
                "current_equity_usdt": bot_simulation["current_equity_usdt"],
            },
            current_ms=current_time_ms,
        )
        spike_links = build_ledger_spike_links(
            state.simulation_equity_history,
            bot_simulation["ledger_events"],
        )
        paper_ledger["overview_scope"] = "api_simulation_overview"
        paper_ledger["spike_links"] = spike_links
        graph_diagnostics["ledger_spike_links"] = spike_links
        graph_diagnostics["unexplained_spike_count"] = spike_links["unexplained_spike_count"]
        graph_diagnostics["paper_ledger_reconciliation_ok"] = bool((paper_ledger.get("reconciliation") or {}).get("ok"))
        bot_simulation["paper_ledger"] = paper_ledger
        fresh_data_coverage = {
            "readiness": warehouse_report.readiness,
            "fresh_window_seconds": int(warehouse_report.fresh_window_ms / 1000),
            "wallet_candidates_total": warehouse_report.wallet_candidates_total,
            "public_trade_candidates": warehouse_report.public_trade_candidates,
            "selected_top_wallets": warehouse_report.selected_top_wallets,
            "fresh_top_wallets": warehouse_report.fresh_top_wallets,
            "stale_top_wallets": warehouse_report.stale_top_wallets,
            "wallet_snapshots_total": warehouse_report.wallet_snapshots_total,
            "fresh_wallet_snapshots": warehouse_report.fresh_wallet_snapshots,
            "public_trade_events": warehouse_report.public_trade_events,
            "fresh_public_trade_events": warehouse_report.fresh_public_trade_events,
            "market_snapshots_total": warehouse_report.market_snapshots_total,
            "fresh_market_snapshots": warehouse_report.fresh_market_snapshots,
            "position_deltas_total": warehouse_report.position_deltas_total,
            "fresh_position_deltas": warehouse_report.fresh_position_deltas,
            "fresh_entry_deltas": warehouse_report.fresh_entry_deltas,
            "follow_signals_total": warehouse_report.follow_signals_total,
            "fresh_follow_signals": warehouse_report.fresh_follow_signals,
            "accepted_follow_decisions": warehouse_report.accepted_follow_decisions,
            "rejected_follow_decisions": warehouse_report.rejected_follow_decisions,
            "paper_follow_orders_total": warehouse_report.paper_follow_orders_total,
            "risk_events_total": warehouse_report.risk_events_total,
            "sources_total": warehouse_report.sources_total,
            "unhealthy_sources": warehouse_report.unhealthy_sources,
            "bottlenecks": list(warehouse_report.bottlenecks),
            "next_actions": list(warehouse_report.next_actions),
            "read_only": True,
            "execution": "forbidden",
            "real_orders_created": 0,
            "profit_guarantee": False,
        }

        payload = {
            "mode": "LOCAL_RESEARCH_SIMULATION_ONLY",
            "paper_mock_usdc_only": True,
            "virtual_quote_asset": "USDT",
            "simulation_started_at_ms": simulation_started_at_ms,
            "simulation_started_iso_hint": "fresh_only_from_current_ui_process_start",
            "starting_equity_usdt": state.simulation_starting_equity_usdt,
            "no_real_orders": True,
            "no_testnet_executor": True,
            "no_profit_guarantee": True,
            "fresh_only": True,
            "fresh_cutoff_ms": simulation_started_at_ms,
            "entry_analysis_cutoff_ms": entry_analysis_cutoff_ms,
            "exit_analysis_cutoff_ms": exit_analysis_cutoff_ms,
            "simulation_state_persistent": True,
            "simulation_state_path": str(simulation_state_path(settings)),
            "simulation_ledger_events_count": len(state.simulation_ledger_events),
            "simulation_processed_deltas_count": len(state.simulation_processed_delta_keys),
            "simulation_equity_history_count": len(state.simulation_equity_history),
            "current_time_ms": current_time_ms,
            "last_live_event_ms": last_live_event_ms,
            "seconds_since_last_live_event": seconds_since_last_live_event,
            "live_data_stale": live_data_stale,
            "max_live_signal_age_seconds": max_live_signal_age_seconds,
            "stale_entry_deltas_count": stale_entry_deltas_count,
            "beginner_status": {
                "simple_state": (
                    "Flux live perime: le bot attend une nouvelle ouverture fraiche."
                    if live_data_stale
                    else "Flux live pret: le bot peut analyser les nouveaux deltas."
                ),
                "pnl_explanation": (
                    "Le solde ne doit bouger que sur une entree/sortie virtuelle acceptee ou sur la mise a jour du prix d'une position ouverte."
                ),
                "decision_policy": (
                    "Le bot refuse les donnees anciennes, les ADD sans ouverture originale, les signaux sans edge restant et les positions sans consensus suffisant."
                ),
            },
            "scanner": {
                "active": True,
                "target_wallets": settings.copy_trading.top_leaders,
                "candidate_pool_target": settings.wallet_bootstrap.target_wallets,
                "candidate_pool_max": settings.wallet_bootstrap.max_candidates_total,
                "active_leader_limit_reason": "bounded_read_only_api_limits",
                "polling_interval_seconds": simulation_poll_interval_seconds,
                "ui_refresh_seconds": 1,
                "mode": "read_only_polling_or_shortlist_ws",
                "public_trades_ws_enabled": True,
                "public_trade_coins": ["BTC", "ETH", "SOL", "HYPE", "DOGE", "XRP", "BNB", "ENA", "AVAX", "LINK"],
                "public_trade_wallets_seen": public_trade_wallets_seen,
                "public_trade_promoted_wallets": public_trade_promoted,
                "latest_public_trade_scan_ms": latest_public_trade_event.fetched_at_ms if latest_public_trade_event else None,
                "market_marks_available": len(mid_prices),
                "market_mark_sources": sorted(set(mid_price_sources.values())),
                "network_read_required_for_live_updates": True,
                "fresh_only": True,
                "old_history_ignored_for_pnl": True,
                "fresh_consensus_window_seconds": int(consensus_window_ms / 1000),
                "entry_supply": entry_supply_payload,
                "entry_supply_summary": entry_supply_summary,
            },
            "autopilot": {
                "job_a": "leaderboard_discovery_shortlist",
                "job_b": "copy_loop_dry_run_observation",
                "job_c": "reports_dashboard_no_trade",
                "active_while_command_center_runs": True,
                "position_reproduction": "local_paper_research_only_after_edge_and_risk_gates",
                "execution": "forbidden",
            },
            "readiness": readiness,
            "next_step": next_step,
            "counts": {
                "leaders": len(leader_cards),
                "target_leaders": settings.copy_trading.top_leaders,
                "leader_rows_sampled_before_dedupe": len(leader_rows),
                "leader_sample_limit": leader_sample_limit,
                "public_trade_wallets_seen": public_trade_wallets_seen,
                "public_trade_promoted_wallets": public_trade_promoted,
                "positions": positions_count,
                "fills": fills_count,
                "closed_pnl_points": len(pnl_fills),
                "open_orders_context": open_orders_count,
                "deltas": len(deltas),
                "live_simulation_deltas": len(live_simulation_deltas),
                "old_deltas_ignored_fresh_only": old_deltas_ignored,
                "entry_deltas": len(entry_deltas),
                "ignored_deltas": ignored_deltas,
                "consensus_positions": len(consensus),
                "fresh_opportunity_groups": fresh_opportunity_report.groups_seen,
                "fresh_opportunities_accepted": fresh_opportunity_report.accepted_for_simulation,
                "fresh_opportunity_replay_deltas": len(accepted_opportunity_deltas),
                "bot_decision_events": len(bot_simulation["events"]),
                "reproduced_entries": bot_simulation["reproduced_entries"],
                "reproduced_exits": bot_simulation["reproduced_exits"],
                "bot_refused": bot_simulation["refused"],
                "open_virtual_positions": bot_simulation["open_local_positions"],
                "follow_decisions": len(decisions),
                "paper_simulations": len(paper_orders),
                "magic_entries": bot_simulation["reproduced_entries"],
                "magic_exits": bot_simulation["reproduced_exits"],
                "magic_refusals": bot_simulation["refused"],
            },
            "signal_pipeline": {
                "wallets_seen_from_public_ws": public_trade_wallets_seen,
                "wallets_promoted_for_info_followup": public_trade_promoted,
                "leaders_loaded_unique": len(leader_cards),
                "leader_rows_sampled_before_dedupe": len(leader_rows),
                "leader_sample_limit": leader_sample_limit,
                "leader_deltas_analyzed": len(live_simulation_deltas),
                "entry_deltas_analyzed": len(entry_deltas),
                "fresh_consensus_groups_4s": len(consensus),
                "fresh_opportunity_groups": fresh_opportunity_report.groups_seen,
                "fresh_opportunities_accepted": fresh_opportunity_report.accepted_for_simulation,
                "cluster_opportunities_replayed_locally": len(accepted_opportunity_deltas),
                "local_entries_accepted": bot_simulation["reproduced_entries"],
                "local_exits_replayed": bot_simulation["reproduced_exits"],
                "local_refusals": bot_simulation["refused"],
                "zero_accepted_means": (
                    "Aucun OPEN/ADD frais n'a passe edge_remaining_bps, couts, delai, prix et garde-fous. "
                    "Ce n'est pas zero wallet scanne."
                ),
                "read_only": True,
                "paper_local_only": True,
            },
            "equity": equity_payload,
            "decision_log_pnl": decision_log_pnl,
            "pnl_consistency": pnl_consistency,
            "paper_ledger": paper_ledger,
            "runtime_diagnostics": runtime_diagnostics,
            "graph_diagnostics": graph_diagnostics,
            "loss_diagnostics": loss_diagnostics,
            "fresh_data_coverage": fresh_data_coverage,
            "warehouse_coverage": fresh_data_coverage,
            "equity_candles": equity_candles,
            "session_equity_history": state.simulation_equity_history[-240:],
            "bot_simulation": bot_simulation,
            "magic_profile": bot_simulation["magic_profile"],
            "reproduction": bot_simulation,
            "leaders": leader_cards,
            "entry_deltas": entry_deltas[:25],
            "consensus": consensus[:10],
            "fresh_opportunities": [
                {
                    "coin": row.coin,
                    "direction": row.direction,
                    "decision": row.decision,
                    "wallet_count": row.wallet_count,
                    "wallets": list(row.wallets)[:10],
                    "age_ms": row.age_ms,
                    "first_seen_ms": row.first_seen_ms,
                    "last_seen_ms": row.last_seen_ms,
                    "total_notional_usdc": row.total_notional_usdc,
                    "leader_reference_price": row.leader_reference_price,
                    "current_mid": row.current_mid,
                    "edge_remaining_bps": row.edge_remaining_bps,
                    "copy_degradation_bps": row.copy_degradation_bps,
                    "opportunity_score": row.opportunity_score,
                    "risk_score": row.risk_score,
                    "simulated_notional_usdt": row.simulated_notional_usdt,
                    "refusal_reasons": list(row.refusal_reasons),
                    "warnings": list(row.warnings),
                    "research_only": True,
                    "real_order_created": False,
                }
                for row in fresh_opportunity_report.opportunities[:25]
            ],
            "public_trade_activity": public_trade_activity[:12],
            "no_trade_reasons": [{"reason": reason, "count": count} for reason, count in reasons.most_common()],
            "paper_simulations": [
                {
                    "id": row.id,
                    "signal_id": row.signal_id,
                    "wallet_address": row.wallet_address,
                    "coin": row.coin,
                    "side": row.side,
                    "notional_usdc": row.notional_usdc,
                    "status": row.status,
                    "created_at_ms": row.created_at_ms,
                }
                for row in paper_orders[:25]
            ],
            "message": "Simulation locale seulement. Le graphe ignore l'ancien historique; il bouge uniquement sur evenements frais. Aucun profit futur n'est garanti.",
        }
        diagnostic_logs = export_simulation_diagnostics(settings, payload)
        api_bot_simulation = compact_bot_simulation_for_api(bot_simulation)
        payload["bot_simulation"] = api_bot_simulation
        payload["reproduction"] = {
            "same_as": "bot_simulation",
            "api_payload_compacted": True,
            "full_details_location": "logs/logs a envoyer",
        }
        payload["diagnostic_logs"] = diagnostic_logs
        simulation_overview_cache["payload"] = payload
        simulation_overview_cache["computed_at_ms"] = current_time_ms
        simulation_overview_cache["limit"] = limit
        return payload

    @router.get("/api/logs", response_model=list[UiLogLine])
    async def logs() -> list[UiLogLine]:
        return state.logs[-200:]

    @router.get("/api/events/recent")
    async def events_recent() -> list[dict[str, Any]]:
        events = state.events[-100:]
        raw_events: list[dict[str, Any]] = [event.model_dump() for event in events]
        try:
            with session_factory() as session:
                db_events = session.scalars(select(RawEvent).order_by(RawEvent.id.desc()).limit(20)).all()
                raw_events.extend(
                    {
                        "event_type": "raw_event_stored",
                        "message": f"{event.request_type} stored",
                        "level": "INFO",
                        "timestamp_ms": event.fetched_at_ms,
                        "payload": {
                            "request_type": event.request_type,
                            "coin": event.coin,
                            "wallet_address": event.wallet_address,
                            "success": event.success,
                        },
                    }
                    for event in db_events
                )
        except SQLAlchemyError:
            _noter_echec("hl_observer/ui/routes.py:4644")
        return raw_events

    @router.get("/api/simple-home")
    async def simple_home() -> dict[str, Any]:
        discovery = _discovery_summary()
        market = _market_summary()
        leaderboard = _leaderboard_summary()
        explorer = _explorer_summary()
        return {
            "title": "dYdX v4 Smart-Wallet Observer",
            "subtitle": (
                "Le logiciel analyse les wallets dYdX v4 via Cosmos LCD + Indexer (REST/WS), "
                "detecte les clusters de wallets vers la meme direction, et genere des signaux paper (0 ordre reel)."
            ),
            "mode": settings.environment.value.upper(),
            "autoscan": _autoscan_summary(),
            "market_universe_summary": market,
            "coins_discovered": market["coins_discovered"],
            "coins_scanned": market["coins_scanned"],
            "altcoins_enabled": market["altcoins_enabled"],
            "top_coins": market["top_coins"],
            "coin_opportunities": market["coin_opportunities"],
            "wallets_positive_pnl_by_coin": market["wallets_positive_pnl_by_coin"],
            "selected_wallets_by_coin": discovery["selected_wallets_by_coin"],
            "simple_cards": {
                "sources": {
                    "leaderboard_status": leaderboard["status"],
                    "explorer_status": explorer["status"],
                    "imports_available": True,
                    "local_db_available": True,
                    "sources_attempted": discovery["sources_attempted"],
                    "source_errors": discovery["errors_count"] + (1 if explorer["status"] in {"NETWORK_FAILED", "SOURCE_UNAVAILABLE", "IMPORT_REQUIRED"} else 0),
                    "next_action": explorer["next_action"] if explorer["candidates_created"] == 0 and discovery["candidates_found"] == 0 else "scan_wallet_queue",
                },
                "market": market,
                "leaderboard": leaderboard,
                "explorer": explorer,
                "discovery": discovery,
                "intelligence": _intelligence_summary(),
                "best_wallets": {
                    "positive_pnl": discovery["candidates_positive_pnl"],
                    "positive_roi": discovery["candidates_positive_roi"],
                    "backfilled": _count_backfilled_selected(),
                    "positive_altcoin_wallets": market["wallets_positive_pnl_altcoins"],
                    "best_coin": market["best_coin"],
                    "top_wallet": market["top_wallet"],
                },
                "security": {
                    "read_only": True,
                    "mainnet_forbidden": not settings.execution.enable_mainnet_execution,
                    "testnet_locked": not settings.execution.enable_testnet_execution,
                    "kill_switch": state.kill_switch_active,
                },
            },
            "manual_wallet_secondary": True,
            "truncated_addresses_message": (
                "Certaines adresses du leaderboard sont tronquees. Elles sont ignorees tant que le logiciel ne recupere pas l'adresse complete. Aucun wallet n'est invente."
            ),
            "discovery_empty_state": _discovery_empty_state(discovery),
        }

    @router.get("/api/markets/universe")
    async def markets_universe(limit: int = 200) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(MarketUniverseModel).order_by(MarketUniverseModel.coin.asc()).limit(limit)
            ).all()
        return [
            {
                "coin": row.coin,
                "source": row.source,
                "is_active": row.is_active,
                "is_spot": row.is_spot,
                "first_seen_ms": row.first_seen_ms,
                "last_seen_ms": row.last_seen_ms,
                "mid_price": row.mid_price,
                "notes": row.notes,
            }
            for row in rows
        ]

    @router.get("/api/markets/metrics")
    async def markets_metrics(limit: int = 200) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(MarketMetric).order_by(MarketMetric.id.desc()).limit(limit)).all()
        return [
            {
                "coin": row.coin,
                "computed_at_ms": row.computed_at_ms,
                "mid_price": row.mid_price,
                "spread_bps": row.spread_bps,
                "depth_usdc": row.depth_usdc,
                "liquidity_score": row.liquidity_score,
                "is_scannable": row.is_scannable,
                "rejection_reason": row.rejection_reason,
            }
            for row in rows
        ]

    @router.get("/api/markets/opportunities")
    async def market_opportunities(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(CoinOpportunity).order_by(CoinOpportunity.opportunity_score.desc()).limit(limit)).all()
        return [
            {
                "coin": row.coin,
                "wallets_active": row.wallets_active,
                "wallets_positive_pnl": row.wallets_positive_pnl,
                "wallets_positive_roi": row.wallets_positive_roi,
                "best_wallet_address": row.best_wallet_address,
                "best_wallet_score": row.best_wallet_score,
                "liquidity_score": row.liquidity_score,
                "spread_bps": row.spread_bps,
                "opportunity_score": row.opportunity_score,
                "status": row.status,
                "notes": row.notes,
            }
            for row in rows
        ]

    @router.get("/api/discovery/status")
    async def discovery_status() -> dict[str, Any]:
        return _discovery_summary()

    @router.post("/api/discovery/start")
    async def discovery_start() -> dict[str, Any]:
        result = await run_safe_action("discover_wallets", settings, state)
        await bus.broadcast(
            state.add_event(
                "wallet_discovery_completed",
                result.message,
                level=result.level,
                payload=result.details,
            )
        )
        return result.model_dump()

    @router.get("/api/discovery/candidates")
    async def discovery_candidates(limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(WalletCandidateModel).order_by(WalletCandidateModel.id.desc()).offset(offset).limit(limit)
            ).all()
            score_by_wallet = {
                score.wallet_address: score
                for score in session.scalars(
                    select(WalletCandidateScoreModel)
                    .order_by(WalletCandidateScoreModel.id.desc())
                    .limit(max(limit * 2, 100))
                ).all()
            }
        return [
            {
                "address": row.address,
                "coin": row.coin,
                "source": row.source_name,
                "external_pnl_usdc": row.external_pnl_usdc,
                "external_roi_pct": row.external_roi_pct,
                "discovery_score": (
                    score_by_wallet[row.address].final_discovery_score
                    if row.address in score_by_wallet
                    else row.confidence_score * 100
                ),
                "decision": (
                    score_by_wallet[row.address].decision if row.address in score_by_wallet else "DISCOVERED"
                ),
                "reasons": (
                    score_by_wallet[row.address].reasons_json if row.address in score_by_wallet else []
                ),
                "selected_for_backfill": row.selected_for_backfill,
                "rejection_reason": row.rejection_reason,
            }
            for row in rows
        ]

    @router.get("/api/discovery/selected")
    async def discovery_selected() -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(AutoWatchlist).order_by(AutoWatchlist.discovery_score.desc()).limit(100)).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "label": row.label,
                "source": row.source,
                "discovery_score": row.discovery_score,
                "status": row.status,
                "last_backfill_ms": row.last_backfill_ms,
                "notes": row.notes,
            }
            for row in rows
        ]

    @router.get("/api/wallets/top-by-coin")
    async def wallets_top_by_coin(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(WalletCoinScoreModel).order_by(WalletCoinScoreModel.final_score.desc()).limit(limit)
            ).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "final_score": row.final_score,
                "decision": row.decision,
                "reasons": row.reasons_json,
            }
            for row in rows
        ]

    @router.get("/api/wallets/{wallet_address}/coins")
    async def wallet_coins(wallet_address: str) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(WalletCoinProfileModel)
                .where(WalletCoinProfileModel.wallet_address == wallet_address)
                .order_by(WalletCoinProfileModel.final_coin_score.desc())
                .limit(100)
            ).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "fills_count": row.fills_count,
                "deltas_count": row.deltas_count,
                "estimated_pnl_usdc": row.estimated_pnl_usdc,
                "estimated_roi_pct": row.estimated_roi_pct,
                "copyability_score": row.copyability_score,
                "liquidity_score": row.liquidity_score,
                "final_coin_score": row.final_coin_score,
                "status": row.status,
            }
            for row in rows
        ]

    @router.post("/api/discovery/backfill-selected")
    async def discovery_backfill_selected() -> dict[str, Any]:
        result = await run_safe_action("backfill_selected_wallets", settings, state)
        await bus.broadcast(
            state.add_event(
                "selected_wallet_backfill_started",
                result.message,
                level=result.level,
                payload=result.details,
            )
        )
        return result.model_dump()

    @router.get("/api/autoscan/status")
    async def autoscan_status() -> dict[str, Any]:
        resolved_state = _resolved_autoscan_state()
        return {
            "running": state.discovery_running or state.autoscan_running,
            "started": state.autoscan_started,
            "state": resolved_state,
            "current_step": state.autoscan_current_step,
            "progress_percent": state.autoscan_progress_percent,
            "summary": state.last_autoscan_summary,
            "kill_switch": state.kill_switch_active,
        }

    @router.get("/api/autoscan/progress")
    async def autoscan_progress() -> dict[str, Any]:
        discovery = _discovery_summary()
        market = _market_summary()
        return {
            "steps": [
                "Demarrage",
                "Securite",
                "Decouverte marches",
                "Prix tous coins",
                "Coins liquides",
                "Lecture leaderboard",
                "Validation adresses",
                "Recherche wallets",
                "Filtre PnL/ROI",
                "Top 500",
                "File de scan wallets",
                "Backfill multi-coins",
                "Deltas par coin",
                "Ouvertures detectees",
                "Fermetures detectees",
                "Profits analyses",
                "Methodologies classees",
                "Signaux de suivi",
                "Filtre de risque",
                "Resume",
            ],
            "state": _resolved_autoscan_state(),
            "market": market,
            "discovery": discovery,
        }

    @router.post("/api/autoscan/stop")
    async def autoscan_stop() -> dict[str, Any]:
        result = await run_safe_action("autoscan_stop", settings, state)
        return result.model_dump()

    @router.post("/api/autoscan/start")
    async def autoscan_start() -> dict[str, Any]:
        if state.discovery_running:
            return {"running": True, "message": "Recherche automatique deja en cours."}
        state.discovery_running = True
        state.autoscan_started = True
        try:
            result = await run_safe_action("autoscan_with_discovery", settings, state)
            await bus.broadcast(
                state.add_event(
                    "wallet_discovery_completed",
                    result.message,
                    level=result.level,
                    payload=result.details,
                )
            )
            return result.model_dump()
        finally:
            state.discovery_running = False

    @router.get("/api/leaderboard/status")
    async def leaderboard_status() -> dict[str, Any]:
        with session_factory() as session:
            run = session.scalar(select(LeaderboardRun).order_by(desc(LeaderboardRun.id)).limit(1))
            full = int(session.scalar(select(func.count()).select_from(LeaderboardWalletCandidate)) or 0)
            truncated = int(
                session.scalar(
                    select(func.count())
                    .select_from(LeaderboardAddressValidation)
                    .where(LeaderboardAddressValidation.is_truncated.is_(True))
                )
                or 0
            )
        return {
            "source": "https://app.hyperliquid.xyz/leaderboard",
            "priority": "primary",
            "status": run.status if run else "IMPORT_REQUIRED",
            "period": run.period if run else "30D",
            "rows_seen": run.rows_seen if run else 0,
            "full_addresses_found": run.full_addresses_found if run else full,
            "truncated_addresses_rejected": run.truncated_addresses_seen if run else truncated,
            "candidates_created": run.candidates_created if run else full,
            "message": "Certaines adresses du leaderboard sont tronquees. Elles sont ignorees tant que le logiciel ne recupere pas l'adresse complete. Aucun wallet n'est invente.",
        }

    @router.get("/api/leaderboard/rows")
    async def leaderboard_rows(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(LeaderboardRow).order_by(LeaderboardRow.id.desc()).limit(limit)).all()
        return [
            {
                "rank": row.rank,
                "address": row.address,
                "address_short": row.address_short,
                "address_is_full": row.address_is_full,
                "account_value_usdc": row.account_value_usdc,
                "pnl_usdc": row.pnl_usdc,
                "roi_pct": row.roi_pct,
                "volume_usdc": row.volume_usdc,
                "validation_status": row.validation_status,
                "rejection_reason": row.rejection_reason,
            }
            for row in rows
        ]

    @router.get("/api/leaderboard/candidates")
    async def leaderboard_candidates(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = latest_leaderboard_candidate_rows(session, limit=limit)
        candidates = sorted(
            (candidate_from_persisted_row(row) for row in rows),
            key=lambda candidate: candidate.leaderboard_score,
            reverse=True,
        )
        return [
            {
                "wallet_address": candidate.wallet_address,
                "rank": candidate.rank,
                "period": candidate.period,
                "account_value_usdc": candidate.account_value_usdc,
                "pnl_usdc": candidate.pnl_usdc,
                "roi_pct": candidate.roi_pct,
                "volume_usdc": candidate.volume_usdc,
                "leaderboard_score": candidate.leaderboard_score,
                "score_kind": "PUBLIC_DISCOVERY_TRIAGE_ONLY",
                "selected_for_backfill": candidate.selected_for_backfill,
            }
            for candidate in candidates
        ]

    @router.get("/api/leaderboard/rejected")
    async def leaderboard_rejected(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(LeaderboardAddressValidation)
                .where(LeaderboardAddressValidation.is_full_address.is_(False))
                .order_by(LeaderboardAddressValidation.id.desc())
                .limit(limit)
            ).all()
        return [
            {
                "raw_value": row.raw_value,
                "status": row.validation_status,
                "rejection_reason": row.rejection_reason,
                "is_truncated": row.is_truncated,
            }
            for row in rows
        ]

    @router.post("/api/leaderboard/scrape")
    async def leaderboard_scrape() -> dict[str, Any]:
        return (await run_safe_action("scrape_leaderboard", settings, state)).model_dump()

    @router.post("/api/leaderboard/probe-network")
    async def leaderboard_probe_network() -> dict[str, Any]:
        return (await run_safe_action("probe_leaderboard_network", settings, state)).model_dump()

    @router.post("/api/leaderboard/extract-dom")
    async def leaderboard_extract_dom() -> dict[str, Any]:
        return (await run_safe_action("extract_leaderboard_dom", settings, state)).model_dump()

    @router.post("/api/leaderboard/import")
    async def leaderboard_import() -> dict[str, Any]:
        return (await run_safe_action("import_leaderboard", settings, state)).model_dump()

    @router.post("/api/leaderboard/validate-addresses")
    async def leaderboard_validate() -> dict[str, Any]:
        return (await run_safe_action("validate_leaderboard_addresses", settings, state)).model_dump()

    @router.get("/api/explorer/status")
    async def explorer_status() -> dict[str, Any]:
        return _explorer_summary()

    @router.get("/api/explorer/events")
    async def explorer_events(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(ExplorerEvent).order_by(ExplorerEvent.id.desc()).limit(limit)).all()
        return [
            {
                "event_type": row.event_type,
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "status": row.status,
                "raw": row.raw_json,
            }
            for row in rows
        ]

    @router.get("/api/explorer/transactions")
    async def explorer_transactions(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(ExplorerTransactionTape).order_by(ExplorerTransactionTape.id.desc()).limit(limit)).all()
        return [
            {
                "tx_hash": row.tx_hash,
                "block": row.block,
                "action_type": row.action_type,
                "wallet_address": row.wallet_address,
                "coin": row.coin,
                "value_usdc": row.value_usdc,
                "status": row.status,
                "candidate_created": row.candidate_created,
                "reason": row.reason,
            }
            for row in rows
        ]

    @router.get("/api/explorer/candidates")
    async def explorer_candidates(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(ExplorerWalletCandidate).order_by(ExplorerWalletCandidate.activity_score.desc()).limit(limit)
            ).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "source": row.source,
                "first_tx_hash": row.first_tx_hash,
                "events_count": row.events_count,
                "coins": row.coins_json,
                "activity_score": row.activity_score,
                "validation_status": row.validation_status,
            }
            for row in rows
        ]

    @router.get("/api/explorer/rejected")
    async def explorer_rejected(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(ExplorerTransaction)
                .where(ExplorerTransaction.validation_status != "FULL_ADDRESS_OK")
                .order_by(ExplorerTransaction.id.desc())
                .limit(limit)
            ).all()
        return [
            {
                "tx_hash": row.tx_hash,
                "address_short": row.address_short,
                "status": row.validation_status,
                "reason": row.validation_status,
            }
            for row in rows
        ]

    @router.get("/api/explorer/revalidation-results")
    async def explorer_revalidation_results(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(ExplorerRevalidationResult).order_by(ExplorerRevalidationResult.id.desc()).limit(limit)
            ).all()
        return [
            {
                "wallet_address": row.wallet_address,
                "ok": row.ok,
                "method": row.method,
                "checked_at_ms": row.checked_at_ms,
                "error_message": row.error_message,
            }
            for row in rows
        ]

    @router.post("/api/explorer/probe")
    async def explorer_probe() -> dict[str, Any]:
        return (await run_safe_action("probe_explorer", settings, state)).model_dump()

    @router.post("/api/explorer/scrape")
    async def explorer_scrape() -> dict[str, Any]:
        return (await run_safe_action("scrape_explorer", settings, state)).model_dump()

    @router.post("/api/explorer/import")
    async def explorer_import() -> dict[str, Any]:
        return (await run_safe_action("import_explorer", settings, state)).model_dump()

    @router.post("/api/explorer/candidates")
    async def explorer_create_candidates() -> dict[str, Any]:
        return (await run_safe_action("explorer_candidates", settings, state)).model_dump()

    @router.post("/api/explorer/revalidate-wallets")
    async def explorer_revalidate_wallets() -> dict[str, Any]:
        return (await run_safe_action("revalidate_explorer_wallets", settings, state)).model_dump()

    @router.get("/api/top-wallets/status")
    async def top_wallets_status() -> dict[str, Any]:
        with session_factory() as session:
            run = session.scalar(select(WalletBootstrapRun).order_by(desc(WalletBootstrapRun.id)).limit(1))
            count = int(session.scalar(select(func.count()).select_from(TopWallet)) or 0)
        return {
            "target": settings.wallet_bootstrap.target_wallets,
            "wallets_available": count,
            "status": run.status if run else ("INCOMPLETE" if count < settings.wallet_bootstrap.target_wallets else "COMPLETE"),
            "honest_incomplete": count < settings.wallet_bootstrap.target_wallets,
        }

    @router.get("/api/top-wallets")
    async def top_wallets(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(TopWallet).order_by(TopWallet.score.desc()).limit(limit)).all()
        return [
            {"wallet_address": row.wallet_address, "rank": row.rank, "source": row.source, "score": row.score, "status": row.status}
            for row in rows
        ]

    @router.get("/api/top-wallets/sources")
    async def top_wallet_sources(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(TopWalletSource).order_by(TopWalletSource.source_score.desc()).limit(limit)).all()
        return [
            {"wallet_address": row.wallet_address, "source": row.source, "source_rank": row.source_rank, "source_score": row.source_score}
            for row in rows
        ]

    @router.get("/api/top-wallets/rejected")
    async def top_wallets_rejected() -> dict[str, Any]:
        return {"items": [], "message": "Aucun wallet tronque ou invente n'est admis dans top_wallets."}

    @router.post("/api/top-wallets/bootstrap")
    async def top_wallets_bootstrap() -> dict[str, Any]:
        return (await run_safe_action("bootstrap_top_wallets", settings, state)).model_dump()

    @router.post("/api/top-wallets/export")
    async def top_wallets_export() -> dict[str, Any]:
        return (await run_safe_action("export_top_wallets", settings, state)).model_dump()

    @router.get("/api/candidates/summary")
    async def candidates_summary() -> dict[str, Any]:
        discovery = _discovery_summary()
        return {
            "candidates": discovery["candidates_found"],
            "selected": discovery["selected_wallets"],
            "rejected": max(0, discovery["candidates_found"] - discovery["selected_wallets"]),
            "positive_pnl": discovery["candidates_positive_pnl"],
            "positive_roi": discovery["candidates_positive_roi"],
        }

    @router.get("/api/candidates")
    async def candidates_all(limit: int = 100) -> list[dict[str, Any]]:
        return await discovery_candidates(limit=limit, offset=0)

    @router.get("/api/candidates/selected")
    async def candidates_selected() -> list[dict[str, Any]]:
        return await discovery_selected()

    @router.get("/api/candidates/rejected")
    async def candidates_rejected(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(
                select(WalletCandidateModel)
                .where(WalletCandidateModel.rejection_reason.is_not(None))
                .order_by(WalletCandidateModel.id.desc())
                .limit(limit)
            ).all()
        return [{"address": row.address, "coin": row.coin, "reason": row.rejection_reason, "source": row.source_name} for row in rows]

    @router.get("/api/candidates/{wallet_address}")
    async def candidate_detail(wallet_address: str) -> dict[str, Any]:
        with session_factory() as session:
            row = session.scalar(select(WalletCandidateModel).where(WalletCandidateModel.address == wallet_address).order_by(desc(WalletCandidateModel.id)).limit(1))
        if row is None:
            raise HTTPException(status_code=404, detail="candidate not found")
        return {"address": row.address, "coin": row.coin, "source": row.source_name, "selected_for_backfill": row.selected_for_backfill, "rejection_reason": row.rejection_reason}

    @router.get("/api/openings/summary")
    async def openings_summary() -> dict[str, Any]:
        return {"openings": safe_count(WalletOpening), "patterns": safe_count(WalletOpeningPatternStats)}

    @router.get("/api/openings/patterns")
    async def openings_patterns(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(WalletOpeningPatternStats).order_by(WalletOpeningPatternStats.opening_pattern_score.desc()).limit(limit)).all()
        return [{"opening_type": row.opening_type, "sample_size": row.sample_size, "win_rate": row.win_rate, "expectancy": row.expectancy, "profit_factor": row.profit_factor, "score": row.opening_pattern_score, "decision": row.decision} for row in rows]

    @router.get("/api/openings/top-profitable")
    async def openings_top_profitable(limit: int = 50) -> list[dict[str, Any]]:
        return await openings_patterns(limit=limit)

    @router.get("/api/openings/by-wallet/{wallet}")
    async def openings_by_wallet(wallet: str) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(WalletOpening).where(WalletOpening.wallet_address == wallet).limit(100)).all()
        return [{"wallet_address": row.wallet_address, "coin": row.coin, "opening_type": row.opening_type, "confidence_score": row.confidence_score} for row in rows]

    @router.get("/api/openings/by-coin/{coin}")
    async def openings_by_coin(coin: str) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(WalletOpening).where(WalletOpening.coin == coin.upper()).limit(100)).all()
        return [{"wallet_address": row.wallet_address, "coin": row.coin, "opening_type": row.opening_type, "confidence_score": row.confidence_score} for row in rows]

    @router.get("/api/openings/rejected")
    async def openings_rejected(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(WalletOpeningPatternStats).where(WalletOpeningPatternStats.decision.like("REJECT%")).limit(limit)).all()
        return [{"opening_type": row.opening_type, "decision": row.decision, "reasons": row.reasons_json} for row in rows]

    @router.get("/api/playbooks/summary")
    async def playbooks_summary() -> dict[str, Any]:
        return {"profiles": safe_count(WalletMethodologyProfile), "playbooks": safe_count(WalletPlaybook)}

    @router.get("/api/playbooks")
    async def playbooks(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(WalletPlaybook).order_by(WalletPlaybook.confidence_score.desc()).limit(limit)).all()
        return [{"wallet_address": row.wallet_address, "coin": row.coin, "playbook_type": row.playbook_type, "rule_summary": row.rule_summary, "confidence_score": row.confidence_score, "status": row.status} for row in rows]

    @router.get("/api/playbooks/{wallet_address}")
    async def playbook_detail(wallet_address: str) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(WalletPlaybook).where(WalletPlaybook.wallet_address == wallet_address).limit(100)).all()
        return [{"coin": row.coin, "rule_summary": row.rule_summary, "opening_rules": row.opening_rules_json, "closing_rules": row.closing_rules_json, "risk_rules": row.risk_rules_json, "status": row.status} for row in rows]

    @router.get("/api/follow-signals/summary")
    async def follow_signals_summary() -> dict[str, Any]:
        return {
            "signals": safe_count(FollowSignal),
            "decisions": safe_count(FollowDecision),
            "paper_orders": safe_count(PaperFollowOrder),
        }

    @router.get("/api/follow-signals")
    async def follow_signals(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(FollowSignal).order_by(FollowSignal.created_at_ms.desc()).limit(limit)).all()
        return [{"id": row.id, "wallet_address": row.wallet_address, "coin": row.coin, "side": row.side, "opening_type": row.opening_type, "signal_age_ms": row.signal_age_ms} for row in rows]

    @router.get("/api/follow-signals/allowed")
    async def follow_signals_allowed(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(FollowDecision).where(FollowDecision.allowed.is_(True)).order_by(FollowDecision.computed_at_ms.desc()).limit(limit)).all()
        return [{"signal_id": row.signal_id, "decision": row.decision, "risk_level": row.risk_level, "reasons": row.reasons_json} for row in rows]

    @router.get("/api/follow-signals/rejected")
    async def follow_signals_rejected(limit: int = 100) -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = session.scalars(select(FollowDecision).where(FollowDecision.allowed.is_(False)).order_by(FollowDecision.computed_at_ms.desc()).limit(limit)).all()
        return [{"signal_id": row.signal_id, "decision": row.decision, "risk_level": row.risk_level, "reasons": row.reasons_json} for row in rows]

    @router.get("/api/follow-signals/{signal_id}")
    async def follow_signal_detail(signal_id: str) -> dict[str, Any]:
        with session_factory() as session:
            signal = session.get(FollowSignal, signal_id)
        if signal is None:
            raise HTTPException(status_code=404, detail="follow signal not found")
        return {"id": signal.id, "wallet_address": signal.wallet_address, "coin": signal.coin, "opening_type": signal.opening_type, "raw": signal.raw_json}

    @router.post("/api/wallets/analyze")
    async def wallets_analyze() -> dict[str, Any]:
        return (await run_safe_action("analyze_wallet", settings, state)).model_dump()

    @router.get("/api/actions/catalog")
    async def actions_catalog() -> list[dict[str, Any]]:
        allowed = set(__import__("hl_observer.ui.safe_actions", fromlist=["ALLOWED_ACTIONS"]).ALLOWED_ACTIONS)
        return [
            item.model_dump()
            for item in build_action_catalog()
            if item.action_id in allowed
        ]

    @router.get("/api/actions/status")
    async def actions_status() -> dict[str, Any]:
        return {"kill_switch_active": state.kill_switch_active, "allowlist_active": True}

    @router.get("/api/help/glossary")
    async def help_glossary() -> dict[str, str]:
        return {
            "leaderboard": "Source publique prioritaire; seules les adresses completes sont exploitables.",
            "adresse tronquee": "Adresse contenant ...; elle est toujours rejetee.",
            "paper": "Simulation locale sans ordre reel.",
            "edge": "Estimation prudente du potentiel restant apres couts.",
            "playbook": "Resume observe-only d'une methodologie wallet, jamais une promesse.",
        }

    @router.post("/api/actions")
    async def actions(request: UiActionRequest) -> dict[str, Any]:
        if request.action == "reset_simulation_session":
            state.simulation_started_at_ms = now_ms()
            state.simulation_starting_equity_usdt = PAPER_EQUITY_USD
            state.simulation_processed_delta_keys.clear()
            state.simulation_virtual_positions.clear()
            state.simulation_ledger_events.clear()
            state.simulation_realized_pnl_usdc = 0.0
            state.simulation_entry_costs_paid_usdc = 0.0
            state.simulation_exit_costs_paid_usdc = 0.0
            state.simulation_reproduced_entries_total = 0
            state.simulation_reproduced_exits_total = 0
            state.simulation_equity_history = [initial_simulation_equity_point(state.simulation_started_at_ms)]
            persist_simulation_state_safe("manual_simulation_reset")
            result_payload = {
                "action": request.action,
                "allowed": True,
                "success": True,
                "level": "INFO",
                "message": "Session simulation remise a zero localement. Aucun ordre cree.",
                "details": {
                    "simulation_started_at_ms": state.simulation_started_at_ms,
                    "state_path": str(simulation_state_path(settings)),
                    "no_real_orders": True,
                },
            }
            await bus.broadcast(
                state.add_event(
                    "simulation_session_reset",
                    result_payload["message"],
                    payload=result_payload["details"],
                )
            )
            return result_payload
        result = await run_safe_action(request.action, settings, state)
        await bus.broadcast(
            state.add_event(
                "ui_action",
                result.message,
                level=result.level,
                payload={"action": request.action, "success": result.success},
            )
        )
        if not result.allowed:
            return result.model_dump()
        return result.model_dump()

    @router.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await bus.connect(websocket)
        try:
            await websocket.send_json(
                {
                    "event_type": "heartbeat",
                    "message": "Connexion locale au cockpit etablie.",
                    "level": "INFO",
                    "timestamp_ms": now_ms(),
                    "payload": {"kill_switch_active": state.kill_switch_active},
                }
            )
            for event in state.events[-25:]:
                await websocket.send_json(event.model_dump())
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            bus.disconnect(websocket)
        except RuntimeError:
            bus.disconnect(websocket)

    def _discovery_summary() -> dict[str, Any]:
        last_run_at_ms = None
        sources_attempted = 0
        candidates_found = 0
        selected_wallets = 0
        errors_count = 0
        last_error = None
        candidates_positive_pnl = 0
        candidates_positive_roi = 0
        try:
            with session_factory() as session:
                run = session.scalar(select(WalletDiscoveryRun).order_by(desc(WalletDiscoveryRun.id)).limit(1))
                if run is not None:
                    last_run_at_ms = run.finished_at_ms or run.started_at_ms
                    sources_attempted = run.sources_attempted
                    candidates_found = run.candidates_found
                    selected_wallets = run.wallets_selected
                    errors_count = run.errors_count
                candidates_positive_pnl = int(
                    session.scalar(
                        select(func.count())
                        .select_from(WalletCandidateModel)
                        .where(WalletCandidateModel.external_pnl_usdc > 0)
                    )
                    or 0
                )
                candidates_positive_roi = int(
                    session.scalar(
                        select(func.count())
                        .select_from(WalletCandidateModel)
                        .where(WalletCandidateModel.external_roi_pct > 0)
                    )
                    or 0
                )
                failed = session.scalar(
                    select(WalletDiscoverySourceModel.error_message)
                    .where(WalletDiscoverySourceModel.error_message.is_not(None))
                    .order_by(WalletDiscoverySourceModel.id.desc())
                    .limit(1)
                )
                last_error = failed
        except SQLAlchemyError as exc:
            last_error = str(exc)
        return {
            "enabled": settings.wallet_discovery.enabled,
            "running": state.discovery_running,
            "last_run_at_ms": last_run_at_ms,
            "sources_attempted": sources_attempted,
            "candidates_found": candidates_found,
            "candidates_positive_pnl": candidates_positive_pnl,
            "candidates_positive_roi": candidates_positive_roi,
            "selected_wallets": selected_wallets,
            "backfilled_wallets": _count_backfilled_selected(),
            "errors_count": errors_count,
            "last_error": last_error,
            "state": state.last_discovery_state,
            "candidates_count": candidates_found,
            "selected_wallets_count": selected_wallets,
            "positive_pnl_count": candidates_positive_pnl,
            "positive_roi_count": candidates_positive_roi,
                "backfilled_wallets_count": _count_backfilled_selected(),
                "selected_wallets_by_coin": _selected_wallets_by_coin(),
            }

    def _has_raw_event(request_type: str) -> bool:
        try:
            with session_factory() as session:
                return bool(
                    session.scalar(
                        select(func.count()).select_from(RawEvent).where(RawEvent.request_type == request_type)
                    )
                )
        except SQLAlchemyError:
            return False

    def _count_backfilled_selected() -> int:
        try:
            with session_factory() as session:
                return int(
                    session.scalar(
                        select(func.count())
                        .select_from(AutoWatchlist)
                        .where(AutoWatchlist.last_backfill_ms.is_not(None))
                    )
                    or 0
                )
        except SQLAlchemyError:
            return 0

    def _discovery_empty_state(discovery: dict[str, Any]) -> str:
        if discovery["candidates_found"] == 0:
            return "Aucun wallet exploitable trouve automatiquement pour le moment."
        if discovery["selected_wallets"] == 0:
            return "Des wallets ont ete trouves, mais aucun ne passe encore les filtres PnL/ROI/activite."
        if discovery["backfilled_wallets"] == 0:
            return "Des wallets sont selectionnes. Le backfill va demarrer ou a ete limite par la configuration."
        return "Les meilleurs wallets ont ete analyses."

    def _market_summary() -> dict[str, Any]:
        try:
            with session_factory() as session:
                coins_discovered = int(session.scalar(select(func.count()).select_from(MarketUniverseModel)) or 0)
                coins_scanned = int(session.scalar(select(func.count(func.distinct(MarketMetric.coin)))) or 0)
                carnets = int(session.scalar(select(func.count()).select_from(RawEvent).where(RawEvent.request_type == "l2Book")) or 0)
                top_metric = session.scalar(select(MarketMetric).order_by(MarketMetric.liquidity_score.desc()).limit(1))
                top_scores = session.scalars(
                    select(WalletCoinScoreModel).order_by(WalletCoinScoreModel.final_score.desc()).limit(5)
                ).all()
                positive_by_coin_rows = session.query(
                    WalletCoinProfileModel.coin,
                    func.count(WalletCoinProfileModel.id),
                ).filter(
                    WalletCoinProfileModel.estimated_pnl_usdc > 0
                ).group_by(WalletCoinProfileModel.coin).all()
        except SQLAlchemyError:
            coins_discovered = 0
            coins_scanned = 0
            carnets = 0
            top_metric = None
            top_scores = []
            positive_by_coin_rows = []
        positive_by_coin = {coin: int(count) for coin, count in positive_by_coin_rows}
        top_coins = [
            {"coin": row.coin, "wallet": row.wallet_address, "score": row.final_score}
            for row in top_scores
        ]
        best = top_scores[0] if top_scores else None
        altcoin_positive = sum(count for coin, count in positive_by_coin.items() if coin not in {"BTC", "ETH"})
        return {
            "price_ok": _has_raw_event("allMids"),
            "coins_discovered": coins_discovered,
            "coins_scanned": coins_scanned,
            "altcoins_enabled": settings.market_universe.altcoins_enabled,
            "best_coin": best.coin if best is not None else (top_metric.coin if top_metric is not None else None),
            "top_wallet": best.wallet_address if best is not None else None,
            "carnets_analyzed": carnets,
            "l2_books_analyzed": carnets,
            "top_coins": top_coins,
            "coin_opportunities": top_coins,
            "wallets_positive_pnl_by_coin": positive_by_coin,
            "wallets_positive_pnl_altcoins": altcoin_positive,
        }

    def _autoscan_summary() -> dict[str, Any]:
        resolved_state = _resolved_autoscan_state()
        return {
            "running": state.discovery_running or state.autoscan_running,
            "started": state.autoscan_started,
            "current_step": state.autoscan_current_step,
            "progress_percent": state.autoscan_progress_percent,
            "last_state": resolved_state,
            "last_error": state.last_discovery_error,
            "analyzes": [
                {"group": "Marches", "items": ["meta", "allMids", "l2Book multi-coins", "liquidite", "spread"]},
                {"group": "Leaderboard", "items": ["lignes publiques", "adresses completes", "tronquees rejetees", "candidats"]},
                {"group": "Explorer", "items": ["transactions", "tx hashes", "adresses completes", "transaction tape", "revalidation"]},
                {"group": "Wallets", "items": ["watchlist", "scan queue", "fills", "positions", "deltas par coin"]},
                {"group": "Intelligence", "items": ["ouvertures", "fermetures", "profits", "patterns", "playbooks"]},
                {"group": "Paper/Risque", "items": ["follow signals", "risk gates", "paper simulation", "testnet locked"]},
            ],
        }

    def _resolved_autoscan_state() -> str:
        if state.autoscan_started and state.last_discovery_state == "idle" and not state.autoscan_running:
            return "completed_no_wallets"
        return state.last_discovery_state

    def _leaderboard_summary() -> dict[str, Any]:
        try:
            with session_factory() as session:
                run = session.scalar(select(LeaderboardRun).order_by(desc(LeaderboardRun.id)).limit(1))
                full = int(session.scalar(select(func.count()).select_from(LeaderboardWalletCandidate)) or 0)
                truncated = int(
                    session.scalar(
                        select(func.count())
                        .select_from(LeaderboardAddressValidation)
                        .where(LeaderboardAddressValidation.is_truncated.is_(True))
                    )
                    or 0
                )
        except SQLAlchemyError:
            run = None
            full = 0
            truncated = 0
        return {
            "leaderboard_read": run is not None,
            "rows_seen": run.rows_seen if run is not None else 0,
            "full_addresses_found": run.full_addresses_found if run is not None else full,
            "truncated_addresses_rejected": run.truncated_addresses_seen if run is not None else truncated,
            "candidates_created": run.candidates_created if run is not None else full,
            "status": run.status if run is not None else "IMPORT_REQUIRED",
        }

    def _explorer_summary() -> dict[str, Any]:
        try:
            with session_factory() as session:
                run = session.scalar(select(ExplorerRun).order_by(desc(ExplorerRun.id)).limit(1))
                transactions = int(session.scalar(select(func.count()).select_from(ExplorerTransaction)) or 0)
                tape = int(session.scalar(select(func.count()).select_from(ExplorerTransactionTape)) or 0)
                candidates = int(session.scalar(select(func.count()).select_from(ExplorerWalletCandidate)) or 0)
                rejected = int(
                    session.scalar(
                        select(func.count())
                        .select_from(ExplorerTransaction)
                        .where(ExplorerTransaction.validation_status != "FULL_ADDRESS_OK")
                    )
                    or 0
                )
        except SQLAlchemyError:
            run = None
            transactions = 0
            tape = 0
            candidates = 0
            rejected = 0
        return {
            "status": run.status if run is not None else "IMPORT_REQUIRED",
            "method": run.method if run is not None else None,
            "endpoints_found": run.endpoints_found if run is not None else 0,
            "events_seen": run.events_seen if run is not None else 0,
            "transactions_stored": transactions,
            "transaction_tape": tape,
            "full_addresses_found": run.full_addresses_found if run is not None else 0,
            "truncated_addresses_rejected": run.truncated_addresses_rejected if run is not None else rejected,
            "candidates_created": candidates,
            "error_message": run.error_message if run is not None else None,
            "next_action": "import_explorer_csv" if candidates == 0 else "revalidate_explorer_wallets",
        }

    def _intelligence_summary() -> dict[str, Any]:
        return {
            "openings_detected": safe_count(WalletOpening),
            "closings_detected": safe_count(WalletClosing),
            "patterns_ranked": safe_count(WalletOpeningPatternStats),
            "playbooks": safe_count(WalletPlaybook),
            "follow_signals": safe_count(FollowSignal),
            "paper_follow_orders": safe_count(PaperFollowOrder),
        }

    def _selected_wallets_by_coin() -> dict[str, int]:
        try:
            with session_factory() as session:
                rows = session.query(AutoWatchlist.coin, func.count(AutoWatchlist.id)).group_by(AutoWatchlist.coin).all()
        except SQLAlchemyError:
            return {}
        return {coin or "GLOBAL": int(count) for coin, count in rows}

    router.build_bot_simulation = build_bot_simulation
    return router
