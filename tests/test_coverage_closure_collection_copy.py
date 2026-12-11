from __future__ import annotations

from types import SimpleNamespace

import hl_observer.collection.run_collect_all as collect_all
import hl_observer.copy_mode.multi_wallet_copy_session as multi_session
import hl_observer.paper_trading.mirror_paper_executor as mirror_executor
from hl_observer.copy_mode.multi_wallet_copy_session import (
    MultiWalletSessionConfig,
    run_multi_wallet_copy_session,
)
from hl_observer.copy_mode.wallet_mirror_runtime import (
    MirrorCandidate,
    MirrorRuntimeConfig,
    mirror_candidate_from_delta,
)
from hl_observer.position_lifecycle.reconstructor import LifecycleAction
from hl_observer.risk.proportional_paper_sizer import ProportionalSizingConfig
from hl_observer.risk.slippage_guard_v2 import SlippageGuardConfig, SlippageGuardDecision
from hl_observer.scoring.live_wallet_scoring_loop import score_live_wallets
from hl_observer.signals.leader_delta import LeaderDelta


def _candidate(
    candidate_id: str,
    *,
    coin: str = "BTC",
    side: str = "LONG",
    wallet_score: float = 0.9,
    copyability: float = 0.8,
    confidence: float = 0.7,
    reasons: tuple[str, ...] = (),
    leader_time: int | None = 1000,
    observed_time: int = 1100,
    max_signal_age_ms: int = 3000,
    leader_size: float = 1.0,
    copy_ratio: float | None = 0.05,
    slippage_budget_bps: float | None = 10.0,
) -> MirrorCandidate:
    return MirrorCandidate(
        candidate_id=candidate_id,
        leader_wallet=f"0x{candidate_id}",
        coin=coin,
        leader_action="OPEN_SHORT" if side == "SHORT" else "OPEN_LONG",
        side=side,
        leader_size=leader_size,
        leader_price=100.0,
        leader_time=leader_time,
        observed_time=observed_time,
        copy_ratio=copy_ratio,
        wallet_score=wallet_score,
        copyability_score=copyability,
        slippage_budget_bps=slippage_budget_bps,
        source_fill_refs=("fill-1",),
        confidence=confidence,
        reason_codes=reasons,
        max_signal_age_ms=max_signal_age_ms,
    )


def test_live_wallet_scoring_empty_insufficient_positive_negative_and_bounds() -> None:
    assert score_live_wallets([]) == ()
    rows = score_live_wallets(
        [
            {"wallet": "0xA", "events": 1, "wins": 1, "paper_pnl": 2, "recency_score": 2},
            {"wallet": "0xB", "fill_count": 10, "positive_events": 0, "realized_pnl": -5, "recency_score": -2},
            {"wallet": "0xC", "events": 20, "wins": 10, "paper_pnl": 0, "recency_score": 0.5},
        ],
        min_events=3,
    )
    assert rows[0].wallet == "0xa"
    assert rows[0].reason_codes == ("INSUFFICIENT_LIVE_EVENTS",)
    assert rows[0].wallet_score <= 1.0 and rows[0].copyability_score <= 1.0
    assert rows[1].wallet == "0xb"
    assert rows[1].wallet_score >= 0.0 and rows[1].copyability_score >= 0.0
    assert rows[2].reason_codes == ()


def test_multi_wallet_session_rejects_preinvalid_and_conflicts(monkeypatch) -> None:
    invalid = _candidate("bad", reasons=("STALE",))
    valid_a = _candidate("a")
    valid_b = _candidate("b")

    monkeypatch.setattr(
        multi_session,
        "resolve_copy_conflicts",
        lambda rows, min_same_side_leaders: SimpleNamespace(accepted=False, reason_codes=("NO_CONSENSUS",)),
    )
    result = run_multi_wallet_copy_session(
        [invalid, valid_a, valid_b],
        equity_usdt=1000.0,
        mids={"BTC": 101.0},
        observed_at_ms=1200,
    )
    assert result.accepted == ()
    assert result.groups_seen == 1
    reasons = {row["candidate_id"]: row["reason_codes"] for row in result.rejected}
    assert reasons["bad"] == ["STALE"]
    assert reasons["a"] == ["NO_CONSENSUS"]
    assert reasons["b"] == ["NO_CONSENSUS"]
    assert result.paper_only and not result.external_action


def test_multi_wallet_session_resolves_opposed_leaders_per_coin_before_side(monkeypatch) -> None:
    executed: list[tuple[str, str]] = []

    def _execute(candidate, **_kwargs):
        executed.append((candidate.coin, candidate.side))
        return SimpleNamespace(accepted=True, reason_codes=())

    monkeypatch.setattr(multi_session, "execute_mirror_candidate_paper", _execute)

    opposed = run_multi_wallet_copy_session(
        [_candidate("long-a"), _candidate("long-b"), _candidate("short-a", side="SHORT"), _candidate("short-b", side="SHORT")],
        equity_usdt=1000.0,
        mids={},
        observed_at_ms=1200,
    )
    assert opposed.accepted == ()
    assert executed == []
    assert opposed.groups_seen == 1
    assert {row["candidate_id"] for row in opposed.rejected} == {
        "long-a", "long-b", "short-a", "short-b"
    }
    assert all(row["reason_codes"] == ["CONFLICTING_LEADERS"] for row in opposed.rejected)

    executed.clear()
    majority_is_not_consensus = run_multi_wallet_copy_session(
        [_candidate("long-c"), _candidate("long-d"), _candidate("short-c", side="SHORT")],
        equity_usdt=1000.0,
        mids={},
        observed_at_ms=1200,
    )
    assert majority_is_not_consensus.accepted == ()
    assert executed == []
    assert all(row["reason_codes"] == ["CONFLICTING_LEADERS"] for row in majority_is_not_consensus.rejected)

    executed.clear()
    one_admissible_side = run_multi_wallet_copy_session(
        [_candidate("long-e"), _candidate("long-f"), _candidate("short-invalid", side="SHORT", reasons=("LOW_SCORE",))],
        equity_usdt=1000.0,
        mids={},
        observed_at_ms=1200,
    )
    assert len(one_admissible_side.accepted) == 1
    assert executed == [("BTC", "LONG")]
    assert any(row["candidate_id"] == "short-invalid" and row["reason_codes"] == ["LOW_SCORE"] for row in one_admissible_side.rejected)

    executed.clear()
    independent_coins = run_multi_wallet_copy_session(
        [_candidate("btc-a"), _candidate("btc-b"), _candidate("eth-a", coin="ETH", side="SHORT"), _candidate("eth-b", coin="ETH", side="SHORT")],
        equity_usdt=1000.0,
        mids={},
        observed_at_ms=1200,
    )
    assert set(executed) == {("BTC", "LONG"), ("ETH", "SHORT")}
    assert len(independent_coins.accepted) == 2
    assert independent_coins.groups_seen == 2


def test_mirror_executor_rechecks_signal_age_after_queue_delay(monkeypatch) -> None:
    candidate = _candidate("delayed", leader_time=1000, observed_time=1100)

    def _must_not_size(**_kwargs):
        raise AssertionError("stale mirror signal reached paper sizing")

    monkeypatch.setattr(mirror_executor, "size_proportional_paper_notional", _must_not_size)
    result = mirror_executor.execute_mirror_candidate_paper(
        candidate,
        equity_usdt=1000.0,
        mid_price=100.0,
        observed_at_ms=4001,
    )
    assert not result.accepted
    assert "MIRROR_SIGNAL_TOO_OLD" in result.reason_codes


def test_mirror_executor_freshness_boundary_and_uncertain_clocks_fail_closed() -> None:
    fresh_at_boundary = mirror_executor.execute_mirror_candidate_paper(
        _candidate("boundary"),
        equity_usdt=1000.0,
        mid_price=100.0,
        observed_at_ms=4000,
    )
    assert fresh_at_boundary.evidence["signal_freshness"]["status"] == "FRESH"
    assert fresh_at_boundary.evidence["signal_freshness"]["age_at_decision_ms"] == 3000
    assert "MIRROR_SIGNAL_TOO_OLD" not in fresh_at_boundary.reason_codes

    cases = (
        (_candidate("future", leader_time=1101), 1200, "MIRROR_SIGNAL_AFTER_OBSERVATION", "UNMEASURABLE"),
        (_candidate("before-observation"), 1099, "MIRROR_DECISION_BEFORE_OBSERVATION", "UNMEASURABLE"),
        (_candidate("unknown", leader_time=None), 1200, "LEADER_TIME_MISSING", "UNMEASURABLE"),
        (_candidate("custom-policy", max_signal_age_ms=999), 2000, "MIRROR_SIGNAL_TOO_OLD", "STALE"),
    )
    for candidate, decision_at_ms, expected_reason, expected_status in cases:
        result = mirror_executor.execute_mirror_candidate_paper(
            candidate,
            equity_usdt=1000.0,
            mid_price=100.0,
            observed_at_ms=decision_at_ms,
        )
        assert not result.accepted
        assert expected_reason in result.reason_codes
        assert result.evidence["signal_freshness"]["status"] == expected_status


def test_mirror_candidate_carries_the_creation_freshness_policy() -> None:
    delta = LeaderDelta(
        delta_id="freshness-policy",
        wallet="0xabc",
        coin="BTC",
        action=LifecycleAction.OPEN_LONG,
        previous_size=0.0,
        current_size=1.0,
        delta_size=1.0,
        observed_at_ms=1100,
        leader_event_time_ms=1000,
        source="fixture:d119",
        confidence=0.9,
    )
    candidate = mirror_candidate_from_delta(
        delta,
        leader_price=100.0,
        observed_time_ms=1100,
        wallet_score=0.9,
        copyability_score=0.9,
        config=MirrorRuntimeConfig(max_signal_age_ms=2500),
    )
    assert candidate.max_signal_age_ms == 2500

    future_delta = LeaderDelta(
        delta_id="future-freshness-policy",
        wallet="0xabc",
        coin="BTC",
        action=LifecycleAction.OPEN_LONG,
        previous_size=0.0,
        current_size=1.0,
        delta_size=1.0,
        observed_at_ms=1100,
        leader_event_time_ms=1101,
        source="fixture:d119",
        confidence=0.9,
    )
    future_candidate = mirror_candidate_from_delta(
        future_delta,
        leader_price=100.0,
        observed_time_ms=1100,
        wallet_score=0.9,
        copyability_score=0.9,
        config=MirrorRuntimeConfig(max_signal_age_ms=2500),
    )
    assert "MIRROR_SIGNAL_AFTER_OBSERVATION" in future_candidate.reason_codes


def test_mirror_executor_uses_candidate_copy_ratio_capped_by_policy(monkeypatch) -> None:
    captured_slippage_limits: list[float] = []

    def _stop_after_sizing(**kwargs):
        captured_slippage_limits.append(kwargs["config"].max_slippage_bps)
        return SlippageGuardDecision(False, "TEST_STOP_AFTER_SIZING", None, 0.0, 0.0, {})

    monkeypatch.setattr(mirror_executor, "evaluate_slippage_guard_v2", _stop_after_sizing)
    policy = ProportionalSizingConfig(copy_ratio=0.05, max_mirror_notional_usdt=100.0, max_equity_pct=10.0)
    expected = ((0.01, 10.0, 0.01, False), (0.02, 20.0, 0.02, False), (0.08, 50.0, 0.05, True))
    for candidate_ratio, expected_notional, expected_effective, was_capped in expected:
        result = mirror_executor.execute_mirror_candidate_paper(
            _candidate(f"ratio-{candidate_ratio}", leader_size=10.0, copy_ratio=candidate_ratio),
            equity_usdt=1000.0,
            mid_price=100.0,
            observed_at_ms=1200,
            config=mirror_executor.MirrorPaperExecutionConfig(sizing=policy),
        )
        sizing = result.evidence["sizing"]
        assert sizing["paper_notional_usdt"] == expected_notional
        assert sizing["copy_ratio"] == expected_effective
        ratio_policy = result.evidence["copy_ratio_policy"]
        assert ratio_policy["effective"] == expected_effective
        assert ratio_policy["capped"] is was_capped
    assert len(captured_slippage_limits) == 3


def test_mirror_executor_enforces_the_stricter_candidate_slippage_budget() -> None:
    def deny_after_slippage(_intent):
        return False, ("TEST_STOP_AFTER_SLIPPAGE",)

    result_10bps = mirror_executor.execute_mirror_candidate_paper(
        _candidate("slippage-10", leader_size=10.0, copy_ratio=0.01, slippage_budget_bps=3.0),
        equity_usdt=1000.0,
        mid_price=100.0,
        asks=((100.1, 1.0),),
        bids=((99.9, 1.0),),
        observed_at_ms=1200,
        risk_fn=deny_after_slippage,
        config=mirror_executor.MirrorPaperExecutionConfig(
            sizing=ProportionalSizingConfig(copy_ratio=0.05),
            slippage=SlippageGuardConfig(max_slippage_bps=18.0),
        ),
    )
    assert result_10bps.evidence["slippage_budget_policy"]["effective"] == 3.0
    assert result_10bps.evidence["slippage_guard"]["accepted"] is False

    result_at_18bps = mirror_executor.execute_mirror_candidate_paper(
        _candidate("slippage-global-cap", leader_size=10.0, copy_ratio=0.01, slippage_budget_bps=30.0),
        equity_usdt=1000.0,
        mid_price=100.0,
        asks=((100.1, 1.0),),
        bids=((99.9, 1.0),),
        observed_at_ms=1200,
        risk_fn=deny_after_slippage,
        config=mirror_executor.MirrorPaperExecutionConfig(
            sizing=ProportionalSizingConfig(copy_ratio=0.05),
            slippage=SlippageGuardConfig(max_slippage_bps=18.0),
        ),
    )
    assert result_at_18bps.evidence["slippage_budget_policy"]["effective"] == 18.0
    assert result_at_18bps.evidence["slippage_budget_policy"]["capped"] is True
    assert result_at_18bps.evidence["slippage_guard"]["accepted"] is True
    assert "TEST_STOP_AFTER_SLIPPAGE" in result_at_18bps.reason_codes


def test_mirror_executor_rejects_missing_signal_slippage_budget_before_sizing(monkeypatch) -> None:
    def _must_not_size(**_kwargs):
        raise AssertionError("missing candidate slippage budget reached sizing")

    monkeypatch.setattr(mirror_executor, "size_proportional_paper_notional", _must_not_size)
    result = mirror_executor.execute_mirror_candidate_paper(
        _candidate("missing-budget", slippage_budget_bps=None),
        equity_usdt=1000.0,
        mid_price=100.0,
        observed_at_ms=1200,
    )
    assert not result.accepted
    assert "MIRROR_SLIPPAGE_BUDGET_INVALID" in result.reason_codes


def test_mirror_executor_rejects_missing_copy_ratio_before_sizing(monkeypatch) -> None:
    def _must_not_size(**_kwargs):
        raise AssertionError("missing candidate copy ratio reached sizing")

    monkeypatch.setattr(mirror_executor, "size_proportional_paper_notional", _must_not_size)
    result = mirror_executor.execute_mirror_candidate_paper(
        _candidate("missing-copy-ratio", copy_ratio=None),
        equity_usdt=1000.0,
        mid_price=100.0,
        observed_at_ms=1200,
    )
    assert not result.accepted
    assert "MIRROR_COPY_RATIO_INVALID" in result.reason_codes


def test_mirror_executor_slippage_budget_is_inclusive_and_rechecked_on_residual_book() -> None:
    config = mirror_executor.MirrorPaperExecutionConfig(
        sizing=ProportionalSizingConfig(copy_ratio=0.05),
        slippage=SlippageGuardConfig(max_slippage_bps=18.0),
    )
    at_budget = mirror_executor.execute_mirror_candidate_paper(
        _candidate("slippage-boundary", leader_size=10.0, copy_ratio=0.01, slippage_budget_bps=3.0),
        equity_usdt=1000.0,
        mid_price=100.0,
        asks=((100.03, 1.0),),
        bids=((99.97, 1.0),),
        observed_at_ms=1200,
        risk_fn=lambda _intent: (False, ("TEST_STOP_AFTER_SLIPPAGE",)),
        config=config,
    )
    assert at_budget.evidence["slippage_guard"]["slippage_bps"] <= 3.0
    assert at_budget.evidence["slippage_guard"]["accepted"] is True

    residual_book = mirror_executor.execute_mirror_candidate_paper(
        _candidate("slippage-residual-book", leader_size=10.0, copy_ratio=0.01, slippage_budget_bps=3.0),
        equity_usdt=1000.0,
        mid_price=100.0,
        asks=((100.03, 0.05),),
        bids=((99.97, 0.05),),
        observed_at_ms=1200,
        risk_fn=lambda _intent: (False, ("TEST_STOP_AFTER_SLIPPAGE",)),
        config=config,
    )
    assert residual_book.evidence["slippage_guard"]["accepted"] is False
    assert residual_book.evidence["slippage_budget_policy"]["effective"] == 3.0


def test_multi_wallet_session_selects_best_executes_accept_and_reject(monkeypatch) -> None:
    a = _candidate("a", wallet_score=0.7, copyability=0.7, confidence=0.7)
    b = _candidate("b", wallet_score=0.9, copyability=0.8, confidence=0.8)
    c = _candidate("c", coin="ETH", wallet_score=0.8)
    d = _candidate("d", coin="ETH", wallet_score=0.7)
    seen = []

    monkeypatch.setattr(
        multi_session,
        "resolve_copy_conflicts",
        lambda rows, min_same_side_leaders: SimpleNamespace(accepted=True, reason_codes=()),
    )

    def _execute(candidate, **kwargs):
        seen.append((candidate.candidate_id, kwargs["mid_price"], kwargs["asks"], kwargs["bids"], kwargs["book_exchange_ts_ms"]))
        if candidate.coin == "BTC":
            return SimpleNamespace(accepted=True, reason_codes=())
        return SimpleNamespace(accepted=False, reason_codes=("PAPER_REJECT",))

    monkeypatch.setattr(multi_session, "execute_mirror_candidate_paper", _execute)
    result = run_multi_wallet_copy_session(
        [a, b, c, d],
        equity_usdt=1000.0,
        mids={"BTC": 101.0},
        books={"BTC": {"asks": ((101.0, 1.0),), "bids": ((99.0, 1.0),), "exchange_ts_ms": 1199}},
        observed_at_ms=1200,
    )
    assert len(result.accepted) == 1
    assert seen[0][0] == "b"
    assert seen[0][1] == 101.0
    assert seen[0][2] == ((101.0, 1.0),)
    assert seen[0][3] == ((99.0, 1.0),)
    assert seen[0][4] == 1199
    assert seen[1][0] == "c"
    assert seen[1][1] == 100.0
    assert any(row["candidate_id"] == "c" and row["reason_codes"] == ["PAPER_REJECT"] for row in result.rejected)


def test_multi_wallet_session_honors_max_positions(monkeypatch) -> None:
    btc = [_candidate("a"), _candidate("b")]
    eth = [_candidate("c", coin="ETH"), _candidate("d", coin="ETH")]
    monkeypatch.setattr(
        multi_session,
        "resolve_copy_conflicts",
        lambda rows, min_same_side_leaders: SimpleNamespace(accepted=True, reason_codes=()),
    )
    monkeypatch.setattr(
        multi_session,
        "execute_mirror_candidate_paper",
        lambda candidate, **kwargs: SimpleNamespace(accepted=True, reason_codes=()),
    )
    result = run_multi_wallet_copy_session(
        btc + eth,
        equity_usdt=1000.0,
        mids={},
        observed_at_ms=1200,
        config=MultiWalletSessionConfig(max_positions_per_run=1),
    )
    assert len(result.accepted) == 1
    limited = [row for row in result.rejected if row["reason_codes"] == ["MAX_POSITIONS_PER_RUN"]]
    assert len(limited) == 2


class _FakeSession:
    def __init__(self) -> None:
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def commit(self) -> None:
        self.commits += 1


class _Report:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    def summary(self) -> str:
        return "COLLECT_ALL_TEST_SUMMARY"


def _install_collect_all_fakes(monkeypatch, *, report_ok: bool):
    settings = SimpleNamespace(
        database_url="sqlite://",
        wallet_scanner=SimpleNamespace(scan_max_wallets_per_run=12, scan_batch_size=3),
    )
    sessions = []
    calls = []
    monkeypatch.setattr(collect_all, "load_settings", lambda: settings)
    monkeypatch.setattr(collect_all, "create_sqlite_engine", lambda url: ("engine", url))

    def _factory(engine):
        def _make():
            session = _FakeSession()
            sessions.append(session)
            return session
        return _make

    monkeypatch.setattr(collect_all, "create_session_factory", _factory)
    monkeypatch.setattr(
        collect_all,
        "MarketDiscoveryPlan",
        lambda **kwargs: SimpleNamespace(**kwargs),
    )

    async def _markets(plan, passed_settings):
        calls.append(("markets", plan.max_coins, plan.store, plan.dry_run))
        return SimpleNamespace(coins_discovered=7)

    monkeypatch.setattr(collect_all, "run_discover_markets", _markets)
    monkeypatch.setattr(
        collect_all,
        "build_wallet_discovery_plan",
        lambda passed_settings, **kwargs: SimpleNamespace(**kwargs),
    )
    monkeypatch.setattr(
        collect_all,
        "run_wallet_discovery",
        lambda plan, passed_settings: (calls.append(("wallets", plan.store, plan.dry_run)) or SimpleNamespace(candidates_found=9)),
    )
    monkeypatch.setattr(
        collect_all,
        "bootstrap_top_wallets",
        lambda passed_settings, **kwargs: calls.append(("bootstrap", kwargs["target"], kwargs["source"], kwargs["store"])),
    )
    monkeypatch.setattr(
        collect_all,
        "scan_wallet_queue",
        lambda session, **kwargs: calls.append(("scan", kwargs["max_wallets"], kwargs["batch_size"], kwargs["dry_run"])),
    )

    def _run_steps(steps):
        names = []
        for name, callback in steps:
            names.append(name)
            value = callback()
            assert isinstance(value, str)
        calls.append(("steps", tuple(names)))
        return _Report(report_ok)

    monkeypatch.setattr(collect_all, "run_steps", _run_steps)
    return calls, sessions


def test_collect_all_main_executes_all_read_only_collection_steps(monkeypatch, capsys) -> None:
    calls, sessions = _install_collect_all_fakes(monkeypatch, report_ok=True)
    rc = collect_all.main(["--max-coins", "25", "--target", "42"])
    assert rc == 0
    assert ("markets", 25, True, False) in calls
    assert ("wallets", True, False) in calls
    assert ("bootstrap", 42, "all", True) in calls
    assert ("scan", 12, 3, False) in calls
    assert any(row[0] == "steps" for row in calls)
    assert len(sessions) == 2 and all(session.commits == 1 for session in sessions)
    assert "COLLECT_ALL_TEST_SUMMARY" in capsys.readouterr().out


def test_collect_all_main_propagates_report_failure(monkeypatch) -> None:
    _install_collect_all_fakes(monkeypatch, report_ok=False)
    assert collect_all.main([]) == 1
