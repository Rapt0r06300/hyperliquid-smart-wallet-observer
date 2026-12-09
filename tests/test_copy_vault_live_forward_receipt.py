from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hl_observer.backtesting import copy_vault_local_lab as local_lab
from hl_observer.backtesting.copy_vault_champion_deploye import (
    CHEMIN_CHAMPION_DEPLOYE,
)
from hl_observer.backtesting.copy_vault_live_forward_receipt import (
    LIVE_FORWARD_LEDGER_RELPATH,
    emit_direct_live_paper_receipt,
    verify_direct_live_paper_receipt,
)
from hl_observer.paper_trading.fusion_paper_engine_adapter import (
    FusionPaperEngineSummary,
    run_copy_votes_and_emit_forward_receipt,
)
from hl_observer.paper_trading.paper_engine import PaperDecisionResult, PaperEngine
from hl_observer.copy_wallet.copy_conflict_resolver import LeaderVote


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _fake_paper_summary(
    *, paper_only: bool = True, real_execution: bool = False, attribution: dict | None = None,
) -> FusionPaperEngineSummary:
    decision = PaperDecisionResult(
        accepted=True,
        risk_decision=None,
        trade=None,
        position=None,
        cash_usdt=100.0,
        equity_usdt=100.0,
        realized_pnl_usdt=0.0,
        unrealized_pnl_usdt=0.0,
        drawdown_usdt=0.0,
        reason_codes=("OK",),
        evidence_hash=_sha("paper-decision-evidence-1"),
        decision_context={"copy_vault_frozen_candidate": attribution} if attribution else {},
    )
    return FusionPaperEngineSummary(
        decisions=(decision,),
        accepted_count=1,
        equity_usdt=100.0,
        drawdown_usdt=0.0,
        paper_only=paper_only,
        real_execution=real_execution,
    )


def _proven_candidate_payload(
    *,
    candidate_id: str,
    params: dict[str, object],
    params_sha: str,
    engine_sha: str,
    config_sha: str,
    selection_digest: str,
    inventory_sha: str,
    catalog_sha: str,
    receipt: dict[str, object] | None,
) -> dict[str, object]:
    forward_block: dict[str, object] = {
        "eligible": True,
        "heldout_evaluated": True,
        "retuned_on_heldout": False,
        "active_days": 3,
        "daily_mean_net_pnl_usd": 2.5,
        "daily_mean_net_pnl_usd_exact_decimal": "2.5",
    }
    if receipt is not None:
        forward_block["observed_live"] = True
        forward_block["observation_mode"] = "DIRECT_LIVE_PAPER"
        forward_block["receipt_sha256"] = receipt["receipt_sha256"]
    return {
        "freeze_created": True,
        "status": "PROVEN",
        "economically_proven": True,
        "heldout_evaluated": True,
        "data_complete": True,
        "paper_read_only": True,
        "real_execution": False,
        "paper_capital_usd": 100.0,
        "selection_digest": selection_digest,
        "source_asset_inventory_sha256": inventory_sha,
        "source_catalog_sha256": catalog_sha,
        "engine_source_sha256": engine_sha,
        "campaign_config_sha256": config_sha,
        "validation": {"eligible": True, "heldout_evaluated": True, "retuned_on_heldout": False},
        "oos": {"eligible": True, "heldout_evaluated": True, "retuned_on_heldout": False},
        "forward": forward_block,
        "forward_observation_receipt": receipt,
        "selected_candidate": {
            "candidate_id": candidate_id,
            "candidate": params,
            "parameters_sha256": params_sha,
            "freeze": {
                "campaign_id": candidate_id,
                "parameters": params,
                "parameters_sha256": params_sha,
                "frozen_at_ms": receipt.get("frozen_at_ms") if receipt else None,
            },
        },
        "challenger_comparison": {
            "comparable": True,
            "comparison_segment": "forward",
            "baseline_daily_net_usd": 1.0,
            "candidate_daily_net_usd": 2.5,
            "improvement_usd_per_day": 1.5,
            "promotion_eligible": True,
        },
        "comparison": {"trial_count": 1},
    }


def test_authoritative_observation_alone_does_not_promote_champion(
    tmp_path: Path,
) -> None:
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    frozen_at_ms = now_ms - 60_000
    obs_ts = now_ms - 5_000
    engine_sha = local_lab._campaign_engine_source_sha256(local_lab._load_pipeline())
    params = {"min_consensus_wallets": 3, "min_dominance_ratio": 0.72}
    params_sha = local_lab.parameter_hash(params)
    config_sha = _sha("cfg-e2e")
    selection_digest = _sha("sel-e2e")
    inventory_sha = _sha("inv-e2e")
    catalog_sha = _sha("cat-e2e")

    receipt = emit_direct_live_paper_receipt(
        tmp_path,
        candidate_id="cand-live-1",
        parameters_sha256=params_sha,
        engine_source_sha256=engine_sha,
        campaign_config_sha256=config_sha,
        selection_digest=selection_digest,
        source_asset_inventory_sha256=inventory_sha,
        source_catalog_sha256=catalog_sha,
        frozen_at_ms=frozen_at_ms,
        paper_summary=_fake_paper_summary(attribution={
            "candidate_id": "cand-live-1", "parameters_sha256": params_sha,
            "engine_source_sha256": engine_sha, "campaign_config_sha256": config_sha,
            "selection_digest": selection_digest, "source_asset_inventory_sha256": inventory_sha,
            "source_catalog_sha256": catalog_sha,
        }),
        observation_timestamps_ms=[obs_ts],
        now_ms=now_ms,
    )

    payload = _proven_candidate_payload(
        candidate_id="cand-live-1",
        params=params,
        params_sha=params_sha,
        engine_sha=engine_sha,
        config_sha=config_sha,
        selection_digest=selection_digest,
        inventory_sha=inventory_sha,
        catalog_sha=catalog_sha,
        receipt=receipt,
    )

    # Without root (self-attested call), proof is still refused!
    assert local_lab._has_complete_economic_proof(payload) is False
    # The ledger authenticates the observation, not the reported PnL.
    assert verify_direct_live_paper_receipt(payload, root=tmp_path, now_ms=now_ms)
    assert local_lab._has_complete_economic_proof(payload, root=tmp_path) is False

    day_ms = 86_400_000
    day0 = ((frozen_at_ms // day_ms) - 2) * day_ms
    day_starts = [day0, day0 + day_ms, day0 + 2 * day_ms]
    day_starts_sha = hashlib.sha256(
        json.dumps(day_starts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    baseline_params = {"min_consensus_wallets": 2, "min_dominance_ratio": 0.60}
    baseline_params_sha = local_lab.parameter_hash(baseline_params)
    forward_contract = {
        "schema_version": "hypersmart.copy_vault_paired_daily_contract.v1",
        "segment": "forward",
        "promotion_eligible": False,
        "dataset_identity_sha256": selection_digest,
        "engine_source_sha256": engine_sha,
        "cost_model_sha256": _sha("cost-model"),
        "execution_model_sha256": _sha("exec-model"),
        "calendar_day_starts_ms_sha256": day_starts_sha,
        "paper_capital_usd": 100.0,
        "paper_leverage": 1.0,
        "trial_count": 1,
        "window_start_ms": day_starts[0],
        "window_end_ms": day_starts[-1] + day_ms,
    }
    payload["comparison_contracts"] = {"forward": forward_contract}
    payload["comparison_strategy_parameters"] = params
    payload["comparison_strategy_parameters_sha256"] = params_sha
    payload["forward"].update({
        "start_ms": forward_contract["window_start_ms"],
        "end_ms": forward_contract["window_end_ms"],
        "economic_valuation_status": "MEASURED_OR_NO_SETTLEMENT",
        "funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"},
        "paper_read_only": True,
        "real_execution": False,
        "calendar_day_statistics": {
            "status": "MEASURABLE",
            "calendar_day_count": len(day_starts),
            "calendar_day_starts_ms": day_starts,
            "calendar_day_net_pnl_usd_exact_decimal": ["2.5", "2.6", "2.4"],
        },
    })
    current_baseline = {
        "comparison_contracts": {"forward": forward_contract},
        "comparison_strategy_parameters": baseline_params,
        "comparison_strategy_parameters_sha256": baseline_params_sha,
        "forward": {
            "eligible": True,
            "heldout_evaluated": True,
            "retuned_on_heldout": False,
            "start_ms": forward_contract["window_start_ms"],
            "end_ms": forward_contract["window_end_ms"],
            "economic_valuation_status": "MEASURED_OR_NO_SETTLEMENT",
            "funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"},
            "paper_read_only": True,
            "real_execution": False,
            "active_days": 3,
            "daily_mean_net_pnl_usd": 1.0,
            "daily_mean_net_pnl_usd_exact_decimal": "1.0",
            "calendar_day_statistics": {
                "status": "MEASURABLE",
                "calendar_day_count": len(day_starts),
                "calendar_day_starts_ms": day_starts,
                "calendar_day_net_pnl_usd_exact_decimal": ["1.0", "1.0", "1.0"],
            },
        },
    }
    paired = local_lab._paired_daily_comparison_receipt(current_baseline, payload, root=tmp_path)
    assert paired["status"] == "PAIRED_HELDOUT"
    assert paired["segment"] == "forward"
    assert paired["promotion_eligible"] is False
    assert paired["promotion_block_reason"] == "PAPER_FORWARD_SETTLED_PNL_NOT_BOUND_TO_RECEIPT"

    recorded = local_lab.record_frozen_candidate(tmp_path, "run-live-1", payload, current_baseline)
    assert recorded["lifecycle_status"] == "CANDIDATE_FROZEN"
    assert recorded["classification"] != "ECONOMICALLY_PROVEN_IMPROVEMENT"
    assert recorded["economically_proven"] is False
    assert recorded["proof_block_reason"] == "PAPER_FORWARD_SETTLED_PNL_NOT_BOUND_TO_RECEIPT"

    current_champion = (
        tmp_path / "runtime" / "codex_research" / "copy_vault_improvements" / "CURRENT_CHAMPION.json"
    )
    assert not current_champion.exists()
    assert not tmp_path.joinpath(*CHEMIN_CHAMPION_DEPLOYE).exists()


def test_fusion_adapter_emits_authoritative_direct_live_paper_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    frozen_at_ms = now_ms - 60_000
    obs_ts = now_ms - 2_000
    votes = (
        LeaderVote(wallet="0xaaa", coin="BTC", side="LONG", score=1.0, observed_at_ms=obs_ts - 500),
        LeaderVote(wallet="0xbbb", coin="BTC", side="LONG", score=1.0, observed_at_ms=obs_ts - 200),
    )

    # The stub proves that the decision carries the requested policy; production must not infer it.
    monkeypatch.setattr(
        "hl_observer.paper_trading.fusion_paper_engine_adapter.run_copy_votes_through_paper_engine",
        lambda *args, **kwargs: _fake_paper_summary(attribution={
            "candidate_id": "cand-adapter-1", "parameters_sha256":  _sha("p1"),
            "engine_source_sha256": _sha("e1"), "campaign_config_sha256": _sha("c1"),
            "selection_digest": _sha("s1"), "source_asset_inventory_sha256": _sha("i1"),
            "source_catalog_sha256": _sha("k1"),
        }),
    )

    summary, receipt = run_copy_votes_and_emit_forward_receipt(
        votes,
        root=tmp_path,
        candidate_id="cand-adapter-1",
        parameters_sha256=_sha("p1"),
        engine_source_sha256=_sha("e1"),
        campaign_config_sha256=_sha("c1"),
        selection_digest=_sha("s1"),
        source_asset_inventory_sha256=_sha("i1"),
        source_catalog_sha256=_sha("k1"),
        frozen_at_ms=frozen_at_ms,
        market_price=95000.0,
        observed_at_ms=obs_ts,
        now_ms=now_ms,
    )
    assert summary.paper_only is True
    assert summary.real_execution is False
    assert receipt["observation_mode"] == "DIRECT_LIVE_PAPER"
    assert receipt["source"] == "COLLECTOR_FORWARD_PAPER"
    assert tmp_path.joinpath(*LIVE_FORWARD_LEDGER_RELPATH).exists()


def test_self_attested_receipt_not_in_ledger_is_rejected(tmp_path: Path) -> None:
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    engine_sha = local_lab._campaign_engine_source_sha256(local_lab._load_pipeline())
    params = {"min_consensus_wallets": 3}
    params_sha = _sha("params")
    config_sha = _sha("cfg")
    selection_digest = _sha("sel")
    inventory_sha = _sha("inv")
    catalog_sha = _sha("cat")

    forged_body = {
        "schema_version": "hypersmart.copy_vault_live_forward_receipt.v1",
        "status": "PROVEN",
        "source": "COLLECTOR_FORWARD_PAPER",
        "observation_mode": "DIRECT_LIVE_PAPER",
        "observed_live": True,
        "paper_read_only": True,
        "real_execution": False,
        "candidate_id": "cand-forged",
        "frozen_at_ms": now_ms - 30_000,
        "first_observed_at_ms": now_ms - 10_000,
        "last_observed_at_ms": now_ms - 5_000,
        "observation_count": 3,
        "expires_at_ms": now_ms + 3600_000,
        "paper_ledger_evidence_sha256": _sha("fake-paper"),
        "paper_decision_count": 1,
        "paper_accepted_count": 1,
        "parameters_sha256": params_sha,
        "selection_digest": selection_digest,
        "source_asset_inventory_sha256": inventory_sha,
        "source_catalog_sha256": catalog_sha,
        "engine_source_sha256": engine_sha,
        "campaign_config_sha256": config_sha,
    }
    forged_receipt = {
        **forged_body,
        "receipt_sha256": hashlib.sha256(
            json.dumps(forged_body, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
    }
    payload = _proven_candidate_payload(
        candidate_id="cand-forged",
        params=params,
        params_sha=params_sha,
        engine_sha=engine_sha,
        config_sha=config_sha,
        selection_digest=selection_digest,
        inventory_sha=inventory_sha,
        catalog_sha=catalog_sha,
        receipt=forged_receipt,
    )

    assert verify_direct_live_paper_receipt(payload, root=tmp_path, now_ms=now_ms) is False
    recorded = local_lab.record_frozen_candidate(tmp_path, "run-forged", payload, {"forward": {"eligible": True, "heldout_evaluated": True, "active_days": 3, "daily_mean_net_pnl_usd": 1.0, "daily_mean_net_pnl_usd_exact_decimal": "1.0"}})
    assert recorded["lifecycle_status"] == "CANDIDATE_FROZEN"
    assert recorded["economically_proven"] is False
    assert recorded["proof_block_reason"] == "NO_AUTHENTICATED_LIVE_FORWARD_PAPER_RECEIPT"


def test_tampered_ledger_expired_and_pre_freeze_rejected(tmp_path: Path) -> None:
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    engine_sha = local_lab._campaign_engine_source_sha256(local_lab._load_pipeline())
    params = {"min_consensus_wallets": 2}
    params_sha = local_lab.parameter_hash(params)
    config_sha = _sha("c-sec")
    selection_digest = _sha("s-sec")
    inventory_sha = _sha("i-sec")
    catalog_sha = _sha("k-sec")

    # Pre-freeze observation refused at emission
    with pytest.raises(ValueError, match="LIVE_FORWARD_OBSERVATION_NOT_POST_FREEZE"):
        emit_direct_live_paper_receipt(
            tmp_path,
            candidate_id="cand-pre",
            parameters_sha256=params_sha,
            engine_source_sha256=engine_sha,
            campaign_config_sha256=config_sha,
            selection_digest=selection_digest,
            source_asset_inventory_sha256=inventory_sha,
            source_catalog_sha256=catalog_sha,
            frozen_at_ms=now_ms - 10_000,
            paper_summary=_fake_paper_summary(),
            observation_timestamps_ms=[now_ms - 10_000],
            now_ms=now_ms,
        )

    # Future-dated observation refused at emission
    with pytest.raises(ValueError, match="LIVE_FORWARD_OBSERVATION_FUTURE_DATED"):
        emit_direct_live_paper_receipt(
            tmp_path,
            candidate_id="cand-fut",
            parameters_sha256=params_sha,
            engine_source_sha256=engine_sha,
            campaign_config_sha256=config_sha,
            selection_digest=selection_digest,
            source_asset_inventory_sha256=inventory_sha,
            source_catalog_sha256=catalog_sha,
            frozen_at_ms=now_ms - 10_000,
            paper_summary=_fake_paper_summary(),
            observation_timestamps_ms=[now_ms + 5_000],
            now_ms=now_ms,
        )

    # Real execution refused at emission
    with pytest.raises(ValueError, match="LIVE_FORWARD_REAL_EXECUTION_FORBIDDEN"):
        emit_direct_live_paper_receipt(
            tmp_path,
            candidate_id="cand-real",
            parameters_sha256=params_sha,
            engine_source_sha256=engine_sha,
            campaign_config_sha256=config_sha,
            selection_digest=selection_digest,
            source_asset_inventory_sha256=inventory_sha,
            source_catalog_sha256=catalog_sha,
            frozen_at_ms=now_ms - 10_000,
            paper_summary=_fake_paper_summary(real_execution=True),
            observation_timestamps_ms=[now_ms - 1_000],
            now_ms=now_ms,
        )

    # Valid emission, then check expiration & ledger tampering
    receipt = emit_direct_live_paper_receipt(
        tmp_path,
        candidate_id="cand-exp",
        parameters_sha256=params_sha,
        engine_source_sha256=engine_sha,
        campaign_config_sha256=config_sha,
        selection_digest=selection_digest,
        source_asset_inventory_sha256=inventory_sha,
        source_catalog_sha256=catalog_sha,
        frozen_at_ms=now_ms - 20_000,
        paper_summary=_fake_paper_summary(attribution={
            "candidate_id": "cand-exp", "parameters_sha256": params_sha,
            "engine_source_sha256": engine_sha, "campaign_config_sha256": config_sha,
            "selection_digest": selection_digest, "source_asset_inventory_sha256": inventory_sha,
            "source_catalog_sha256": catalog_sha,
        }),
        observation_timestamps_ms=[now_ms - 5_000],
        ttl_ms=10_000,
        now_ms=now_ms,
    )
    payload = _proven_candidate_payload(
        candidate_id="cand-exp",
        params=params,
        params_sha=params_sha,
        engine_sha=engine_sha,
        config_sha=config_sha,
        selection_digest=selection_digest,
        inventory_sha=inventory_sha,
        catalog_sha=catalog_sha,
        receipt=receipt,
    )

    assert verify_direct_live_paper_receipt(payload, root=tmp_path, now_ms=now_ms + 1_000) is True
    # Expired at now_ms + 10_000
    assert verify_direct_live_paper_receipt(payload, root=tmp_path, now_ms=now_ms + 10_000) is False

    # Tamper ledger on disk -> verification fails closed
    ledger_path = tmp_path.joinpath(*LIVE_FORWARD_LEDGER_RELPATH)
    tampered_line = ledger_path.read_text(encoding="utf-8").replace("cand-exp", "cand-tampered")
    ledger_path.write_text(tampered_line, encoding="utf-8")
    assert verify_direct_live_paper_receipt(payload, root=tmp_path, now_ms=now_ms + 1_000) is False


def test_fusion_runtime_does_not_certify_an_unbound_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hl_observer.backtesting.copy_vault_live_forward_receipt import (
        load_active_forward_candidate_binding,
        write_active_forward_candidate_binding,
    )
    from hl_observer.strategies.fusion_runtime import FusionRuntimeInput, PriceEvent, run_fusion_strategy_runtime

    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    frozen_at_ms = now_ms - 60_000
    obs_ts = now_ms - 2_000
    engine_sha = local_lab._campaign_engine_source_sha256(local_lab._load_pipeline())

    write_active_forward_candidate_binding(
        tmp_path,
        candidate_id="cand-runtime-1",
        parameters_sha256=_sha("p-rt"),
        engine_source_sha256=engine_sha,
        campaign_config_sha256=_sha("c-rt"),
        selection_digest=_sha("s-rt"),
        source_asset_inventory_sha256=_sha("i-rt"),
        source_catalog_sha256=_sha("k-rt"),
        frozen_at_ms=frozen_at_ms,
    )
    assert load_active_forward_candidate_binding(tmp_path) is not None

    monkeypatch.setattr(
        "hl_observer.strategies.fusion_runtime.run_copy_votes_through_paper_engine",
        lambda *args, **kwargs: _fake_paper_summary(),
    )

    votes = (
        LeaderVote(wallet="0xaaa", coin="BTC", side="LONG", score=1.0, observed_at_ms=obs_ts),
        LeaderVote(wallet="0xbbb", coin="BTC", side="LONG", score=1.0, observed_at_ms=obs_ts),
    )
    prices = (
        PriceEvent(source="hyperliquid", coin="BTC", bid=95000.0, ask=95002.0, event_time_ms=obs_ts),
    )

    res = run_fusion_strategy_runtime(
        FusionRuntimeInput(
            session_id="live-forward-session-1",
            leader_votes=votes,
            price_events=prices,
            funding_rows=(),
            triangular_edges=(),
            evaluation_time_ms=now_ms,
            forward_receipt_root=tmp_path,
        )
    )
    assert res.forward_observation_receipt is None
    assert not tmp_path.joinpath(*LIVE_FORWARD_LEDGER_RELPATH).exists()

    # Pre-freeze observation must fail closed without crashing the runtime
    pre_ts = frozen_at_ms - 1_000
    res_pre = run_fusion_strategy_runtime(
        FusionRuntimeInput(
            session_id="live-forward-session-pre",
            leader_votes=(
                LeaderVote(wallet="0xaaa", coin="BTC", side="LONG", score=1.0, observed_at_ms=pre_ts),
            ),
            price_events=(
                PriceEvent(source="hyperliquid", coin="BTC", bid=95000.0, ask=95002.0, event_time_ms=pre_ts),
            ),
            funding_rows=(),
            triangular_edges=(),
            evaluation_time_ms=now_ms,
            forward_receipt_root=tmp_path,
        )
    )
    assert res_pre.forward_observation_receipt is None


def test_frozen_candidate_never_dispatches_generic_paper_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hl_observer.strategies import fusion_runtime as runtime

    def unexpected(*_args, **_kwargs):
        raise AssertionError("generic consensus fallback used a frozen candidate")

    monkeypatch.setattr(runtime, "run_copy_votes_through_paper_engine", unexpected)
    monkeypatch.setattr(runtime, "run_distilled_opportunities_through_paper_engine", unexpected)
    monkeypatch.setattr(runtime, "_journaliser_fills_leaders", lambda *_args: None)
    close_calls = []
    monkeypatch.setattr(
        runtime, "_build_consensus_close_order",
        lambda positions, **_kwargs: close_calls.append(positions),
    )
    manifest = tmp_path / "runtime" / "paper_forward" / "ACTIVE_CANDIDATE_BINDING.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{", encoding="utf-8")
    for root, binding in ((tmp_path, None), (None, {})):
        payload = runtime.FusionRuntimeInput(
            session_id="frozen-candidate", leader_votes=(), price_events=(),
            funding_rows=(), triangular_edges=(),
            open_positions=({"coin": "BTC"},),
            forward_receipt_root=root, forward_candidate_binding=binding,
        )
        result = runtime.run_fusion_strategy_runtime(payload)
        assert not result.paper_engine.decisions
        assert not result.paper_orders
        assert result.forward_observation_receipt is None
        assert "COPY_VAULT_FROZEN_V21_ENGINE_UNAVAILABLE" in result.no_trade_reasons
    assert close_calls == [({"coin": "BTC"},), ({"coin": "BTC"},)]
