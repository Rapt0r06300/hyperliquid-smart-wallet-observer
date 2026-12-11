from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from hl_observer.backtesting import copy_vault_local_lab as local_lab
from hl_observer.backtesting.copy_vault_local_lab import (
    PAPER_CAPITAL_USD,
    _campaign_search_config,
    _campaign_trial_chain,
    _checkpoint_resume_state,
    _historical_train_proxy,
    _signal_coverage,
    _train_active_day_mean,
    _trial_with_receipt_chain,
    load_improvement_history,
    materialize_safe_workspace,
    record_frozen_candidate,
    run_historical_trade_replay,
)
from hl_observer.backtesting.copy_vault_v21_frozen import NO_PROFIT_CEILING_USD


def test_local_search_has_no_active_daily_profit_ceiling() -> None:
    assert dict(local_lab._PARAMETER_DOMAINS)["daily_profit_lock_usd"] == (
        NO_PROFIT_CEILING_USD,
    )


def test_chargeurs_de_signaux_lisent_les_rubans_materialises_et_excluent_local(tmp_path: Path) -> None:
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    (data / "copy_vault_active_asset_ctx_tape.jsonl").write_text(
        json.dumps({"coin": "ETH", "received_at_ms": 2000,
                    "context": {"markPx": "101", "oraclePx": "100"}}) + "\n",
        encoding="utf-8",
    )
    (data / "vault_fills_live.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in (
            {"vault": "0xSAFE", "ts_ms": 1000, "received_at_ms": 1500,
             "isSnapshot": False, "source": "LIVE_POLL", "closed_pnl": 2.5,
             "source_quality_status": "SAFE", "source_manifest_verified": True},
            {"vault": "0xLOCAL", "ts_ms": 1100, "received_at_ms": 1150,
             "isSnapshot": False, "source": "LIVE_POLL", "closed_pnl": 1000,
             "provenance_tier": "LOCAL"},
            {"vault": "0xUNVERIFIED", "ts_ms": 1200, "received_at_ms": 1250,
             "isSnapshot": False, "source": "LIVE_POLL", "closed_pnl": 1000,
             "source_quality_status": "SAFE", "source_manifest_verified": False},
            {"vault": "0xBACKFILL", "ts_ms": 1200, "received_at_ms": 1250,
             "isSnapshot": False, "source": "REST_BACKFILL", "closed_pnl": 1000,
             "source_quality_status": "SAFE", "source_manifest_verified": True},
        )), encoding="utf-8",
    )
    assert local_lab._charger_asset_ctx_safe(tmp_path) == [
        {"coin": "ETH", "ts_ms": 2000, "mark": 101.0, "oracle": 100.0}
    ]
    assert local_lab._charger_leader_fills_safe(tmp_path) == [
        {"vault": "0xSAFE", "ts_ms": 1500, "closed_pnl": 2.5}
    ]
    from hl_observer.backtesting.leader_quality_signal import build_leader_quality_index, leader_prior_pnl_at
    index = build_leader_quality_index(local_lab._charger_leader_fills_safe(tmp_path))
    assert leader_prior_pnl_at(index, "0xSAFE", 1499) is None
    # Equal receive-time is not enough to prove the leader fill preceded the signal.
    assert leader_prior_pnl_at(index, "0xSAFE", 1500) is None
    assert leader_prior_pnl_at(index, "0xSAFE", 1501) == 2.5


def test_train_active_day_mean_uses_exact_daily_pnl_values() -> None:
    train = {
        "active_day_mean_net_pnl_usd": 999.0,
        "statistics": {
            "distinct_days": 2,
            "daily_net_pnl_usd_exact_decimal": ["0.3", "0.6"],
        },
    }

    assert _train_active_day_mean(train) == Decimal("0.45")


def test_search_daily_scores_require_complete_exact_decimal_values() -> None:
    assert local_lab._daily_exact_values({
        "distinct_days": 2,
        "daily_net_pnl_usd": [0.1, 0.2],
    }) is None
    assert local_lab._daily_exact_values({
        "distinct_days": 2,
        "daily_net_pnl_usd_exact_decimal": ["0.1"],
    }) is None
    assert local_lab._daily_exact_values({
        "distinct_days": 2,
        "daily_net_pnl_usd_exact_decimal": ["0.1", "not-a-number"],
    }) is None
    assert local_lab._daily_exact_values({
        "distinct_days": 2,
        "daily_net_pnl_usd_exact_decimal": ["0.1", "0.2"],
    }) == ["0.1", "0.2"]


@pytest.mark.parametrize(
    ("exact_values", "distinct_days"),
    [(["0.3"], 2), (["invalid", "0.4"], 2), ([], 0), ("0.3", 1)],
)
def test_train_active_day_mean_rejects_malformed_exact_pnl_instead_of_falling_back(
    exact_values: object, distinct_days: int,
) -> None:
    train = {
        "active_day_mean_net_pnl_usd": 999.0,
        "statistics": {
            "distinct_days": distinct_days,
            "daily_net_pnl_usd_exact_decimal": exact_values,
        },
    }

    assert _train_active_day_mean(train) is None


def _bind_fixture_safe_asset(manifest: dict) -> dict:
    assets = [{
        "dataset_id": "fixture-safe-l2",
        "family": "copy_vault_l2",
        "release_tag": "fixture-release",
        "release_asset": "fixture-l2.jsonl.gz",
        "manifest_path": "catalog/manifests/fixture-safe-l2.json",
        "bytes": 1,
        "sha256": "c" * 64,
    }]
    manifest.update({
        "verified_source_assets": assets,
        "source_asset_inventory_count": len(assets),
        "source_asset_inventory_sha256": local_lab._source_asset_inventory_sha256(assets),
        "source_asset_inventory_complete": True,
    })
    manifest["selection_digest"] = local_lab._source_selection_digest(
        manifest["source_index_sha256"], assets,
    )
    return manifest


def test_campaign_trial_receipt_chain_detects_rewrite_and_reconciles_legacy_prefix() -> None:
    legacy = {
        "schema": "hypersmart.copy_vault_local_trial.v1",
        "selection_digest": "a" * 64,
        "sequence_index": 1,
        "trial_number": 1,
        "parameter_signature": "b" * 64,
        "parameters": {"stop_loss_bps": 40},
        "paper_read_only": True,
        "real_execution": False,
    }
    first_chain, prefixes = _campaign_trial_chain([legacy])
    assert first_chain == prefixes[0]

    second = _trial_with_receipt_chain({
        **legacy,
        "schema": "hypersmart.copy_vault_local_trial.v2",
        "sequence_index": 2,
        "trial_number": 2,
        "parameters": {"stop_loss_bps": 60},
        "parameter_signature": "c" * 64,
        "engine_source_sha256": "d" * 64,
        "campaign_config_sha256": "e" * 64,
    }, first_chain)
    final_chain, all_prefixes = _campaign_trial_chain([legacy, second])

    assert all_prefixes[0] == first_chain
    assert all_prefixes[1] == final_chain == second["trial_receipt_sha256"]
    tampered = [{**legacy}, {**second, "trial_number": 99}]
    with pytest.raises(ValueError, match="receipt chain"):
        _campaign_trial_chain(tampered)


def test_campaign_checkpoint_reconciles_durable_trials_and_invalidates_changed_config() -> None:
    selection = "a" * 64
    config, config_digest = _campaign_search_config(
        {"train_start_ms": 1, "train_end_ms": 2, "oos_start_ms": 3}
    )
    assert config["proposal_method"] == "HALTON_PLAUSIBILITY_ORDERED_V2"
    assert config["proposal_seed"] == 0

    rows = []
    chain = "0" * 64
    attempts = []
    attempt_chain = "0" * 64
    for index in range(1, 3):
        parameters = {"stop_loss_bps": index * 20}
        attempt = local_lab._attempt_with_receipt_chain({
            "schema": "hypersmart.copy_vault_local_attempt.v1",
            "selection_digest": selection,
            "source_catalog_sha256": "b" * 64,
            "source_asset_inventory_sha256": "c" * 64,
            "engine_source_sha256": "f" * 64,
            "campaign_config_sha256": config_digest,
            "proposal_method": "HALTON_PLAUSIBILITY_ORDERED_V2",
            "proposal_seed": 0,
            "temporal_windows": {"train_start_ms": 1},
            "sequence_index": index,
            "trial_number": index,
            "parameter_signature": str(index) * 64,
            "parameters": parameters,
            "paper_read_only": True,
            "real_execution": False,
        }, attempt_chain)
        attempt_chain = attempt["attempt_receipt_sha256"]
        attempts.append(attempt)
        row = {
            "schema": "hypersmart.copy_vault_local_trial.v2",
            "selection_digest": selection,
            "attempt_receipt_sha256": attempt["attempt_receipt_sha256"],
            "sequence_index": index,
            "trial_number": index,
            "parameter_signature": str(index) * 64,
            "parameters": parameters,
            "engine_source_sha256": "f" * 64,
            "campaign_config_sha256": config_digest,
            "paper_read_only": True,
            "real_execution": False,
        }
        row = _trial_with_receipt_chain(row, chain)
        chain = row["trial_receipt_sha256"]
        rows.append(row)

    checkpoint = {
        "schema": "hypersmart.copy_vault_search_checkpoint.v2",
        "selection_digest": selection,
        "source_catalog_sha256": "b" * 64,
        "source_asset_inventory_sha256": "c" * 64,
        "engine_source_sha256": "f" * 64,
        "campaign_config_sha256": "0" * 64,
        "campaign_trials": 1,
        "campaign_attempts": 1,
        "attempt_receipt_count": 1,
        "next_sequence_index": 2,
        "trial_receipt_chain_sha256": rows[0]["trial_receipt_sha256"],
        "attempt_receipt_chain_sha256": attempts[0]["attempt_receipt_sha256"],
    }
    state = _checkpoint_resume_state(
        checkpoint,
        rows,
        attempts=attempts,
        selection_digest=selection,
        source_catalog_sha256="b" * 64,
        source_asset_inventory_sha256="c" * 64,
        engine_source_sha256="f" * 64,
        campaign_config_sha256=config_digest,
    )

    assert state["campaign_trials"] == 2
    assert state["next_sequence_index"] == 3
    assert state["ledger_reconciled"] is True
    assert state["engine_changed"] is False
    assert state["config_changed"] is True

    checkpoint["campaign_trials"] = 3
    with pytest.raises(ValueError, match="checkpoint is ahead"):
        _checkpoint_resume_state(
            checkpoint,
            rows,
            attempts=attempts,
            selection_digest=selection,
            source_catalog_sha256="b" * 64,
            source_asset_inventory_sha256="c" * 64,
            engine_source_sha256="f" * 64,
            campaign_config_sha256=config_digest,
        )


def test_local_campaign_resume_preserves_reserved_attempt_without_reusing_candidate_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Fixture volontairement minuscule (un signal par jour) : ce test porte sur la reprise de
    # campagne, pas sur la densité des données, vérifiée dans test_copy_vault_signal_alignment.
    monkeypatch.setattr("hl_observer.backtesting.copy_vault_signal_alignment.MIN_SIGNALS_PER_DAY", 1)
    # ... ni sur l'exécutabilité des carnets factices (test_copy_vault_train_executability).
    monkeypatch.setattr(local_lab, "sonder_train", lambda *_a, **_k: {"executable": True, "raison": None})
    repository_root = tmp_path / "repo"
    workspace = tmp_path / "workspace"
    data_dir = workspace / "runtime" / "data"
    data_dir.mkdir(parents=True)
    tape_manifest = {}
    for name in local_lab._MATERIALIZED_TAPE_NAMES:
        payload = b"{}\n"
        (data_dir / name).write_bytes(payload)
        tape_manifest[name] = {
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    manifest = _bind_fixture_safe_asset({
        "paper_read_only": True,
        "real_execution": False,
        "source_index_sha256": "b" * 64,
        "status": "READY",
        "safe_catalog_status": "SAFE_COMPLETE",
        "replay_inputs_available": True,
        "unique_fills": 10,
        "unique_books": 10,
        "data_complete": True,
        "materialized_tapes": tape_manifest,
    })
    (workspace / "SAFE_INPUT_MANIFEST.json").write_text(
        json.dumps(manifest), encoding="utf-8",
    )
    signal_times = [
        (10 + day) * 86_400_000 + 60_000 for day in range(10)
    ]
    metaorders = [
        {"signal_ts_ms": timestamp, "action": "ADD", "coin": "BTC"}
        for timestamp in signal_times
    ]
    books = {
        # 10/12/2026 : un carnet compte à son heure de RÉCEPTION (contrat d'alignement du 10/12, 17:52)
        "BTC": [{"ts_ms": timestamp - 1_000, "received_at_ms": timestamp - 1_000} for timestamp in signal_times]
    }

    class Pipeline:
        @staticmethod
        def charger_entrees_alpha_notional_fixe_avec_audit(_workspace, **_kw):
            return [], {
                "live_fill_rows": 10,
                "causal_live_fill_rows": 10,
                "historical_fill_rows": 0,
            }

    monkeypatch.setattr(local_lab, "_load_pipeline", lambda: Pipeline())
    monkeypatch.setattr(
        local_lab.cv, "cluster_metaorders", lambda _entries: (metaorders, {})
    )
    monkeypatch.setattr(
        local_lab.cv, "load_observed_books", lambda *_args, **_kwargs: (books, {})
    )
    from hl_observer.backtesting import copy_vault_labo_deux_phases as labo_two_phases

    complete_days = [day * 86_400_000 for day in range(10, 20)]
    monkeypatch.setattr(
        labo_two_phases,
        "entrees_de_phase_2",
        lambda *_args, **_kwargs: (
            metaorders, books,
            {"complete_utc_day_starts_ms": complete_days,
             "calendar_coverage_status": "PROVEN_FROM_VERIFIED_PHASE1_MANIFESTS"},
        ),
    )
    ledger = repository_root / "runtime" / "codex_research" / "HYPOTHESIS_LEDGER.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("", encoding="utf-8")
    freeze_path = (
        repository_root / "runtime" / "codex_research"
        / "COPY_V21_PHYSICAL_FREEZE.json"
    )
    freeze_path.parent.mkdir(parents=True, exist_ok=True)
    freeze_path.write_text(json.dumps({"freeze": {"parameters": {
        "core_notional_usd": 50,
        "probe_notional_usd": 10,
        "daily_profit_lock_usd": 5,
    }}}), encoding="utf-8")

    calls = {"count": 0, "interrupt_trial_once": True}
    evaluated_segments = []
    evaluated_input_counts = []
    evaluated_complete_days = []

    def evaluate(
        _metaorders, _books, _freeze, *, segment,
        complete_utc_day_starts_ms=None, **_kwargs,
    ):
        evaluated_segments.append(segment)
        evaluated_input_counts.append(len(_metaorders))
        evaluated_complete_days.append(complete_utc_day_starts_ms)
        calls["count"] += 1
        if calls["count"] == 2 and calls["interrupt_trial_once"]:
            raise KeyboardInterrupt
        pnl_mean = {4: 1.0, 5: 1.5, 6: 0.5}.get(calls["count"], 0.0)
        return {
            "eligible": False,
            "reasons": ["fixture only"],
            "candidate_count": 0,
            "daily_mean_net_pnl_usd": pnl_mean,
            "active_day_mean_net_pnl_usd": pnl_mean,
            "calendar_day_statistics": {
                "status": "UNMEASURABLE",
                "reason": "CALENDAR_PNL_UNMEASURABLE",
                "calendar_day_count": 10,
                "zero_trade_days": 2,
                "daily_rows": [{"day": index} for index in range(10)],
            },
            "funding_receipt": {
                "status": "UNMEASURABLE",
                "reason": "FUNDING_PNL_UNMEASURABLE",
                "trade_count": 10,
                "settlement_crossing_count": 3,
                "settlement_interval_hours": 1,
                "economic_proof_allowed": False,
                "trade_receipts": [{"large_payload": "must not be copied"}],
            },
            "placebo_funding_receipt": {
                "status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
                "reason": None,
                "trade_count": 10,
                "settlement_crossing_count": 0,
                "settlement_interval_hours": 1,
                "economic_proof_allowed": False,
                "trade_receipts": [{"large_payload": "must not be copied"}],
            },
            "statistics": {
                "sample_count": 1,
                "distinct_days": 1,
                "daily_net_pnl_usd": [pnl_mean],
                "daily_net_pnl_usd_exact_decimal": [str(pnl_mean)],
            },
        }

    monkeypatch.setattr(local_lab, "evaluate_frozen_v21_segment", evaluate)

    interrupted = local_lab.run_local_campaign(
        workspace, repository_root=repository_root, max_trials=1,
        corpus_prepare=tmp_path / "prepared",
    )
    assert interrupted["status"] == "INTERRUPTED"
    assert evaluated_complete_days[:2] == [complete_days, complete_days]
    campaign_root = (
        repository_root / "runtime" / "codex_research"
        / "copy_vault_continuous_lab" / manifest["selection_digest"]
    )
    attempts_path = campaign_root / "ATTEMPTS.jsonl"
    checkpoint_path = campaign_root / "CHECKPOINT.json"
    attempts_after_interrupt = local_lab._load_campaign_attempts(
        attempts_path, manifest["selection_digest"]
    )
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert len(attempts_after_interrupt) == 1
    assert checkpoint["campaign_trials"] == 0
    assert checkpoint["campaign_attempts"] == 1
    assert checkpoint["next_sequence_index"] == 2

    calls["interrupt_trial_once"] = False
    updates = []

    def stop_continuous_search_after_three_trials(update):
        updates.append(update)
        if len(updates) == 3:
            raise KeyboardInterrupt

    resumed = local_lab.run_local_campaign(
        workspace,
        repository_root=repository_root,
        continuous=True,
        corpus_prepare=tmp_path / "prepared",
        on_update=stop_continuous_search_after_three_trials,
    )
    assert resumed["status"] == "INTERRUPTED"
    assert resumed["candidates_tested"] == 3
    assert resumed["campaign_attempts"] == 4
    assert resumed["freeze_created"] is False
    assert [update["campaign_attempts"] for update in updates] == [2, 3, 4]
    assert all(update["last_attempt_receipt_sha256"] for update in updates)
    trials = local_lab._load_campaign_trials(
        campaign_root / "TRIALS.jsonl", manifest["selection_digest"]
    )
    attempts = local_lab._load_campaign_attempts(
        attempts_path, manifest["selection_digest"]
    )
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert len(trials) == 3
    assert len(attempts) == 4
    assert all(
        row["calendar_coverage_status"] == "PROVEN_FROM_VERIFIED_PHASE1_MANIFESTS"
        and row["complete_utc_day_count"] == len(complete_days)
        and row["calendar_coverage"]["complete_utc_days_sha256"]
        for row in trials
    )
    assert all(row["calendar_pnl_summary"] == {
        "status": "UNMEASURABLE",
        "reason": "CALENDAR_PNL_UNMEASURABLE",
        "calendar_day_count": 10,
        "zero_trade_days": 2,
    } for row in trials)
    assert all(row["funding_receipt_summary"] == {
        "ambiguous_boundary_trade_count": None,
        "status": "UNMEASURABLE",
        "reason": "FUNDING_PNL_UNMEASURABLE",
        "trade_count": 10,
        "settlement_crossing_count": 3,
        "settlement_interval_hours": 1,
        "expected_settlement_count": None,
        "observed_settlement_count": None,
        "settlement_valuation_basis": None,
        "settlement_oracle_bound": None,
        "economic_proof_allowed": False,
    } for row in trials)
    assert all(row["placebo_funding_receipt_summary"] == {
        "ambiguous_boundary_trade_count": None,
        "status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
        "reason": None,
        "trade_count": 10,
        "settlement_crossing_count": 0,
        "settlement_interval_hours": 1,
        "expected_settlement_count": None,
        "observed_settlement_count": None,
        "settlement_valuation_basis": None,
        "settlement_oracle_bound": None,
        "economic_proof_allowed": False,
    } for row in trials)
    assert checkpoint["calendar_coverage"]["complete_utc_day_count"] == len(complete_days)
    assert resumed["freeze_created"] is False
    assert resumed["pnl_uplift_freeze_count"] == 3
    assert all(days == complete_days for days in evaluated_complete_days)
    # DES PROPRIETES, pas des valeurs figees. `_candidate_parameters` saute les combinaisons dont
    # `core + probe` depasse le capital : sur 350 USD les 144 paires etaient finançables et les
    # index retenus etaient 2, 3, 4 ; sur 100 USD la recherche en saute et retient 3, 5, 9. Figer
    # la liste revenait a tester la suite de Halton, pas la reprise -- que ce test vise.
    index_essais = [row["sequence_index"] for row in trials]
    index_tentatives = [row["sequence_index"] for row in attempts]
    assert index_essais == sorted(set(index_essais)), "jamais reutilise, toujours croissant"
    assert index_tentatives == sorted(set(index_tentatives))
    assert set(index_essais) <= set(index_tentatives), "un essai vient toujours d'une tentative"
    assert index_tentatives[0] == 1, "la reprise repart de la premiere tentative reservee"
    assert [row["trial_number"] for row in trials] == [2, 3, 4], (
        "les NUMEROS d'essai restent consecutifs : ils comptent les essais, pas les tirages")
    assert [
        row["attempt_receipt_sha256"] for row in trials
    ] == [row["attempt_receipt_sha256"] for row in attempts[1:]]
    assert all(
        row["source_catalog_sha256"] == manifest["source_index_sha256"]
        and row["source_asset_inventory_sha256"]
        == manifest["source_asset_inventory_sha256"]
        and len(row["engine_source_sha256"]) == 64
        and len(row["campaign_config_sha256"]) == 64
        and row["proposal_method"] == "HALTON_PLAUSIBILITY_ORDERED_V2"
        and row["proposal_seed"] == 0
        and row["temporal_windows"]["train_start_ms"]
        < row["temporal_windows"]["train_end_ms"]
        for row in attempts
    )
    assert all(
        trial["source_catalog_sha256"] == attempt["source_catalog_sha256"]
        and trial["source_asset_inventory_sha256"]
        == attempt["source_asset_inventory_sha256"]
        and trial["engine_source_sha256"] == attempt["engine_source_sha256"]
        and trial["campaign_config_sha256"] == attempt["campaign_config_sha256"]
        and trial["proposal_seed"] == attempt["proposal_seed"]
        and trial["temporal_windows"] == attempt["temporal_windows"]
        for trial, attempt in zip(trials, attempts[1:], strict=True)
    )
    # Diagnostic #8 (exploratoire) : present sur chaque essai, SANS toucher le
    # verdict officiel, qui reste indexe sur le Bonferroni conservateur (tous
    # les essais comptes : bonferroni_trial_count == numero d'essai global).
    for trial in trials:
        assert isinstance(trial["scoreable_candidate"], bool)
        assert isinstance(trial["campaign_scoreable_count"], int)
        assert trial["campaign_scoreable_count"] >= 0
        assert (
            trial["exploratory_scoreable_only_family"]
            == "CETTE_CAMPAGNE_SEULEMENT_PAS_LE_VERDICT"
        )
        assert trial["bonferroni_trial_count"] == trial["trial_number"]
        assert "strict_improvement_over_baseline_and_prior_best" in trial
    assert checkpoint["campaign_trials"] == 3
    assert checkpoint["campaign_attempts"] == 4
    assert [row["new_train_pnl_high"] for row in trials] == [True, True, False]
    assert all(row["train_pnl_improved_vs_baseline"] is True for row in trials)
    assert all(row["frozen_record"]["economically_proven"] is False for row in trials)
    assert [row["frozen_record"]["improvement_usd_per_day"] for row in trials] == [
        None, None, None,
    ]
    assert all(
        row["frozen_record"]["paired_comparison"]["status"] == "UNMEASURABLE"
        for row in trials
    )
    assert [row["daily_mean_exact_decimal"] for row in trials] == ["1.0", "1.5", "0.5"]
    assert [
        row["frozen_record"]["comparison"]["pnl_mean_improvement_over_baseline_exact_decimal"]
        for row in trials
    ] == ["1.0", "1.5", "0.5"]
    assert evaluated_segments and set(evaluated_segments) == {"train"}
    assert evaluated_input_counts
    assert set(evaluated_input_counts) == {len(metaorders)}
    persisted_improvements = load_improvement_history(repository_root)
    assert [row["run_id"] for row in persisted_improvements] == [
        row["frozen_record"]["run_id"] for row in trials
    ]
    assert [row["candidate_daily_net_usd"] for row in persisted_improvements] == [
        None, None, None,
    ]
    assert all(row["economically_proven"] is False for row in persisted_improvements)
    assert not (
        repository_root
        / "runtime/codex_research/copy_vault_improvements/CURRENT_CHAMPION.json"
    ).exists()


def test_market_context_materializer_rechecks_clock_identity_and_read_only_source() -> None:
    now_ms = 2_000
    common = {
        "source_id": "hyperliquid_public_copy_vault_market_ws",
        "instrument": "xyz:TSLA",
        "received_ts_ms": now_ms + 2,
        "local_monotonic_ns": 12,
        "provenance": {
            "access": "read_only", "authenticated": False,
            "transport": "websocket",
        },
    }
    wrappers = [
        (
            "copy_vault_bbo",
            {
                **common, "exchange_ts_ms": now_ms,
                "_raw": {"channel": "bbo", "data": {
                    "coin": "xyz:TSLA", "time": now_ms,
                    "bbo": [{"px": "10", "sz": "2"}, {"px": "11", "sz": "3"}],
                }},
            },
        ),
        (
            "copy_vault_trades",
            {
                **common, "exchange_ts_ms": now_ms,
                "_raw": {"channel": "trades", "data": [{
                    "coin": "xyz:TSLA", "time": now_ms, "px": "10.5", "sz": "1",
                    "side": "B", "hash": "0xt", "tid": 3,
                }]},
            },
        ),
        (
            "copy_vault_active_asset_ctx",
            {
                **common, "exchange_ts_ms": None,
                "provenance": {
                    **common["provenance"],
                    "timestamp_semantics": "receive_observation_time_only",
                },
                "_raw": {"channel": "activeAssetCtx", "data": {
                    "coin": "xyz:TSLA", "ctx": {"markPx": "10.5"},
                }},
            },
        ),
    ]
    audit: Counter[str] = Counter()

    rows = [
        local_lab._market_context_row(wrapper, family=family, audit=audit)
        for family, wrapper in wrappers
    ]

    assert [row["schema_version"] for row in rows if row] == [
        "hypersmart.copy_vault_bbo.v1",
        "hypersmart.copy_vault_market_trade.v1",
        "hypersmart.copy_vault_active_asset_ctx.v1",
    ]
    assert all(row["proof_of_pnl_allowed"] is False for row in rows if row)
    assert rows[1]["coin"] == "xyz:TSLA" and rows[1]["aggressor_side"] == "B"
    assert not audit

    malformed = {
        **wrappers[1][1],
        "_raw": {"channel": "trades", "data": [{
            "coin": "OTHER", "time": now_ms, "px": "10.5", "sz": "1",
            "side": "B", "hash": "0xt", "tid": 3,
        }]},
    }
    assert local_lab._market_context_row(
        malformed, family="copy_vault_trades", audit=audit
    ) is None


def test_accounting_context_tapes_are_causal_but_never_follower_pnl() -> None:
    vault = "0x" + "c" * 40
    common = {
        "instrument": vault,
        "received_ts_ms": 3_002,
        "local_monotonic_ns": 123,
        "provenance": {
            "access": "read_only", "authenticated": False,
            "transport": "websocket", "forward_evidence_allowed": False,
        },
    }
    funding = {
        **common,
        "source_id": "hl_public_account",
        "exchange_ts_ms": 3_000,
        "_raw": {"channel": "userFundings", "data": {
            "user": vault, "isSnapshot": False,
            "fundings": [{
                "time": 3_000, "coin": "kPEPE", "usdc": "-0.2",
                "szi": "3", "fundingRate": "0.0001",
            }],
        }},
    }
    ledger = {
        **common,
        "source_id": "hl_public_account",
        "exchange_ts_ms": 3_001,
        "_raw": {"channel": "userNonFundingLedgerUpdates", "data": {
            "user": vault, "isSnapshot": False,
            "nonFundingLedgerUpdates": [{
                "time": 3_001, "hash": "0xledger",
                "delta": {"type": "deposit", "usdc": 10},
            }],
        }},
    }
    audit: Counter[str] = Counter()

    funding_row = local_lab._accounting_context_row(
        funding, family="copy_vault_funding", audit=audit
    )
    ledger_row = local_lab._accounting_context_row(
        ledger, family="copy_vault_ledger", audit=audit
    )

    assert funding_row is not None and funding_row["coin"] == "kPEPE"
    assert ledger_row is not None and ledger_row["delta_type"] == "deposit"
    assert funding_row["proof_of_pnl_allowed"] is False
    assert ledger_row["forward_evidence_allowed"] is False
    assert not audit

    rest_funding = {
        **common,
        "source_id": "hl_public_account_backfill",
        "exchange_ts_ms": 3_000,
        "provenance": {
            "access": "read_only", "authenticated": False,
            "transport": "https", "historical_only": True,
            "request_type": "userFunding", "forward_evidence_allowed": False,
        },
        "_raw": {"channel": "userFundings", "data": {
            "user": vault, "isSnapshot": False,
            "fundings": [{
                "time": 3_000, "hash": "0xfunding",
                "delta": {
                    "coin": "kPEPE", "usdc": "-0.2", "szi": "3",
                    "fundingRate": "0.0001", "type": "funding",
                },
            }],
        }},
    }
    rest_row = local_lab._accounting_context_row(
        rest_funding, family="copy_vault_funding", audit=audit
    )
    assert rest_row is not None
    assert rest_row["historical_only"] is True
    assert rest_row["hash"] == "0xfunding"
    assert rest_row["usdc"] == -0.2
    assert rest_row["proof_of_pnl_allowed"] is False
    assert not audit


def _write_gzip(path: Path, row: dict) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    payload = path.read_bytes()
    return len(payload), hashlib.sha256(payload).hexdigest()


def _write_current_certificate_index(root: Path) -> None:
    catalog_path = root / "catalog" / "DATA_INDEX.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    safe_rows = [
        row for row in catalog.get("shards", [])
        if str(row.get("family") or "").startswith("copy_vault_")
        and row.get("quality_status") == "SAFE"
    ]
    family_counts = Counter(str(row["family"]) for row in safe_rows)
    family_bytes = Counter()
    for row in safe_rows:
        family_bytes[str(row["family"])] += int(row.get("bytes") or 0)
    counts = dict(sorted(family_counts.items()))
    total_bytes = sum(family_bytes.values())
    safe_family_rows = {
        family: {
            "shards": count,
            "octets": family_bytes[family],
            "tailles_inconnues": 0,
        }
        for family, count in counts.items()
    }
    safe_cloud = {
        "present": True,
        "catalogue_statut": "PARTITIONS_VERIFIEES",
        "catalog_sha256": hashlib.sha256(catalog_path.read_bytes()).hexdigest(),
        "catalogue_lignes_verifiees": len(catalog.get("shards", [])),
        "catalogue_safe_shards": len(safe_rows),
        "catalogue_safe_octets_logiques": total_bytes,
        "catalogue_safe_tailles_inconnues": 0,
        "catalogue_safe_par_famille": safe_family_rows,
        "shards_safe": len(safe_rows),
        "par_famille": counts,
        "copy_vault": {
            "shards_safe": len(safe_rows),
            "octets_logiques": total_bytes,
            "par_famille": counts,
        },
    }
    path = root / "runtime" / "coffre_certifie" / "COFFRE_INDEX.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "schema": "hypersmart.coffre_certifie.index.v1",
        "tiers": {"SAFE_CLOUD": safe_cloud},
    }), encoding="utf-8")


@pytest.mark.parametrize(
    "bids,asks",
    [
        ([{"px": "99", "sz": "1"}, {"px": "100", "sz": "2"}],
         [{"px": "101", "sz": "1"}]),
        ([{"px": "100", "sz": "1"}],
         [{"px": "101", "sz": "1"}, {"px": "101", "sz": "2"}]),
    ],
)
def test_materializer_rejette_les_niveaux_l2_invalides_sans_les_trier(bids, asks) -> None:
    wrapper = {
        "received_ts_ms": 2_010,
        "raw_sha256": "a" * 64,
        "_raw": {
            "channel": "l2Book",
            "data": {"coin": "BTC", "time": 2_000, "levels": [bids, asks]},
        },
    }

    assert local_lab._book_row(wrapper) is None


@pytest.mark.parametrize(
    "received_ts_ms, exchange_ts_ms",
    [
        (True, 2_000),
        (2_010, False),
        (2_010.5, 2_000),
        (2_010, 2_000.5),
    ],
)
def test_materializer_rejette_les_timestamps_l2_ambigus(
    received_ts_ms, exchange_ts_ms,
) -> None:
    wrapper = {
        "received_ts_ms": received_ts_ms,
        "_raw": {
            "channel": "l2Book",
            "data": {
                "coin": "BTC",
                "time": exchange_ts_ms,
                "levels": [
                    [{"px": "99", "sz": "1"}],
                    [{"px": "101", "sz": "1"}],
                ],
            },
        },
    }

    assert local_lab._book_row(wrapper) is None


@pytest.mark.parametrize("coin", ["kPEPE", "xyz:TSLA"])
def test_safe_parser_preserves_case_sensitive_native_instrument_identity(coin: str) -> None:
    levels = [[{"px": "0.0001", "sz": "1000"}], [{"px": "0.0002", "sz": "1000"}]]
    book = local_lab._book_row({
        "received_ts_ms": 2_010,
        "raw_sha256": "a" * 64,
        "_raw": {
            "channel": "l2Book",
            "data": {"coin": coin, "time": 2_000, "levels": levels},
        },
    })
    fill_wrapper = {
        "source_id": "hyperliquid_public_userfills",
        "instrument": "0xabc",
        "received_ts_ms": 1_010,
        "provenance": {
            "access": "read_only", "authenticated": False,
            "transport": "websocket",
        },
        "_raw": {
            "channel": "userFills",
            "data": {
                "user": "0xabc", "isSnapshot": False,
                "fills": [{
                    "time": 1_000, "coin": coin, "px": "0.00015",
                    "sz": "1", "side": "B", "fee": "0",
                    "hash": "0xfill", "tid": 7,
                }],
            },
        },
    }

    fills = local_lab._fill_rows(
        fill_wrapper,
        family="copy_vault_fills",
        source_dataset_id="dataset-live-1",
        source_shard_sha256="a" * 64,
    )

    assert book is not None and book["coin"] == coin
    assert fills and fills[0]["coin"] == coin
    assert fills[0]["source_dataset_id"] == "dataset-live-1"
    assert fills[0]["source_shard_sha256"] == "a" * 64


def test_fill_normalizer_rejects_incomplete_verified_shard_identity() -> None:
    wrapper = {
        "source_id": "hyperliquid_public_userfills",
        "instrument": "0xabc",
        "received_ts_ms": 1_010,
        "provenance": {
            "access": "read_only", "authenticated": False,
            "transport": "websocket",
        },
        "_raw": {
            "channel": "userFills",
            "data": {
                "user": "0xabc", "isSnapshot": False,
                "fills": [{
                    "time": 1_000, "coin": "BTC", "px": "100", "sz": "1",
                    "side": "B", "fee": "0", "hash": "0xfill", "tid": 7,
                }],
            },
        },
    }
    audit: Counter[str] = Counter()

    rows = local_lab._fill_rows(
        wrapper,
        family="copy_vault_fills",
        audit=audit,
        source_dataset_id="dataset-live-1",
        source_shard_sha256="bad-sha",
    )

    assert rows == []
    assert audit["SAFE_SOURCE_SHARD_PROVENANCE_INVALID"] == 1


@pytest.mark.parametrize(
    ("fill_changes", "expected_rejection"),
    [
        ({"hash": None, "tid": None}, "FILL_NATIVE_ID_MISSING"),
        ({"px": "0"}, "FILL_EXECUTION_VALUE_INVALID"),
        ({"sz": "-1"}, "FILL_EXECUTION_VALUE_INVALID"),
        ({"time": True}, "FILL_CAUSAL_TIMESTAMP_INVALID"),
    ],
)
def test_fill_normalizer_rejects_missing_identity_or_invalid_causal_trade_fields(
    fill_changes: dict, expected_rejection: str,
) -> None:
    fill = {
        "time": 1_000, "coin": "BTC", "px": "100", "sz": "2",
        "side": "B", "fee": "0.1", "hash": "0xfill", "tid": 7,
        **fill_changes,
    }
    wrapper = {
        "source_id": "hyperliquid_public_userfills",
        "instrument": "0xabc", "received_ts_ms": 1_010,
        "provenance": {
            "access": "read_only", "authenticated": False,
            "transport": "websocket",
        },
        "_raw": {
            "channel": "userFills",
            "data": {"user": "0xabc", "isSnapshot": False, "fills": [fill]},
        },
    }
    audit: Counter[str] = Counter()

    rows = local_lab._fill_rows(wrapper, family="copy_vault_fills", audit=audit)

    assert rows == []
    assert audit[expected_rejection] == 1


def test_signal_coverage_reports_short_sample_without_inventing_days() -> None:
    day_ms = 86_400_000

    coverage = _signal_coverage([day_ms + 1_000, day_ms + 7_201_000, 2 * day_ms + 1_000, 0])

    assert coverage == {
        "distinct_utc_days": 2,
        # La LISTE des journees, et pas seulement leur nombre : une conduite par tranches
        # doit pouvoir en faire l'UNION. Sans elle, le seuil des six journees etait
        # infranchissable (constate a la premiere conduite reelle, 18/11/2026).
        "utc_days": ["1970-01-02", "1970-01-03"],
        "minimum_utc_days_required": 6,
        "signal_start_ms": day_ms + 1_000,
        "signal_end_ms": 2 * day_ms + 1_000,
        "signal_span_hours": 24.0,
        "signal_count": 3,
        "median_gap_s": 79_200.0,
        "p95_gap_s": 79_200.0,
        "gaps_gt_60s": 2,
    }


def test_safe_catalog_audit_discloses_copy_vault_snapshots_outside_replay_inputs() -> None:
    rows = [
        {"family": "copy_vault_fills", "quality_status": "SAFE"},
        {"family": "copy_vault_l2", "quality_status": "SAFE"},
        {"family": "copy_vault_positions", "quality_status": "SAFE"},
        {"family": "copy_vault_selection", "quality_status": "SAFE"},
        {"family": "copy_vault_positions", "quality_status": "PARTIAL"},
        {"family": "bbo", "quality_status": "SAFE"},
    ]

    audit = local_lab._copy_vault_catalog_audit(rows)

    assert audit["copy_vault_safe_catalog_shards"] == 4
    assert audit["copy_vault_safe_catalog_by_family"] == {
        "copy_vault_fills": 1,
        "copy_vault_l2": 1,
        "copy_vault_positions": 1,
        "copy_vault_selection": 1,
    }
    assert audit["safe_copy_vault_shards_not_used_for_pnl"] == 2
    assert audit["safe_copy_vault_shards_not_used_for_pnl_by_family"] == {
        "copy_vault_positions": 1,
        "copy_vault_selection": 1,
    }


def test_campagne_e2e_materialisee_separe_snapshot_historique_du_flux_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Fixture volontairement minuscule (un signal par jour) : ce test porte sur la matérialisation
    # de bout en bout, pas sur la densité des données (voir test_copy_vault_signal_alignment).
    monkeypatch.setattr("hl_observer.backtesting.copy_vault_signal_alignment.MIN_SIGNALS_PER_DAY", 1)
    # ... ni sur l'exécutabilité des carnets de la fixture (test_copy_vault_train_executability).
    monkeypatch.setattr(local_lab, "sonder_train", lambda *_a, **_k: {"executable": True, "raison": None})
    recovery = tmp_path / "runtime" / "recovery" / "full"
    recovery.mkdir(parents=True)
    tag = "copy-vault-e2e-fixture"
    connection_ids = {
        "copy_vault_fills": "userfills-connection",
        "copy_vault_l2": "l2-connection",
    }

    def write_envelope(
        dataset_id: str,
        family: str,
        message: dict,
        *,
        source_id: str,
        instrument: str,
        exchange_ts_ms: int,
        received_ts_ms: int,
        transport: str,
    ) -> dict:
        raw = json.dumps(message, sort_keys=True, separators=(",", ":"))
        connection_id = connection_ids.get(family)
        wrapper = {
            "schema_version": "hypersmart.tick.v1",
            "source_id": source_id,
            "channel": family,
            "instrument": instrument,
            "exchange_ts_ms": exchange_ts_ms,
            "received_ts_ms": received_ts_ms,
            "local_monotonic_ns": received_ts_ms * 1_000_000,
            "connection_id": connection_id,
            "gap_count": 0 if connection_id else None,
            "parsed_summary": {"l2_gap_epoch": 0} if family == "copy_vault_l2" else {},
            "read_only": True,
            "real_execution": False,
            "raw_payload": raw,
            "raw_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            "provenance": {
                "access": "read_only", "authenticated": False,
                "transport": transport,
                **({
                    "historical_only": True,
                    "forward_evidence_allowed": False,
                } if family == "copy_vault_snapshot" else {}),
            },
        }
        asset_name = f"{dataset_id}.jsonl.gz"
        path = recovery / "usable" / "shards" / tag / asset_name
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = (json.dumps(wrapper, sort_keys=True) + "\n").encode()
        with gzip.open(path, "wb") as handle:
            handle.write(payload)
        manifest_path = f"datasets/sharded/safe/{dataset_id}.manifest.json"
        synchronization = None
        if connection_id is not None:
            synchronization = {
                "connection_ids": [connection_id],
                "connection_count": 1,
                "reconnect_delta": 0,
                "max_reconnect_count": 0,
                "heartbeat": {
                    "connection_id": connection_id,
                    "sent_count": 1,
                    "received_count": 1,
                    "unmatched_pong_count": 0,
                    "status": "HEALTHY",
                    "first_received_at_ms": received_ts_ms,
                    "last_received_at_ms": received_ts_ms,
                },
            }
        manifest = {
            "schema": "alina.shard_manifest.v2",
            "quality_status": "SAFE",
            "replay_compatible": True,
            "asset_verified": True,
            "validation_allowed": True,
            "proof_of_pnl_allowed": False,
            "dataset_id": dataset_id,
            "family": family,
            "release_tag": tag,
            "release_asset": asset_name,
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "event_count": 1,
            "record_count": 1,
            "integrity": {
                "gap_count": 0,
                "regression_count": 0,
                "desync_count": 0,
                "duplicate_count": 0,
                "missing_timestamp_count": 0,
                "missing_monotonic_count": 0,
            },
            "start_ts_ms": received_ts_ms,
            "end_ts_ms": received_ts_ms,
            "provenance": {"transports": [transport]},
            **({"synchronization": synchronization} if synchronization else {}),
            **({
                "historical_fill_observation_count": 1,
                "historical_fill_observation_count_exact": True,
            } if family == "copy_vault_snapshot" else {}),
        }
        manifest_file = recovery.parents[2] / manifest_path
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
        return {
            "path": path,
            "asset": {
                "dataset_id": dataset_id,
                "family": family,
                "release_tag": tag,
                "release_asset": asset_name,
                "manifest_path": manifest_path,
                "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            },
        }

    day_ms = 86_400_000
    base_ts_ms = 1_800_000_000_000
    snapshot_fill = {
        "time": base_ts_ms + 5_000, "coin": "BTC", "px": "100", "sz": "1",
        "side": "B", "fee": "0.1", "dir": "Open Long",
        "startPosition": "0", "oid": 1, "tid": 1, "hash": "snapshot-fill",
    }
    rows = [
        write_envelope(
            "snapshot", "copy_vault_snapshot",
            {"channel": "userFills", "data": {
                "user": "0xabc", "isSnapshot": True, "fills": [snapshot_fill],
            }},
            source_id="hyperliquid_public_userfills_backfill", instrument="0xabc",
            exchange_ts_ms=base_ts_ms + 5_000,
            received_ts_ms=base_ts_ms + 5_010, transport="https",
        ),
    ]
    levels = [[{"px": "99", "sz": "5"}], [{"px": "101", "sz": "5"}]]
    for day in range(1, 9):
        signal_ts_ms = base_ts_ms + day * day_ms + 5_000
        live_fill = {
            **snapshot_fill,
            "time": signal_ts_ms,
            "dir": "Open Long",
            "startPosition": str(day),
            "oid": day + 1,
            "tid": day + 1,
            "hash": f"live-fill-{day}",
        }
        connection_ids["copy_vault_fills"] = f"userfills-connection-{day}"
        rows.append(write_envelope(
            f"live-{day}", "copy_vault_fills",
            {"channel": "userFills", "data": {
                "user": "0xabc", "isSnapshot": False, "fills": [live_fill],
            }},
            source_id="hyperliquid_public_userfills", instrument="0xabc",
            exchange_ts_ms=signal_ts_ms,
            received_ts_ms=signal_ts_ms + 20, transport="websocket",
        ))
        connection_ids["copy_vault_l2"] = f"l2-connection-{day}"
        book_ts_ms = signal_ts_ms - 1_000
        rows.append(write_envelope(
            f"book-{day}", "copy_vault_l2",
            {"channel": "l2Book", "data": {
                "coin": "BTC", "time": book_ts_ms, "levels": levels,
            }},
            source_id="hyperliquid_public_copy_l2", instrument="BTC",
            exchange_ts_ms=book_ts_ms,
            received_ts_ms=signal_ts_ms - 500, transport="websocket",
        ))
    catalog_file = recovery.parents[2] / "catalog" / "DATA_INDEX.json"
    catalog_file.parent.mkdir(parents=True, exist_ok=True)
    catalog_file.write_text(json.dumps({
        "schema": "alina.data_index.v2",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "shards": [
            {
                **row["asset"],
                "quality_status": "SAFE",
                "replay_compatible": True,
                "validation_allowed": True,
            }
            for row in rows
        ],
    }), encoding="utf-8")
    _write_current_certificate_index(recovery.parents[2])

    workspace = tmp_path / "workspace"
    manifest = materialize_safe_workspace(recovery, workspace)
    assert manifest["status"] == "MORE_DATA"
    assert manifest["safe_catalog_status"] == "SAFE_COMPLETE"
    assert manifest["verified_assets"] == len(rows)
    assert manifest["source_asset_inventory_complete"] is True
    assert manifest["historical_fill_observations"] == 1
    assert manifest["historical_unique_fills"] == 1
    assert manifest["incremental_unique_fills"] == 8
    assert manifest["historical_fills_train_only"] is True
    assert manifest["snapshots_forward_evidence_allowed"] is False
    historical_tape = [
        json.loads(line)
        for line in (workspace / "runtime" / "data" / "vault_fills.jsonl")
        .read_text(encoding="utf-8").splitlines()
    ]
    live_tape = [
        json.loads(line)
        for line in (workspace / "runtime" / "data" / "vault_fills_live.jsonl")
        .read_text(encoding="utf-8").splitlines()
    ]
    assert len(historical_tape) == 1 and historical_tape[0]["isSnapshot"] is True
    assert len(live_tape) == 8
    assert all(row["isSnapshot"] is False and row["source"] == "LIVE_WS" for row in live_tape)

    campaign_root = tmp_path / "campaign"
    campaign_args = {
        "max_trials": 1,
        "repository_root": tmp_path,
        "campaign_root": campaign_root,
    }
    first = local_lab.run_local_campaign(workspace, **campaign_args)
    assert first.get("checkpoint_path"), json.dumps({
        key: first.get(key)
        for key in (
            "status", "reason", "entries", "metaorders", "book_rows",
            "temporally_aligned_add_signals", "signal_coverage", "input_audit",
        )
    }, sort_keys=True)
    first_checkpoint = json.loads(
        Path(first["checkpoint_path"]).read_text(encoding="utf-8")
    )
    second = local_lab.run_local_campaign(workspace, **campaign_args)
    assert first["status"] == second["status"] == "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE"
    assert first["historical_fill_rows"] == second["historical_fill_rows"] == 1
    assert first["live_fill_rows"] == second["live_fill_rows"] == 8
    assert first["causal_live_fill_rows"] == second["causal_live_fill_rows"] == 8
    assert first["candidates_tested"] == 1
    assert second["candidates_tested"] == 2
    assert first["selection_digest"] == second["selection_digest"] == manifest["selection_digest"]
    assert first["campaign_config_sha256"] == second["campaign_config_sha256"]
    checkpoint = json.loads(Path(second["checkpoint_path"]).read_text(encoding="utf-8"))
    assert checkpoint["campaign_config_sha256"] == first["campaign_config_sha256"]
    assert checkpoint["status"] == "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE"
    assert checkpoint["comparison_contract"] is None
    assert checkpoint["comparison_contract_sha256"] is None
    assert (
        checkpoint["campaign_config"]["temporal_windows"]
        == first_checkpoint["campaign_config"]["temporal_windows"]
    )
    assert second["freeze_created"] is False
    assert second["economically_proven"] is False


def test_safe_hash_cache_never_accepts_one_byte_mutation(tmp_path: Path) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    tag = "copy-vault-hash-cache-test"
    asset_name = "safe.jsonl.gz"
    shard = recovery / "usable" / "shards" / tag / asset_name
    shard.parent.mkdir(parents=True)
    with gzip.open(shard, "wb") as handle:
        handle.write(b"safe-content\n")
    original = shard.read_bytes()
    dataset_id = "cv-hash-cache-test"
    manifest_path = f"datasets/safe/{dataset_id}.manifest.json"
    sha = hashlib.sha256(original).hexdigest()
    size = len(original)
    manifest = {
        "schema": "alina.shard_manifest.v2",
        "quality_status": "SAFE",
        "replay_compatible": True,
        "asset_verified": True,
        "validation_allowed": True,
        "proof_of_pnl_allowed": False,
        "dataset_id": dataset_id,
        "family": "copy_vault_snapshot",
        "release_tag": tag,
        "release_asset": asset_name,
        "bytes": size,
        "sha256": sha,
        "event_count": 1,
        "record_count": 1,
        "integrity": {
            "gap_count": 0,
            "regression_count": 0,
            "desync_count": 0,
            "duplicate_count": 0,
            "missing_timestamp_count": 0,
            "missing_monotonic_count": 0,
        },
        "start_ts_ms": 1_000,
        "end_ts_ms": 1_000,
        "provenance": {
            "transports": ["https"],
            "historical_only": True,
            "forward_evidence_allowed": False,
        },
        "historical_fill_observation_count": 1,
        "historical_fill_observation_count_exact": True,
    }
    manifest_file = tmp_path / manifest_path
    manifest_file.parent.mkdir(parents=True)
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    catalog_file = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog_file.parent.mkdir(parents=True)
    catalog_file.write_text(json.dumps({
        "schema": "alina.data_index.v2",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "shards": [{
            "dataset_id": dataset_id,
            "family": "copy_vault_snapshot",
            "quality_status": "SAFE",
            "replay_compatible": True,
            "validation_allowed": True,
            "release_tag": tag,
            "release_asset": asset_name,
            "manifest_path": manifest_path,
            "bytes": size,
            "sha256": sha,
        }],
    }), encoding="utf-8")
    _write_current_certificate_index(tmp_path)

    selected, first_audit = local_lab._verified_assets(recovery)
    assert len(selected) == 1
    assert first_audit["cached_hashes_reused_after_stat_match"] == 0
    assert first_audit["hashes_recomputed"] == 1

    unchanged, second_audit = local_lab._verified_assets(recovery)
    assert len(unchanged) == 1
    assert second_audit["cached_hashes_reused_after_stat_match"] == 0
    assert second_audit["hashes_recomputed"] == 1

    mutated = bytearray(original)
    mutated[len(mutated) // 2] ^= 1
    shard.write_bytes(mutated)
    rejected, mutation_audit = local_lab._verified_assets(recovery)
    assert rejected == []
    assert mutation_audit["status"] == "SAFE_PARTIAL"
    assert mutation_audit["cached_hashes_reused_after_stat_match"] == 0
    assert mutation_audit["hashes_recomputed"] == 1
    assert mutation_audit["rejected_count"] == 1
    assert mutation_audit["rejected_sample"] == [{
        "dataset_id": dataset_id,
        "reason": "LOCAL_SIZE_OR_SHA256_MISMATCH",
    }]


def test_verified_assets_rejects_catalog_without_current_certificate_index(tmp_path: Path) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    (recovery / "usable" / "shards").mkdir(parents=True)
    catalog_file = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog_file.parent.mkdir(parents=True)
    catalog_file.write_text(json.dumps({
        "schema": "alina.data_index.v2",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "shards": [],
    }), encoding="utf-8")

    assets, audit = local_lab._verified_assets(recovery)

    assert assets == []
    assert audit["status"] == "UNMEASURABLE"
    assert audit["reason"] == "CERTIFICATE_INDEX_MISSING"


@pytest.mark.parametrize(
    ("corruption", "expected_reason"),
    [
        ("catalog_sha256", "CERTIFICATE_INDEX_NOT_BOUND_TO_ACTIVE_CATALOG"),
        ("copy_vault_count", "CERTIFICATE_COPY_VAULT_COUNTS_MISMATCH"),
    ],
)
def test_verified_assets_rejects_stale_or_inconsistent_certificate_index(
    tmp_path: Path, corruption: str, expected_reason: str,
) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    (recovery / "usable" / "shards").mkdir(parents=True)
    catalog_file = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog_file.parent.mkdir(parents=True)
    catalog_file.write_text(json.dumps({
        "schema": "alina.data_index.v2",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "shards": [{
            "dataset_id": "cv-certificate-test",
            "family": "copy_vault_l2",
            "quality_status": "SAFE",
            "bytes": 1,
            "sha256": "a" * 64,
        }],
    }), encoding="utf-8")
    _write_current_certificate_index(tmp_path)
    certificate_path = tmp_path / "runtime" / "coffre_certifie" / "COFFRE_INDEX.json"
    certificate = json.loads(certificate_path.read_text(encoding="utf-8"))
    safe_cloud = certificate["tiers"]["SAFE_CLOUD"]
    if corruption == "catalog_sha256":
        safe_cloud["catalog_sha256"] = "0" * 64
    else:
        safe_cloud["copy_vault"]["shards_safe"] = 0
    certificate_path.write_text(json.dumps(certificate), encoding="utf-8")

    assets, audit = local_lab._verified_assets(recovery)

    assert assets == []
    assert audit["status"] == "UNMEASURABLE"
    assert audit["reason"] == expected_reason


def test_auxiliary_safe_shards_are_hashed_but_never_admitted_as_pnl_inputs(
    tmp_path: Path,
) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    asset_name = "positions.jsonl.gz"
    tag = "release-positions"
    dataset_id = "cv-positions-test"
    shard = recovery / "usable" / "shards" / tag / asset_name
    size, sha = _write_gzip(shard, {
        "read_only": True,
        "real_execution": False,
        "received_ts_ms": 2_000,
    })
    manifest_path = "datasets/safe/cv-positions-test.manifest.json"
    manifest = {
        "schema": "alina.shard_manifest.v2",
        "quality_status": "SAFE",
        "replay_compatible": False,
        "asset_verified": True,
        "validation_allowed": True,
        "proof_of_pnl_allowed": False,
        "dataset_id": dataset_id,
        "family": "copy_vault_positions",
        "release_tag": tag,
        "release_asset": asset_name,
        "bytes": size,
        "sha256": sha,
        "provenance": {
            "transports": ["https"],
            "historical_only": True,
            "forward_evidence_allowed": False,
        },
    }
    manifest_file = tmp_path / manifest_path
    manifest_file.parent.mkdir(parents=True)
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    catalog_file = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog_file.parent.mkdir(parents=True)
    catalog_file.write_text(json.dumps({
        "schema": "alina.data_index.v2",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "shards": [{
            "dataset_id": dataset_id,
            "family": "copy_vault_positions",
            "quality_status": "SAFE",
            "replay_compatible": False,
            "validation_allowed": True,
            "release_tag": tag,
            "release_asset": asset_name,
            "manifest_path": manifest_path,
            "bytes": size,
            "sha256": sha,
        }],
    }), encoding="utf-8")
    _write_current_certificate_index(tmp_path)

    selected, audit = local_lab._verified_assets(recovery)

    assert selected == []
    assert audit["status"] == "SAFE_COMPLETE", (
        audit.get("reason"), audit.get("rejected_sample"), audit.get("missing_sample"),
        audit.get("verified_auxiliary_shards"), audit.get("expected_auxiliary_shards"),
    )
    assert audit["expected_safe_shards"] == 0
    assert audit["expected_catalog_safe_shards"] == 1
    assert audit["verified_catalog_safe_shards"] == 1
    assert audit["verified_safe_shards"] == 0
    assert audit["verified_replay_safe_shards"] == 0
    assert audit["verified_auxiliary_shards"] == 1
    auxiliary_inventory = audit[
        "safe_copy_vault_shards_not_used_for_pnl_inventory_by_family"
    ]["copy_vault_positions"]
    assert auxiliary_inventory["local_files_missing"] == 0
    assert auxiliary_inventory["local_files_present_unverified"] == 0
    assert auxiliary_inventory["local_files_sha256_verified"] == 1
    assert audit["safe_copy_vault_shards_not_used_for_pnl_reason_by_family"] == {
        "copy_vault_positions": "RECEIVE_TIME_HTTP_SNAPSHOT_NOT_PER_FILL_PNL_INPUT",
    }

    damaged = bytearray(shard.read_bytes())
    damaged[len(damaged) // 2] ^= 1
    shard.write_bytes(damaged)
    rejected, damaged_audit = local_lab._verified_assets(recovery)
    assert rejected == []
    assert damaged_audit["status"] == "SAFE_PARTIAL"
    assert damaged_audit["verified_auxiliary_shards"] == 0
    assert damaged_audit["rejected_count"] == 1


def test_auxiliary_safe_inventory_distinguishes_local_presence_from_hash_verification(
    tmp_path: Path,
) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    present = recovery / "usable" / "shards" / "release" / "positions.jsonl.gz"
    present.parent.mkdir(parents=True)
    present.write_bytes(b"not hash verified by the replay audit")
    rows = [
        {
            "family": "copy_vault_positions", "quality_status": "SAFE",
            "release_tag": "release", "release_asset": "positions.jsonl.gz",
        },
        {
            "family": "copy_vault_selection", "quality_status": "SAFE",
            "release_tag": "release", "release_asset": "selection.jsonl.gz",
        },
    ]

    inventory = local_lab._copy_vault_auxiliary_inventory(rows, recovery)

    assert inventory == {
        "copy_vault_positions": {
            "catalogue_shards": 1,
            "local_files_present_unverified": 1,
            "local_files_missing": 0,
            "local_files_unsafe": 0,
        },
        "copy_vault_selection": {
            "catalogue_shards": 1,
            "local_files_present_unverified": 0,
            "local_files_missing": 1,
            "local_files_unsafe": 0,
        },
    }


def test_auxiliary_safe_inventory_uses_windows_long_path_adapter(
    tmp_path: Path, monkeypatch,
) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    path = recovery / "usable" / "shards" / "release" / "positions.jsonl.gz"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"verified by the later exact-hash pass")
    calls: list[Path] = []
    original = local_lab._windows_io_path

    def observe_windows_path(value: Path) -> Path:
        calls.append(Path(value))
        return original(Path(value))

    monkeypatch.setattr(local_lab, "_windows_io_path", observe_windows_path)
    inventory = local_lab._copy_vault_auxiliary_inventory(
        [{
            "family": "copy_vault_positions", "quality_status": "SAFE",
            "release_tag": "release", "release_asset": "positions.jsonl.gz",
        }],
        recovery,
    )

    assert calls == [path]
    assert inventory["copy_vault_positions"]["local_files_present_unverified"] == 1
    assert inventory["copy_vault_positions"]["local_files_missing"] == 0


def test_local_campaign_explains_insufficient_signal_days_before_search(
    tmp_path: Path, monkeypatch,
) -> None:
    from hl_observer.backtesting import copy_vault_v9_online_leader_quality_train as v9

    workspace = tmp_path / "workspace"
    data_dir = workspace / "runtime" / "data"
    data_dir.mkdir(parents=True)
    tape_manifest = {}
    for name in local_lab._MATERIALIZED_TAPE_NAMES:
        payload = b"{}\n"
        (data_dir / name).write_bytes(payload)
        tape_manifest[name] = {
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    manifest = _bind_fixture_safe_asset({
        "paper_read_only": True,
        "real_execution": False,
        "selection_digest": "a" * 64,
        "source_index_sha256": "b" * 64,
        "status": "READY",
        "safe_catalog_status": "SAFE_COMPLETE",
        "replay_inputs_available": True,
        "unique_fills": 2,
        "unique_books": 2,
        "data_complete": True,
        "materialized_tapes": tape_manifest,
    })
    (workspace / "SAFE_INPUT_MANIFEST.json").write_text(
        json.dumps(manifest), encoding="utf-8",
    )
    signal_times = [10 * 86_400_000 + 10_000, 11 * 86_400_000 + 10_000]
    metaorders = [
        {"signal_ts_ms": timestamp, "action": "ADD", "coin": "BTC"}
        for timestamp in signal_times
    ]
    # 10/12/2026 : un carnet compte à son heure de RÉCEPTION (contrat d'alignement du 10/12, 17:52)
    books = {"BTC": [{"ts_ms": timestamp - 1_000, "received_at_ms": timestamp - 1_000} for timestamp in signal_times]}

    class Pipeline:
        @staticmethod
        def charger_entrees_alpha_notional_fixe_avec_audit(_workspace, **_kw):
            return [], {}

        @staticmethod
        def charger_evenements_lifecycle_avec_audit(_workspace):
            return [], {}

    analyzer_calls = []
    ledger_calls = []

    def fake_analyzer(metaorders, observed_books, lifecycle_events, *, input_audit):
        analyzer_calls.append((metaorders, observed_books, lifecycle_events, input_audit))
        return {
            "schema_version": v9.SCHEMA_VERSION,
            "status": "MORE_DATA",
            "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
            "heldout_evaluated": False,
            "selection_eligible": False,
            "leader_decision_traces": {
                "schema_version": "copy_vault.leader_quality_decision_trace.v1",
                "scope": "TRAIN_ONLY_PRE_FREEZE",
                "traces": [{
                    "minimum_prior_closed": 1,
                    "history_window": 4,
                    "candidate_decision_count": 1,
                    "decisions": [{
                        "candidate_trade_id": "candidate-1",
                        "leader_id": "leader-1",
                        "as_of_ms": signal_times[0],
                        "outcome": "REJECTED",
                        "reason": "INSUFFICIENT_PRIOR_CLOSED_HISTORY",
                        "prior_count": 0,
                        "prior_mean_net_pnl_usd": None,
                        "evidence_refs": [],
                        "evidence_status": "INCOMPLETE_OR_UNVERIFIED",
                    }],
                }],
            },
        }

    def fake_append(path, analysis, **kwargs):
        ledger_calls.append((path, analysis, kwargs))
        return {
            "status": "PERSISTED", "decision_count": 1,
            "reviewable_count": 0, "unmeasurable_count": 1,
            "consultative_only": True, "can_change_decision": False,
        }

    monkeypatch.setattr(local_lab, "_load_pipeline", lambda: Pipeline())
    monkeypatch.setattr(local_lab.cv, "cluster_metaorders", lambda _entries: (metaorders, {}))
    monkeypatch.setattr(
        local_lab.cv,
        "load_observed_books",
        lambda *_args, **_kwargs: (books, {}),
    )
    monkeypatch.setattr(
        local_lab.cv, "select_causal_protocol_inputs",
        lambda orders, book_rows: (orders, book_rows, {"status": "FIXTURE"}),
    )
    monkeypatch.setattr(v9, "explore_copy_vault_v9_online_leader_quality_train", fake_analyzer)
    monkeypatch.setattr(
        "hl_observer.research.leader_review_ledger.append_copy_vault_v9_leader_reviews",
        fake_append,
    )

    review_path = tmp_path / "runtime" / "reports" / "copy_vault" / "leader_reviews.jsonl"
    result = local_lab.run_local_campaign(
        workspace, leader_review_ledger_path=review_path,
    )

    assert len(analyzer_calls) == 1
    assert analyzer_calls[0][2] == []
    assert len(ledger_calls) == 1
    assert ledger_calls[0][0] == review_path
    assert ledger_calls[0][2]["safe_inventory"] == manifest
    assert result["leader_quality_v9_train"]["decision_count"] == 1
    assert result["leader_review_persistence"]["status"] == "PERSISTED"
    assert result["leader_review_persistence"]["can_change_decision"] is False
    assert result["status"] == "MORE_DATA"
    assert result["reason"] == "INSUFFICIENT_DISTINCT_SIGNAL_DAYS"
    assert result["signal_coverage"]["distinct_utc_days"] == 2
    assert result["signal_coverage"]["minimum_utc_days_required"] == 6
    assert result["temporally_aligned_add_signals"] == 2
    assert result["candidates_tested"] == 0


def test_local_campaign_identifies_absent_live_forward_fills(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "workspace"
    data_dir = workspace / "runtime" / "data"
    data_dir.mkdir(parents=True)
    tape_manifest = {}
    for name in local_lab._MATERIALIZED_TAPE_NAMES:
        payload = b"{}\n"
        (data_dir / name).write_bytes(payload)
        tape_manifest[name] = {
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    manifest = _bind_fixture_safe_asset({
        "paper_read_only": True,
        "real_execution": False,
        "selection_digest": "a" * 64,
        "source_index_sha256": "b" * 64,
        "status": "MORE_DATA",
        "safe_catalog_status": "SAFE_COMPLETE",
        "replay_inputs_available": True,
        "unique_fills": 1,
        "unique_books": 1,
        "data_complete": False,
        "materialized_tapes": tape_manifest,
    })
    (workspace / "SAFE_INPUT_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    signal_ms = 10 * 86_400_000 + 10_000
    metaorders = [{"signal_ts_ms": signal_ms, "action": "ADD", "coin": "BTC"}]
    books = {"BTC": [{"ts_ms": signal_ms - 31_000, "received_at_ms": signal_ms - 31_000}]}

    class Pipeline:
        @staticmethod
        def charger_entrees_alpha_notional_fixe_avec_audit(_workspace, **_kw):
            return [], {"live_fill_rows": 0, "causal_live_fill_rows": 0, "historical_fill_rows": 1}

    monkeypatch.setattr(local_lab, "_load_pipeline", lambda: Pipeline())
    monkeypatch.setattr(local_lab.cv, "cluster_metaorders", lambda _entries: (metaorders, {}))
    monkeypatch.setattr(local_lab.cv, "load_observed_books", lambda *_args, **_kwargs: (books, {}))

    result = local_lab.run_local_campaign(workspace)

    assert result["status"] == "MORE_DATA"
    assert result["reason"] == "NO_SAFE_LIVE_FORWARD_FILLS"
    assert result["alignment_reason"] == "NO_CAUSAL_L2_AT_OR_BEFORE_SIGNAL_WITHIN_30_SECONDS"
    assert result["live_fill_rows"] == 0
    assert result["historical_fill_rows"] == 1
    assert result["candidates_tested"] == 0


def test_local_campaign_fails_closed_when_safe_asset_inventory_digest_is_tampered(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manifest = _bind_fixture_safe_asset({
        "paper_read_only": True,
        "real_execution": False,
        "source_index_sha256": "b" * 64,
        "status": "READY",
        "safe_catalog_status": "SAFE_COMPLETE",
        "replay_inputs_available": True,
        "unique_fills": 1,
        "unique_books": 1,
    })
    manifest["source_asset_inventory_sha256"] = "d" * 64
    (workspace / "SAFE_INPUT_MANIFEST.json").write_text(
        json.dumps(manifest), encoding="utf-8",
    )

    result = local_lab.run_local_campaign(workspace)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "SAFE_SOURCE_ASSET_INVENTORY_DIGEST_MISMATCH"
    assert result["candidates_tested"] == 0
    assert result["freeze_created"] is False


def test_current_policy_evaluation_rejects_unbound_safe_asset_inventory(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manifest = _bind_fixture_safe_asset({"source_index_sha256": "b" * 64})
    manifest["selection_digest"] = "e" * 64
    (workspace / "SAFE_INPUT_MANIFEST.json").write_text(
        json.dumps(manifest), encoding="utf-8",
    )
    freeze_path = tmp_path / "freeze.json"
    freeze_path.write_text("{}", encoding="utf-8")

    result = local_lab.evaluate_current_copy_vault(workspace, freeze_path)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "SAFE_SELECTION_DIGEST_DOES_NOT_BIND_SOURCE_INVENTORY"
    assert result["economically_proven"] is False


def test_current_policy_needs_direct_live_forward_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    freeze_path = tmp_path / "freeze.json"
    freeze_path.write_text(json.dumps({"freeze": {"campaign_id": "frozen-1"}}), encoding="utf-8")
    manifest = {
        "data_complete": True,
        "selection_digest": "a" * 64,
        "source_asset_inventory_sha256": "b" * 64,
        "source_asset_inventory_count": 1,
        "source_index_sha256": "c" * 64,
    }
    (workspace / "SAFE_INPUT_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(local_lab, "_source_asset_inventory_error", lambda _manifest: None)
    monkeypatch.setattr(local_lab, "_verify_materialized_tapes", lambda *_args: None)

    class _Pipeline:
        @staticmethod
        def charger_entrees_alpha_notional_fixe_avec_audit(_workspace, **_kwargs):
            return [], {}

    monkeypatch.setattr(local_lab, "_load_pipeline", lambda: _Pipeline())
    monkeypatch.setattr(local_lab.cv, "cluster_metaorders", lambda _rows: ([], {}))
    monkeypatch.setattr(local_lab.cv, "load_observed_books", lambda *_args, **_kwargs: ([], {}))
    monkeypatch.setattr(local_lab, "evaluate_frozen_v21", lambda *_args, **_kwargs: {
        "status": "PROVEN",
        "economically_proven": True,
        "heldout_evaluated": True,
        "paper_read_only": True,
        "real_execution": False,
        "data_complete": True,
        "paper_capital_usd": PAPER_CAPITAL_USD,
        "validation": {"eligible": True, "heldout_evaluated": True, "retuned_on_heldout": False},
        "oos": {"eligible": True, "heldout_evaluated": True, "retuned_on_heldout": False},
        "forward": {"eligible": True, "heldout_evaluated": True, "retuned_on_heldout": False},
    })

    result = local_lab.evaluate_current_copy_vault(workspace, freeze_path)

    assert result["status"] == "MORE_DATA"
    assert result["reason"] == "NO_AUTHENTICATED_LIVE_FORWARD_PAPER_RECEIPT"
    assert result["economically_proven"] is False


@pytest.mark.parametrize(
    ("report_status", "gaps", "expected_status", "expected_complete"),
    [
        ("COMPLETE", [], "READY", True),
        (
            "PARTIAL",
            [{"start_ms": 500, "end_ms": 999, "reason": "LOOKBACK_LIMIT"}],
            "MORE_DATA",
            False,
        ),
    ],
)
def test_materialize_safe_workspace_unwraps_verified_copy_vault_assets(
    tmp_path: Path, report_status: str, gaps: list[dict],
    expected_status: str, expected_complete: bool,
) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    tag = "data-v2-campaign-copy-vault-test"
    fills_payload = json.dumps({
        "channel": "userFills",
        "data": {"user": "0xabc", "isSnapshot": True, "fills": [{
            "time": 1_000, "coin": "BTC", "px": "100", "sz": "2",
            "side": "B", "dir": "Open Long", "startPosition": "0",
            "oid": 7, "tid": 8, "hash": "0xfill", "fee": "0.1",
        }]},
    }, separators=(",", ":"))
    fill_wrapper = {
        "schema_version": "hypersmart.tick.v1",
        "source_id": "hyperliquid_public_userfills_backfill",
        "channel": "copy_vault_snapshot",
        "instrument": "0xabc", "received_ts_ms": 1_010,
        "provenance": {
            "access": "read_only", "authenticated": False,
            "transport": "https", "historical_only": True,
            "forward_evidence_allowed": False,
        },
        "raw_payload": fills_payload,
        "raw_sha256": hashlib.sha256(fills_payload.encode()).hexdigest(),
        "read_only": True, "real_execution": False,
    }
    levels = [[{"px": "99", "sz": "3"}], [{"px": "101", "sz": "4"}]]
    l2_payload = json.dumps({
        "channel": "l2Book", "data": {"coin": "BTC", "time": 2_000, "levels": levels},
    }, separators=(",", ":"))
    l2_wrapper = {
        "schema_version": "hypersmart.tick.v1", "channel": "copy_vault_l2",
        "instrument": "BTC", "exchange_ts_ms": 2_000, "received_ts_ms": 2_010,
        "connection_id": "copy-l2-test", "reconnect_count": 0, "gap_count": 0,
        "parsed_summary": {"l2_gap_epoch": 0},
        "raw_payload": l2_payload,
        "raw_sha256": hashlib.sha256(l2_payload.encode()).hexdigest(),
        "read_only": True, "real_execution": False,
    }
    fill_name = "hyperliquid-public-userfills-copy-vault-snapshot-test.jsonl.gz"
    l2_name = "hyperliquid-public-copy-l2-copy-vault-l2-btc-test.jsonl.gz"
    fill_size, fill_sha = _write_gzip(recovery / "usable" / "shards" / tag / fill_name, fill_wrapper)
    l2_size, l2_sha = _write_gzip(recovery / "usable" / "shards" / tag / l2_name, l2_wrapper)
    index_rows = []
    for dataset_id, family, asset_name, size, sha in (
        ("cv-fill-test", "copy_vault_snapshot", fill_name, fill_size, fill_sha),
        ("cv-l2-test", "copy_vault_l2", l2_name, l2_size, l2_sha),
    ):
        manifest_path = f"datasets/sharded/safe/aa/bb/{dataset_id}.manifest.json"
        manifest = {
            "schema": "alina.shard_manifest.v2", "quality_status": "SAFE",
            "replay_compatible": True, "asset_verified": True,
            "validation_allowed": True,
            "proof_of_pnl_allowed": False, "dataset_id": dataset_id,
            "family": family, "release_tag": tag, "release_asset": asset_name,
            "bytes": size, "sha256": sha,
            "event_count": 1, "record_count": 1,
            "integrity": {
                "gap_count": 0, "regression_count": 0, "desync_count": 0,
                "duplicate_count": 0, "missing_timestamp_count": 0,
                "missing_monotonic_count": 0,
            },
            "start_ts_ms": 2_010 if family == "copy_vault_l2" else 1_010,
            "end_ts_ms": 2_010 if family == "copy_vault_l2" else 1_010,
            "provenance": {
                "transports": [
                    "https" if family == "copy_vault_snapshot" else "websocket"
                ]
            },
            **({
                "synchronization": {
                    "connection_ids": ["copy-l2-test"],
                    "connection_count": 1,
                    "reconnect_delta": 0,
                    # This is the collector's cumulative counter baseline,
                    # not evidence that this shard crossed a reconnect.
                    "max_reconnect_count": 6,
                    "receive_minus_exchange_ms": {"count": 1},
                    "heartbeat": {
                        "connection_id": "copy-l2-test",
                        "sent_count": 1,
                        "received_count": 1,
                        "unmatched_pong_count": 0,
                            "status": "HEALTHY",
                        "first_received_at_ms": 2_010,
                        "last_received_at_ms": 2_010,
                    },
                }
            } if family == "copy_vault_l2" else {}),
            **({
                "historical_fill_observation_count": 1,
                "historical_fill_observation_count_exact": True,
            } if family == "copy_vault_snapshot" else {}),
        }
        manifest_file = tmp_path / manifest_path
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
        index_rows.append({
            "dataset_id": dataset_id, "family": family, "quality_status": "SAFE",
            "replay_compatible": True, "validation_allowed": True,
            "release_tag": tag,
            "release_asset": asset_name, "manifest_path": manifest_path,
            "bytes": size, "sha256": sha,
        })
    catalog = {
        "schema": "alina.data_index.v2",
        "repository": "Rapt0r06300/hyperliquid-smart-wallet-observer",
        "shards": index_rows,
    }
    catalog_file = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog_file.parent.mkdir(parents=True, exist_ok=True)
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    _write_current_certificate_index(tmp_path)
    report = {
        "status": report_status,
        "request_audit_status": "COMPLETE",
        "checkpoint_advance_allowed": True,
        "retention_cap_reached": False,
        "requested_start_ms": 100,
        "requested_end_ms": 2_000,
        "rows": 1,
        "request_budget_exhausted": False,
        "pending_windows": 0,
        "invalid_fill_count": 0,
        "failed_windows": [],
        "cap_blocked_windows": [],
        "unresolved_gaps": gaps,
    }
    result_payload = {
        "durable_persisted": True,
        "release_tag": tag,
        "stdout": json.dumps({"historical_backfill": {"0xabc": report}}),
    }
    result_sha = hashlib.sha256(
        json.dumps(
            result_payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    campaign_dir = tmp_path / "catalog" / "campaigns"
    campaign_dir.mkdir(parents=True, exist_ok=True)
    (campaign_dir / "copy-vault-e1-test.json").write_text(
        json.dumps({
            "campaign_id": "copy-vault-e1-test",
            "kind": "copy_vault_collection",
            "status": "COMPLETE",
            "completed_units": {
                "unit-0": {"sha256": result_sha, "result": result_payload},
            },
        }),
        encoding="utf-8",
    )

    result = materialize_safe_workspace(recovery, tmp_path / "workspace")

    assert result["status"] == expected_status
    assert result["data_complete"] is expected_complete
    assert result["historical_coverage_audit"]["status"] == report_status
    assert len(result["historical_coverage_audit"]["unresolved_gaps"]) == len(gaps)
    assert result["unique_fills"] == 1
    assert result["unique_books"] == 1
    assert result["historical_snapshot_shards"] == 1
    assert result["historical_fill_observations"] == 1
    assert result["historical_unique_fills"] == 1
    assert result["historical_fills_train_only"] is True
    assert result["snapshots_forward_evidence_allowed"] is False
    assert result["source_asset_inventory_count"] == 2
    assert result["source_asset_inventory_complete"] is True
    assert len(result["source_asset_inventory_sha256"]) == 64
    funding_diagnostic = result["leader_realized_funding_diagnostic"]
    assert funding_diagnostic["status"] == "UNMEASURABLE"
    assert funding_diagnostic["coverage_status"] == "OBSERVED_EVENTS_ONLY_NOT_PROVEN_COMPLETE"
    assert funding_diagnostic["copy_vault_follower_pnl_input"] is False
    assert funding_diagnostic["zero_cashflow_proven"] is False
    fill = json.loads((tmp_path / "workspace/runtime/data/vault_fills.jsonl").read_text())
    assert fill["vault"] == "0xabc" and fill["signe"] == 1 and fill["source"] == "REST_BACKFILL"
    book = json.loads((tmp_path / "workspace/runtime/data/copy_vault_l2_tape.jsonl").read_text())
    assert book["causal_observation"] is True
    assert book["bid"] == 99.0 and book["ask"] == 101.0
    assert book["source_dataset_id"] == "cv-l2-test"
    assert book["source_shard_sha256"] == l2_sha
    assert book["source_raw_sha256"] == hashlib.sha256(l2_payload.encode()).hexdigest()
    assert book["source_catalog_sha256"] == result["source_index_sha256"]
    assert book["source_quality_status"] == "SAFE"
    assert book["source_manifest_verified"] is True
    assert book["source_replay_compatible"] is True
    assert book["connection_id"] == "copy-l2-test"
    assert book["l2_gap_epoch"] == 0
    assert book["source_continuity_proven"] is True
    assert fill["source_catalog_sha256"] == result["source_index_sha256"]
    assert fill["source_quality_status"] == "SAFE"
    assert fill["source_manifest_verified"] is True
    assert fill["source_replay_compatible"] is True

    catalog_file = tmp_path / "catalog" / "DATA_INDEX.json"
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    manifest_file = tmp_path / index_rows[0]["manifest_path"]
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

    catalog["shards"][0].pop("validation_allowed")
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    _write_current_certificate_index(tmp_path)
    selected, catalog_fallback_audit = local_lab._verified_assets(recovery)
    assert len(selected) == 2
    assert catalog_fallback_audit["rejected_count"] == 0
    assert catalog_fallback_audit["catalog_validation_allowed_manifest_fallbacks"] == 1

    catalog["shards"][0]["validation_allowed"] = False
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    _write_current_certificate_index(tmp_path)
    selected, explicit_catalog_denial = local_lab._verified_assets(recovery)
    assert len(selected) == 1
    assert explicit_catalog_denial["rejected_count"] == 1
    assert any(
        "CATALOG_VALIDATION_NOT_ALLOWED" in item["reason"]
        for item in explicit_catalog_denial["rejected_sample"]
    )

    catalog["shards"][0]["validation_allowed"] = True
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    _write_current_certificate_index(tmp_path)
    manifest.pop("validation_allowed")
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    selected, rejected_manifest_audit = local_lab._verified_assets(recovery)
    assert len(selected) == 1
    assert rejected_manifest_audit["rejected_count"] == 1
    assert any(
        "SAFE_MANIFEST_VALIDATION_NOT_ALLOWED" in item["reason"]
        for item in rejected_manifest_audit["rejected_sample"]
    )

    catalog["shards"][0]["validation_allowed"] = True
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    manifest["validation_allowed"] = True
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    l2_manifest_file = tmp_path / index_rows[1]["manifest_path"]
    l2_manifest = json.loads(l2_manifest_file.read_text(encoding="utf-8"))
    l2_manifest["synchronization"]["heartbeat"]["received_count"] = 0
    l2_manifest_file.write_text(json.dumps(l2_manifest), encoding="utf-8")
    selected, missing_reply_audit = local_lab._verified_assets(recovery)
    assert len(selected) == 1
    assert missing_reply_audit["rejected_count"] == 1
    assert any(
        "SAFE_MANIFEST_HEARTBEAT_REPLY_MISSING" in item["reason"]
        for item in missing_reply_audit["rejected_sample"]
    )
    l2_manifest["synchronization"]["heartbeat"]["received_count"] = 1
    l2_manifest["synchronization"].pop("heartbeat")
    l2_manifest_file.write_text(json.dumps(l2_manifest), encoding="utf-8")
    selected, rejected_heartbeat_audit = local_lab._verified_assets(recovery)
    assert len(selected) == 2
    assert rejected_heartbeat_audit["rejected_count"] == 0
    assert rejected_heartbeat_audit["heartbeat_evidence_missing_dataset_ids"] == ["cv-l2-test"]

    incomplete_workspace = tmp_path / "workspace-no-heartbeat"
    incomplete = materialize_safe_workspace(recovery, incomplete_workspace)
    assert incomplete["status"] == "MORE_DATA"
    assert incomplete["data_complete"] is False
    assert incomplete["continuity_evidence_status"] == "UNPROVEN"
    assert incomplete["continuity_evidence_missing_shards"] == 1
    incomplete_book = json.loads(
        (incomplete_workspace / "runtime" / "data" / "copy_vault_l2_tape.jsonl")
        .read_text(encoding="utf-8")
    )
    assert incomplete_book["connection_id"] == "copy-l2-test"
    assert incomplete_book["l2_gap_epoch"] == 0
    assert incomplete_book["source_continuity_proven"] is False

    l2_manifest["integrity"]["gap_count"] = 1
    l2_manifest_file.write_text(json.dumps(l2_manifest), encoding="utf-8")
    selected, gap_rejected_audit = local_lab._verified_assets(recovery)
    assert len(selected) == 1
    assert gap_rejected_audit["rejected_count"] == 1
    assert any(
        "HISTORICAL_EXPLORATORY_HEARTBEAT_FALLBACK_INTEGRITY_UNPROVEN" in item["reason"]
        for item in gap_rejected_audit["rejected_sample"]
    )
    l2_manifest["integrity"]["gap_count"] = 0
    l2_manifest["synchronization"]["reconnect_delta"] = 1
    l2_manifest_file.write_text(json.dumps(l2_manifest), encoding="utf-8")
    selected, reconnect_rejected_audit = local_lab._verified_assets(recovery)
    assert len(selected) == 1
    assert reconnect_rejected_audit["rejected_count"] == 1
    assert any(
        "HISTORICAL_EXPLORATORY_HEARTBEAT_FALLBACK_INTEGRITY_UNPROVEN" in item["reason"]
        for item in reconnect_rejected_audit["rejected_sample"]
    )

def test_materialize_safe_workspace_rejects_unverified_asset(tmp_path: Path) -> None:
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    (recovery / "RESTORE_REPORT.json").write_text(json.dumps({
        "catalog_verification": {"profile": "replay-ready", "safe_catalog_shards": 1},
        "classification": {"missing_or_corrupt_rows": 0, "quarantined_shards": 0},
        "releases": [{"tag": "data-v2-campaign-copy-vault-x", "assets": [{
            "name": "bad.jsonl.gz", "size_bytes": 1, "sha256": "0" * 64,
            "status": "FAILED", "verification_status": "FAILED",
        }]}],
    }), encoding="utf-8")

    result = materialize_safe_workspace(recovery, tmp_path / "workspace")

    assert result["status"] == "UNMEASURABLE"
    assert result["verified_assets"] == 0


def test_materialize_distinguishes_verified_shards_from_rejected_payload_rows(
    tmp_path: Path, monkeypatch,
) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    shard = recovery / "usable" / "shards" / "release" / "l2.jsonl.gz"
    raw_payload = json.dumps({"channel": "unexpected", "data": {}}, separators=(",", ":"))
    wrapper = {
        "read_only": True,
        "real_execution": False,
        "raw_payload": raw_payload,
        "raw_sha256": hashlib.sha256(raw_payload.encode()).hexdigest(),
    }
    _write_gzip(shard, wrapper)
    audit = {
        "status": "SAFE_COMPLETE",
        "reason": None,
        "expected_safe_shards": 1,
        "missing_count": 0,
        "partial_rows_excluded": 0,
        "rejected_count": 0,
    }
    monkeypatch.setattr(
        local_lab,
        "_verified_assets",
        lambda _root, progress=None: ([(shard, {"family": "copy_vault_l2"})], audit),
    )

    result = materialize_safe_workspace(recovery, tmp_path / "workspace")

    assert result["status"] == "UNMEASURABLE"
    assert result["safe_catalog_status"] == "SAFE_COMPLETE"
    assert result["verified_assets"] == result["expected_safe_shards"] == 1
    assert result["missing_shards"] == 0
    assert result["reason"] == "SAFE_PAYLOAD_ROWS_REJECTED"
    assert result["payload_rejected_records"] == 1


def test_materialize_quarantines_un_l2_safe_mal_ordonne(tmp_path: Path, monkeypatch) -> None:
    recovery = tmp_path / "runtime" / "recovery" / "full"
    shard = recovery / "usable" / "shards" / "release" / "l2.jsonl.gz"
    raw_payload = json.dumps({
        "channel": "l2Book",
        "data": {
            "coin": "BTC", "time": 2_000,
            "levels": [
                [{"px": "99", "sz": "1"}, {"px": "100", "sz": "2"}],
                [{"px": "101", "sz": "1"}],
            ],
        },
    }, separators=(",", ":"))
    wrapper = {
        "read_only": True,
        "real_execution": False,
        "received_ts_ms": 2_010,
        "raw_payload": raw_payload,
        "raw_sha256": hashlib.sha256(raw_payload.encode()).hexdigest(),
    }
    _write_gzip(shard, wrapper)
    audit = {
        "status": "SAFE_COMPLETE", "reason": None,
        "expected_safe_shards": 1, "missing_count": 0,
        "partial_rows_excluded": 0, "rejected_count": 0,
    }
    monkeypatch.setattr(
        local_lab, "_verified_assets",
        lambda _root, progress=None: ([(shard, {"family": "copy_vault_l2"})], audit),
    )

    result = materialize_safe_workspace(recovery, tmp_path / "workspace")

    assert result["status"] == "UNMEASURABLE"
    assert result["payload_audit"]["INVALID_OR_NONCAUSAL_L2_REJECTED"] == 1
    assert result["unique_books"] == 0
    assert (tmp_path / "workspace/runtime/data/copy_vault_l2_tape.jsonl").read_text() == ""


def test_frozen_candidate_history_is_append_only_and_idempotent(tmp_path: Path) -> None:
    economic = {
        "freeze_created": True,
        "economically_proven": False,
        "status": "PROMISING",
        "selected_candidate": {"freeze": {"campaign_id": "candidate-1"}},
        "validation": {"daily_mean_net_pnl_usd": 2.5},
    }
    current = {"validation": {"daily_mean_net_pnl_usd": 1.0}}

    first = record_frozen_candidate(tmp_path, "run-1", economic, current)
    second = record_frozen_candidate(tmp_path, "run-1", economic, current)

    assert first == second
    history = load_improvement_history(tmp_path)
    assert len(history) == 1
    assert history[0]["candidate_daily_net_usd"] is None
    assert history[0]["baseline_daily_net_usd"] is None
    assert history[0]["improvement_usd_per_day"] is None
    assert history[0]["classification"] == "CANDIDATE_FROZEN_NOT_COMPARABLE"
    immutable = tmp_path / "runtime/codex_research/copy_vault_improvements/entries/run-1.json"
    assert immutable.is_file()


def test_frozen_candidate_ne_fabrique_pas_un_ecart_depuis_deux_moyennes_non_appariees(
    tmp_path: Path,
) -> None:
    candidate = {
        "freeze_created": True,
        "economically_proven": False,
        "status": "PROMISING",
        "selected_candidate": {"freeze": {"campaign_id": "candidate-unpaired"}},
        "validation": {"daily_mean_net_pnl_usd": 8.0},
    }
    baseline = {"validation": {"daily_mean_net_pnl_usd": 1.0}}

    saved = record_frozen_candidate(
        tmp_path, "unpaired-run", candidate, baseline
    )

    assert saved is not None
    assert saved["comparison_segment"] is None
    assert saved["improvement_usd_per_day"] is None
    assert saved["paired_comparison"]["status"] == "UNMEASURABLE"
    assert saved["paired_comparison"]["reason"] == "MATCHED_COMPARISON_CONTRACT_MISSING"


def test_frozen_candidate_enregistre_une_comparaison_train_exactement_appariee(
    tmp_path: Path,
) -> None:
    day_ms = 86_400_000
    days = [1_782_691_200_000 + offset * day_ms for offset in range(3)]
    start_ms, end_ms = days[0], days[-1] + day_ms

    def segment(values: list[str]) -> dict[str, object]:
        return {
            "start_ms": start_ms,
            "end_ms": end_ms,
            "eligible": True,
            "economic_valuation_status": "MEASURED_OR_NO_SETTLEMENT",
            "paper_read_only": True,
            "real_execution": False,
            "funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"},
            "calendar_day_statistics": {
                "status": "MEASURABLE",
                "calendar_day_count": len(days),
                "calendar_day_starts_ms": days,
                "calendar_day_net_pnl_usd_exact_decimal": values,
            },
        }

    baseline_train = segment(["0", "0", "0"])
    candidate_train = segment(["1", "2", "3"])
    contract = local_lab._paired_train_comparison_contract(
        baseline_train,
        candidate_train,
        source_catalog_sha256="a" * 64,
        source_asset_inventory_sha256="b" * 64,
        selection_digest="c" * 64,
        engine_source_sha256="d" * 64,
        trial_count=7,
    )
    assert contract is not None
    baseline_parameters = {"probe_notional_usd": 1}
    candidate_parameters = {"probe_notional_usd": 2}
    baseline_parameters_sha256 = local_lab.parameter_hash(baseline_parameters)
    candidate_parameters_sha256 = local_lab.parameter_hash(candidate_parameters)
    baseline = {
        "train": baseline_train,
        "comparison_contracts": {"train": contract},
        "comparison_strategy_parameters": baseline_parameters,
        "comparison_strategy_parameters_sha256": baseline_parameters_sha256,
    }
    candidate = {
        "freeze_created": True,
        "economically_proven": False,
        "status": "PROMISING",
        "selected_candidate": {
            "freeze": {
                "campaign_id": "candidate-paired",
                "parameters": candidate_parameters,
                "parameters_sha256": candidate_parameters_sha256,
            }
        },
        "train": candidate_train,
        "comparison_contracts": {"train": contract},
        "comparison_strategy_parameters": candidate_parameters,
        "comparison_strategy_parameters_sha256": candidate_parameters_sha256,
        "paper_capital_usd": PAPER_CAPITAL_USD,
        "paper_read_only": True,
        "real_execution": False,
    }

    saved = record_frozen_candidate(tmp_path, "paired-run", candidate, baseline)

    assert saved is not None
    assert saved["paired_comparison"]["status"] == "PAIRED_TRAIN_EXPLORATORY"
    assert saved["paired_comparison"]["promotion_eligible"] is False
    assert saved["comparison_segment"] == "train"
    assert saved["improvement_usd_per_day_exact_decimal"] == "2"
    assert saved["classification"] == "CANDIDATE_FROZEN_TRAIN_PAIRED_EXPLORATORY_UPLIFT"
    altered_candidate = {
        **candidate,
        "comparison_strategy_parameters": {"probe_notional_usd": 3},
    }
    invalid_receipt = local_lab._paired_daily_comparison_receipt(
        baseline, altered_candidate
    )
    assert invalid_receipt["status"] == "UNMEASURABLE"
    assert invalid_receipt["reason"] == "MATCHED_COMPARISON_STRATEGY_IDENTITY_INVALID"


def test_frozen_candidate_appairage_refuse_un_modele_de_couts_different(
    tmp_path: Path,
) -> None:
    day_ms = 86_400_000
    days = [1_782_691_200_000 + offset * day_ms for offset in range(2)]
    start_ms, end_ms = days[0], days[-1] + day_ms
    stats = {
        "status": "MEASURABLE",
        "calendar_day_count": len(days),
        "calendar_day_starts_ms": days,
        "calendar_day_net_pnl_usd_exact_decimal": ["0", "0"],
    }

    def segment() -> dict[str, object]:
        return {
            "start_ms": start_ms,
            "end_ms": end_ms,
            "eligible": True,
            "economic_valuation_status": "MEASURED_OR_NO_SETTLEMENT",
            "paper_read_only": True,
            "real_execution": False,
            "funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED"},
            "calendar_day_statistics": dict(stats),
        }

    contract = local_lab._paired_train_comparison_contract(
        segment(), segment(),
        source_catalog_sha256="1" * 64,
        source_asset_inventory_sha256="2" * 64,
        selection_digest="3" * 64,
        engine_source_sha256="4" * 64,
        trial_count=3,
    )
    assert contract is not None
    baseline_contract = dict(contract)
    candidate_contract = {**contract, "cost_model_sha256": "5" * 64}
    baseline = {
        "train": segment(),
        "comparison_contracts": {"train": baseline_contract},
        "comparison_strategy_parameters_sha256": "6" * 64,
    }
    candidate = {
        "freeze_created": True,
        "economically_proven": False,
        "status": "PROMISING",
        "selected_candidate": {"freeze": {"campaign_id": "cost-mismatch"}},
        "train": segment(),
        "comparison_contracts": {"train": candidate_contract},
        "comparison_strategy_parameters_sha256": "7" * 64,
    }

    saved = record_frozen_candidate(tmp_path, "cost-mismatch-run", candidate, baseline)

    assert saved is not None
    assert saved["comparison_segment"] is None
    assert saved["improvement_usd_per_day"] is None
    assert saved["paired_comparison"]["reason"] == "MATCHED_COMPARISON_CONTRACT_MISMATCH"


def test_appairage_ne_fait_pas_confiance_a_un_digest_forward_autodeclare() -> None:
    day_ms = 86_400_000
    days = [1_782_691_200_000, 1_782_777_600_000]
    contract = {
        "schema_version": "hypersmart.copy_vault_paired_daily_contract.v1",
        "segment": "forward",
        "dataset_identity_sha256": "1" * 64,
        "engine_source_sha256": "2" * 64,
        "cost_model_sha256": "3" * 64,
        "execution_model_sha256": "4" * 64,
        "calendar_day_starts_ms_sha256": local_lab._canonical_json_sha256(days),
        "window_start_ms": days[0],
        "window_end_ms": days[-1] + day_ms,
        "trial_count": 1,
        "paper_capital_usd": PAPER_CAPITAL_USD,
        "paper_leverage": 1,
        "promotion_eligible": False,
        "observation_mode": "DIRECT_LIVE_PAPER",
        "observed_live": True,
        "forward_receipt_sha256": "5" * 64,
    }
    segment = {
        "start_ms": contract["window_start_ms"],
        "end_ms": contract["window_end_ms"],
        "eligible": True,
        "heldout_evaluated": True,
        "retuned_on_heldout": False,
        "economic_valuation_status": "MEASURED_OR_NO_SETTLEMENT",
        "paper_read_only": True,
        "real_execution": False,
        "funding_receipt": {"status": "MEASURED"},
    }
    baseline = {
        "forward": segment,
        "comparison_contracts": {"forward": contract},
        "comparison_strategy_parameters_sha256": "6" * 64,
    }
    candidate = {
        "forward": segment,
        "comparison_contracts": {"forward": contract},
        "comparison_strategy_parameters_sha256": "7" * 64,
    }

    receipt = local_lab._paired_daily_comparison_receipt(baseline, candidate)

    assert receipt["status"] == "UNMEASURABLE"
    assert receipt["reason"] == "MATCHED_COMPARISON_FORWARD_NOT_AUTHENTICATED"
    assert receipt["promotion_eligible"] is False


def test_restoration_snapshot_is_ready_only_with_complete_lineage() -> None:
    campaign_config = {
        "schema": "hypersmart.copy_vault_search_config.v1",
        "family": "copy_vault",
        "proposal_seed": 0,
        "temporal_windows": {"train_start_ms": 10, "train_end_ms": 20},
    }
    complete = {
        "selection_digest": "0" * 64,
        "engine_source_sha256": "a" * 64,
        "campaign_config_sha256": local_lab._canonical_json_sha256(campaign_config),
        "campaign_config": campaign_config,
        "source_catalog_sha256": "c" * 64,
        "source_asset_inventory_sha256": "d" * 64,
        "source_asset_inventory_count": 2,
        "proposal_seed": 0,
        # IMPORTE : le code compare au capital DU CONTRAT. Recopier 350 rendait l'instantane
        # incomplet (UNMEASURABLE) des que le contrat est passe a 100 -- et le code avait raison.
        "paper_capital_usd": PAPER_CAPITAL_USD,
        "global_trial_count": 7,
        "temporal_windows": {"train_start_ms": 10, "train_end_ms": 20},
        "trial_number": 7,
        "selected_candidate": {
            "freeze": {
                "campaign_id": "candidate-1",
                "parameters": {"core_notional_usd": 20.0},
                "parameters_sha256": local_lab.parameter_hash({"core_notional_usd": 20.0}),
            }
        },
        "attempt_receipt_sha256": "e" * 64,
        "trial_receipt_sha256": "f" * 64,
        "ledger": [{"time_ms": 10, "delta_usd": "1.25"}],
        "equity": [{"time_ms": 10, "equity_usd": "201.25"}],
        "costs": {"fees_usd": "0.10", "spread_usd": "0.05"},
        "metrics": {"daily_mean_net_pnl_usd": "1.10"},
        "tests": {"pytest": "209 passed"},
        "report": {"path": "runtime/reports/candidate.json", "sha256": "1" * 64},
        "restoration_receipt": {"status": "RESTORABLE", "sha256": "2" * 64},
    }

    snapshot = local_lab._build_restoration_snapshot(complete)

    assert snapshot["restoration_status"] == "READY"
    assert snapshot["restoration_missing_requirements"] == []
    assert snapshot["lineage"]["engine_source_sha256"] == "a" * 64
    assert snapshot["lineage"]["selection_digest"] == "0" * 64
    assert snapshot["trial_accounting"]["trial_number"] == 7
    assert snapshot["search"]["global_trial_count"] == 7
    assert snapshot["search"]["campaign_config"] == campaign_config
    assert snapshot["candidate_freeze"]["freeze"]["parameters_sha256"] == local_lab.parameter_hash(
        {"core_notional_usd": 20.0}
    )
    assert len(snapshot["artifacts_sha256"]["ledger"]) == 64
    assert len(snapshot["artifacts_sha256"]["report"]) == 64
    assert len(snapshot["restoration_snapshot_sha256"]) == 64


def test_restoration_snapshot_stays_unmeasurable_when_evidence_is_missing() -> None:
    snapshot = local_lab._build_restoration_snapshot({
        "engine_source_sha256": "a" * 64,
        "campaign_config_sha256": "b" * 64,
        "source_catalog_sha256": "c" * 64,
        "source_asset_inventory_sha256": "d" * 64,
        "proposal_seed": 0,
        "temporal_windows": {"train_start_ms": 10, "train_end_ms": 20},
        "trial_number": 7,
    })

    assert snapshot["restoration_status"] == "UNMEASURABLE"
    assert "LEDGER" in snapshot["restoration_missing_requirements"]
    assert "REPORT" in snapshot["restoration_missing_requirements"]


def test_restoration_snapshot_rejects_noncanonical_artifacts() -> None:
    result = {
        "selection_digest": "0" * 64,
        "engine_source_sha256": "a" * 64,
        "campaign_config_sha256": "b" * 64,
        "source_catalog_sha256": "c" * 64,
        "source_asset_inventory_sha256": "d" * 64,
        "source_asset_inventory_count": 1,
        "proposal_seed": 0,
        "paper_capital_usd": 200.0,
        "global_trial_count": 1,
        "temporal_windows": {"train_start_ms": 10, "train_end_ms": 20},
        "trial_number": 1,
        "selected_candidate": {
            "freeze": {
                "parameters": {"core_notional_usd": 20.0},
                "parameters_sha256": local_lab.parameter_hash({"core_notional_usd": 20.0}),
            }
        },
        "attempt_receipt_sha256": "e" * 64,
        "trial_receipt_sha256": "f" * 64,
        "ledger": [{"time_ms": 10, "delta_usd": "1.25"}],
        "equity": [{"time_ms": 10, "equity_usd": "201.25"}],
        "costs": {"fees_usd": "0.10"},
        "metrics": {"daily_mean_net_pnl_usd": float("nan")},
        "tests": {"pytest": "1 passed"},
        "report": {"path": "report.json"},
        "restoration_receipt": {"status": "RESTORABLE"},
    }

    snapshot = local_lab._build_restoration_snapshot(result)

    assert snapshot["restoration_status"] == "UNMEASURABLE"
    assert "METRICS_NOT_CANONICAL" in snapshot["restoration_missing_requirements"]
    assert "metrics" not in snapshot["artifacts_sha256"]


def test_train_freeze_bridges_durable_artifacts_without_fabricating_external_proof(
    tmp_path: Path,
) -> None:
    artifacts = local_lab._restoration_artifacts_from_train(
        trial={
            "schema": "hypersmart.copy_vault_local_trial.v2",
            "trial_number": 3,
            "selection_digest": "0" * 64,
            "parameter_signature": "1" * 64,
        },
        train={
            "eligible": True,
            "daily_mean_net_pnl_usd": 1.5,
            "active_day_mean_net_pnl_usd": 1.5,
            "daily_mean_net_pnl_scope": "COMPLETE_UTC_CALENDAR_DAYS",
            "statistics": {
                "daily_net_pnl_usd": [1.5],
                "daily_net_pnl_usd_exact_decimal": ["1.5"],
            },
            "trades": [{
                "fees_usd": 0.1,
                "spread_cost_usd": 0.2,
                "slippage_cost_usd": 0.3,
                "latency_cost_usd": 0.4,
                "net_pnl_usd": 1.5,
            }],
        },
        trial_path=tmp_path / "TRIALS.jsonl",
        attempt_path=tmp_path / "ATTEMPTS.jsonl",
        checkpoint_path=tmp_path / "CHECKPOINT.json",
        freeze={},
    )

    assert set(("ledger", "equity", "costs", "metrics")) <= set(artifacts)
    assert artifacts["tests"]["status"] == "NOT_RUN"
    assert artifacts["restoration_receipt"]["status"] == "NOT_EXECUTED"
    assert artifacts["ledger"]["trial_row"]["trial_number"] == 3
    assert artifacts["costs"]["rows"][0]["fees_usd"] == 0.1


def test_automatic_train_receipts_remain_fail_closed_until_external_evidence() -> None:
    result = {
        "selection_digest": "0" * 64,
        "engine_source_sha256": "a" * 64,
        "campaign_config_sha256": "b" * 64,
        "campaign_config": {"schema": "hypersmart.copy_vault_search_config.v1"},
        "source_catalog_sha256": "c" * 64,
        "source_asset_inventory_sha256": "d" * 64,
        "source_asset_inventory_count": 1,
        "proposal_seed": 0,
        "paper_capital_usd": 200.0,
        "global_trial_count": 1,
        "temporal_windows": {"train_start_ms": 10, "train_end_ms": 20},
        "trial_number": 1,
        "selected_candidate": {
            "freeze": {
                "parameters": {"core_notional_usd": 20.0},
                "parameters_sha256": local_lab.parameter_hash(
                    {"core_notional_usd": 20.0}
                ),
            }
        },
        "attempt_receipt_sha256": "e" * 64,
        "trial_receipt_sha256": "f" * 64,
        "ledger": {"rows": []},
        "equity": {"rows": []},
        "costs": {"rows": []},
        "metrics": {"status": "TRAIN_ONLY"},
        "tests": {
            "schema": "hypersmart.copy_vault_train_test_reference.v1",
            "status": "NOT_RUN",
        },
        "report": {"path": "train-report.json"},
        "restoration_receipt": {
            "schema": "hypersmart.copy_vault_restoration_receipt.v1",
            "status": "NOT_EXECUTED",
        },
    }

    snapshot = local_lab._build_restoration_snapshot(result)

    assert snapshot["restoration_status"] == "UNMEASURABLE"
    assert "TESTS_NOT_VERIFIED" in snapshot["restoration_missing_requirements"]
    assert "RESTORATION_NOT_VERIFIED" in snapshot["restoration_missing_requirements"]
    assert snapshot["artifacts"]["tests"]["status"] == "NOT_RUN"
    assert snapshot["artifacts"]["restoration_receipt"]["status"] == "NOT_EXECUTED"
    assert len(snapshot["artifacts_sha256"]["tests"]) == 64
    assert len(snapshot["artifacts_sha256"]["restoration_receipt"]) == 64


def test_improvement_history_rejects_malformed_rows_instead_of_hiding_them(tmp_path: Path) -> None:
    ledger = tmp_path / "runtime/codex_research/copy_vault_improvements/HISTORY.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(
        '{"schema_version":"hypersmart.copy_vault_local_improvement.v1","run_id":"legacy-1"}\n'
        "{bad json}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="HISTORY_JSON_INVALID line 2"):
        load_improvement_history(tmp_path)


def test_improvement_history_chains_new_receipts_and_preserves_legacy_prefix(tmp_path: Path) -> None:
    registry = tmp_path / "runtime/codex_research/copy_vault_improvements"
    registry.mkdir(parents=True)
    legacy = {
        "schema_version": "hypersmart.copy_vault_local_improvement.v1",
        "run_id": "legacy-run",
        "classification": "CANDIDATE_FROZEN_NO_IMPROVEMENT",
    }
    ledger = registry / "HISTORY.jsonl"
    ledger.write_text(json.dumps(legacy, sort_keys=True) + "\n", encoding="utf-8")
    economic = {
        "freeze_created": True,
        "economically_proven": False,
        "status": "PROMISING",
        "selected_candidate": {"freeze": {"campaign_id": "candidate-2"}},
        "validation": {"daily_mean_net_pnl_usd": 2.5},
        "engine_source_sha256": "a" * 64,
        "campaign_config_sha256": "b" * 64,
        "source_asset_inventory_sha256": "c" * 64,
        "proposal_method": "HALTON_RADICAL_INVERSE_V1",
        "proposal_seed": 0,
        "temporal_windows": {"train_start_ms": 10, "train_end_ms": 20},
        "attempt_receipt_sha256": "d" * 64,
    }

    saved = record_frozen_candidate(
        tmp_path, "run-2", economic, {"validation": {"daily_mean_net_pnl_usd": 1.0}}
    )

    history = load_improvement_history(tmp_path)
    assert len(history) == 2
    assert history[0] == legacy
    assert saved["schema_version"] == "hypersmart.copy_vault_local_improvement.v2"
    assert saved["previous_receipt_sha256"] == local_lab._canonical_json_sha256(legacy)
    assert len(saved["receipt_sha256"]) == 64
    assert saved["engine_source_sha256"] == "a" * 64
    assert saved["campaign_config_sha256"] == "b" * 64
    assert saved["source_asset_inventory_sha256"] == "c" * 64
    assert saved["attempt_receipt_sha256"] == "d" * 64

    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    rows[1]["classification"] = "TAMPERED"
    ledger.write_text("\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="COPY_VAULT_IMPROVEMENT_HISTORY_RECEIPT_HASH_MISMATCH line 2"):
        load_improvement_history(tmp_path)


def test_champion_requires_full_proof_and_never_downgrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def candidate(run_id: str, daily_net: float, *, complete_proof: bool = True) -> dict:
        frozen_at_ms = int(local_lab.datetime.now(local_lab.UTC).timestamp() * 1000) - 1_000
        parameters = {"overshoot_seuil_bps": 100.0}
        freeze = {
            "campaign_id": run_id,
            "frozen_at_ms": frozen_at_ms,
            "parameters": parameters,
            "parameters_sha256": local_lab.parameter_hash(parameters),
        }
        digests = {
            "selection_digest": "a" * 64,
            "source_asset_inventory_sha256": "b" * 64,
            "source_catalog_sha256": "e" * 64,
            "engine_source_sha256": local_lab._campaign_engine_source_sha256(
                local_lab._load_pipeline()
            ),
            "campaign_config_sha256": "d" * 64,
        }
        receipt = {
            "schema_version": "hypersmart.copy_vault_live_forward_receipt.v1",
            "status": "PROVEN",
            "source": "COLLECTOR_FORWARD_PAPER",
            "observation_mode": "DIRECT_LIVE_PAPER",
            "observed_live": True,
            "paper_read_only": True,
            "real_execution": False,
            "candidate_id": run_id,
            "parameters_sha256": freeze["parameters_sha256"],
            "frozen_at_ms": frozen_at_ms,
            "first_observed_at_ms": frozen_at_ms + 1,
            "last_observed_at_ms": frozen_at_ms + 100,
            "observation_count": 4,
            "expires_at_ms": int(local_lab.datetime.now(local_lab.UTC).timestamp() * 1000)
            + 86_400_000,
            **digests,
        }
        receipt["receipt_sha256"] = local_lab._canonical_json_sha256(receipt)
        result = {
            "freeze_created": True,
            "economically_proven": True,
            "status": "PROVEN",
            "heldout_evaluated": True,
            "paper_read_only": True,
            "real_execution": False,
            "data_complete": True,
            # IMPORTE : le code compare au capital DU CONTRAT. Recopier 350 rendait l'instantane
        # incomplet (UNMEASURABLE) des que le contrat est passe a 100 -- et le code avait raison.
        "paper_capital_usd": PAPER_CAPITAL_USD,
            "selected_candidate": {"freeze": freeze},
            **digests,
            "forward_observation_receipt": receipt,
            "validation": {"daily_mean_net_pnl_usd": daily_net},
            "oos": {"daily_mean_net_pnl_usd": daily_net},
            "forward": {
                "daily_mean_net_pnl_usd": daily_net,
                "observed_live": True,
                "observation_mode": "DIRECT_LIVE_PAPER",
                "receipt_sha256": receipt["receipt_sha256"],
            },
        }
        for segment in ("validation", "oos", "forward"):
            result[segment].update({
                "eligible": True,
                "heldout_evaluated": complete_proof,
                "retuned_on_heldout": False,
            })
        return result

    # A well-formed digest proves integrity of the supplied mapping, not who
    # observed or emitted it. No trusted live-forward producer is connected yet.
    self_attested = candidate("self-attested", 4.0)
    assert local_lab._has_complete_economic_proof(self_attested) is False

    current = {"forward": {"daily_mean_net_pnl_usd": 1.0}}
    first = record_frozen_candidate(tmp_path, "proven-1", candidate("1", 3.0), current)
    champion_path = (
        tmp_path / "runtime/codex_research/copy_vault_improvements/CURRENT_CHAMPION.json"
    )
    assert first is not None
    assert first["economically_proven"] is False
    assert first["candidate_status"] == "MORE_DATA"
    assert first["proof_block_reason"] == "NO_AUTHENTICATED_LIVE_FORWARD_PAPER_RECEIPT"
    assert first["lifecycle_status"] == "CANDIDATE_FROZEN"
    assert not champion_path.exists()
    assert not (tmp_path / "runtime" / "champion_deploye.json").exists()
    assert local_lab.charger_champion_deploye(tmp_path) is None
    monkeypatch.setenv("HL_APPLY_CHAMPION", "1")
    assert local_lab.charger_champion_deploye(tmp_path) is None

    second = record_frozen_candidate(tmp_path, "candidate-2", candidate("2", 2.0), current)
    assert second is not None
    assert second["economically_proven"] is False
    assert not champion_path.exists()
    forged = candidate("forged", 4.0, complete_proof=False)
    forged.pop("paper_read_only")
    record_frozen_candidate(tmp_path, "forged", forged, current)
    assert not champion_path.exists()


def test_historic_forward_segment_without_live_receipt_is_not_economic_proof() -> None:
    result = {
        "economically_proven": True,
        "status": "PROVEN",
        "heldout_evaluated": True,
        "paper_read_only": True,
        "real_execution": False,
        "data_complete": True,
        "paper_capital_usd": PAPER_CAPITAL_USD,
        "validation": {
            "eligible": True, "heldout_evaluated": True,
            "retuned_on_heldout": False,
        },
        "oos": {
            "eligible": True, "heldout_evaluated": True,
            "retuned_on_heldout": False,
        },
        # Ce statut peut provenir d'un replay de données historiques post-gel.
        "forward": {
            "eligible": True, "heldout_evaluated": True,
            "retuned_on_heldout": False,
        },
    }

    assert local_lab._has_complete_economic_proof(result) is False


def test_unproven_candidate_is_archived_without_creating_a_champion(tmp_path: Path) -> None:
    candidate = {
        "freeze_created": True,
        "economically_proven": False,
        "status": "PROMISING",
        "selected_candidate": {"freeze": {"campaign_id": "unproven-1"}},
        "comparison": {"improvement": 0.4, "trial_count": 17},
    }

    saved = record_frozen_candidate(tmp_path, "unproven-1", candidate, {})

    assert saved is not None
    assert saved["economically_proven"] is False
    assert saved["candidate_status"] == "PROMISING"
    assert saved["classification"] != "ECONOMICALLY_PROVEN_IMPROVEMENT"
    assert load_improvement_history(tmp_path) == [saved]
    assert not (
        tmp_path / "runtime/codex_research/copy_vault_improvements/CURRENT_CHAMPION.json"
    ).exists()


def test_record_frozen_candidate_rejects_unsafe_run_id_before_writing(tmp_path: Path) -> None:
    economic = {
        "freeze_created": True,
        "economically_proven": False,
        "selected_candidate": {"freeze": {"campaign_id": "candidate-1"}},
    }

    with pytest.raises(ValueError, match="COPY_VAULT_IMPROVEMENT_RUN_ID_INVALID"):
        record_frozen_candidate(tmp_path, "..\\..\\escape", economic, {})

    assert not (tmp_path.parent / "escape.json").exists()


def test_historical_train_proxy_scales_to_contract_capital_without_claiming_proof(
    tmp_path: Path,
) -> None:
    relative = "runtime/reports/train.json"
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        "heldout_evaluated": False,
        "paper_read_only": True,
        "real_execution": False,
        "selected": {
            "core_maximum_notional_usd": 600.0,
            "probe_notional_usd": 75.0,
            "daily_mean_net_pnl_usd": 6.75,
            "statistics": {
                "daily_mean_lcb_usd": 3.375,
                "sample_count": 8,
                "distinct_days": 4,
            },
        },
    }), encoding="utf-8")

    proxy = _historical_train_proxy(tmp_path, {"train_report": relative})

    assert proxy is not None
    assert proxy["method"] == f"LINEAR_SCALE_OF_LAST_V21_TRAIN_RESULT_TO_{PAPER_CAPITAL_USD:g}_USD"
    # LA RELATION, pas une valeur calculee a la main. Le proxy met a l'echelle du capital :
    # `scale = PAPER_CAPITAL_USD / exposure`, ou l'exposition vient de la fixture (cœur +
    # sonde). Figer 3.5 revenait a tester le capital d'hier ; recalculer 100/100 revenait a
    # re-deviner l'exposition. On verifie ce que le proxy PROMET : chaque grandeur mise a
    # l'echelle vaut son originale multipliee par le facteur publie.
    echelle = proxy["scale"]
    assert echelle == pytest.approx(PAPER_CAPITAL_USD / 675.0), "capital / (600 + 75)"
    assert proxy["daily_net_usd"] == pytest.approx(proxy["original_daily_net_usd"] * echelle)
    assert proxy["conservative_lcb_usd_per_day"] == pytest.approx(3.375 * echelle)
    assert proxy["economically_proven"] is False


def test_historical_trade_replay_runs_deep_stress_matrix(tmp_path: Path) -> None:
    target = tmp_path / "runtime/reports/economic_campaigns/research_vnext/copy_vault_v21_entry_capacity_daily_lock_train.json"
    target.parent.mkdir(parents=True)
    trades = []
    for index in range(8):
        trades.append({
            "trade_id": f"t{index}", "exit_ts_ms": (index // 2 + 1) * 86_400_000,
            "net_pnl_usd": 1.0 + index, "gross_pnl_usd": 1.4 + index,
            "fees_usd": 0.2, "spread_cost_usd": 0.1,
            "slippage_cost_usd": 0.05, "latency_cost_usd": 0.05,
            "regime_reference_spread_bps": float(index + 1),
            "signed_reference_depth_imbalance": index / 10,
            "observed_latency_ms": 60_000 + index,
            "first_fill_leader_notional_usd": 100 + index,
            "entry_capacity_usd": 200 + index * 25,
            "liquidatable_net": True,
        })
    target.write_text(json.dumps({
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE", "heldout_evaluated": False,
        "paper_read_only": True, "real_execution": False,
        "selected": {
            "eligible": True, "core_maximum_notional_usd": 600.0,
            "probe_notional_usd": 75.0, "trades": trades,
            "statistics": {"sample_count": 8, "distinct_days": 4},
        },
    }), encoding="utf-8")

    result = run_historical_trade_replay(tmp_path, bootstrap_samples=100)
    repeated = run_historical_trade_replay(tmp_path, bootstrap_samples=100)
    serialized = json.dumps(
        result, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    repeated_serialized = json.dumps(
        repeated, sort_keys=True, separators=(",", ":"), allow_nan=False
    )

    assert result["status"] == "COMPLETED_EXPLORATORY"
    assert result["trial_count"] >= 10_000
    assert result["mechanism_count"] >= 5
    assert result["source_trade_count"] == 8
    assert result["baseline"]["daily_net_pnl_usd"] is not None
    assert result["economically_proven"] is False
    assert serialized == repeated_serialized


def test_historical_replay_does_not_round_a_below_target_net_up(tmp_path: Path) -> None:
    target = tmp_path / "runtime/reports/economic_campaigns/research_vnext/copy_vault_v21_entry_capacity_daily_lock_train.json"
    target.parent.mkdir(parents=True)
    trades = []
    for index in range(8):
        trades.append({
            "trade_id": f"precision-{index}",
            "exit_ts_ms": 86_400_001 + index,
            "net_pnl_usd": "1.2499999999875",
            "gross_pnl_usd": "1.6499999999875",
            "fees_usd": "0.1",
            "spread_cost_usd": "0.1",
            "slippage_cost_usd": "0.1",
            "latency_cost_usd": "0.1",
            "regime_reference_spread_bps": index + 1,
            "signed_reference_depth_imbalance": index / 10,
            "observed_latency_ms": 60_000 + index,
            "first_fill_leader_notional_usd": 100 + index,
            "entry_capacity_usd": 200 + index * 25,
            "liquidatable_net": True,
        })
    target.write_text(json.dumps({
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        "heldout_evaluated": False,
        "paper_read_only": True,
        "real_execution": False,
        "selected": {
            "eligible": True,
            "core_maximum_notional_usd": 625.0,
            "probe_notional_usd": 75.0,
            "trades": trades,
        },
    }), encoding="utf-8")

    result = run_historical_trade_replay(tmp_path, bootstrap_samples=100)

    assert result["baseline"]["daily_net_pnl_usd"] < 5.0
    assert result["baseline"]["total_net_pnl_usd"] < 5.0
    assert result["baseline"]["bootstrap_p05_usd_per_day"] < 5.0
    assert Decimal(result["baseline"]["bootstrap_p05_usd_per_day_exact_decimal"]) < 5
    assert result["improvement_found"] is False


# ---- pourquoi le split est impossible (mesure du 21/11/2026 : 23 tranches, 0 candidat)
def test_le_refus_du_split_DISTINGUE_ma_decoupe_d_un_defaut_de_donnees():
    """`TEMPORAL_SPLIT_INVALID_AFTER_PURGE` sans chiffres laissait `MORE_DATA` accuser le
    corpus. Deux causes tres differentes etaient indistinguables :

    * une FENETRE plus etroite que l'unite de decoupe du split (`_bounds` compte des jours
      UTC : une tranche de 4 h ne peut jamais en porter six) -- faute de conception ;
    * un split reellement VIDE apres la purge anti-fuite -- defaut de donnees.

    Mesure : une conduite de 23 tranches de 4 a 26 h a rendu 23 fois MORE_DATA et
    **0 candidat essaye** en 2 h 17, avec 34 863 metaordres et 680 896 lignes de carnet
    dans la seule premiere tranche. La donnee n'y etait pour rien.
    """
    from hl_observer.backtesting.copy_vault_local_lab import _diagnostic_du_split
    jour = 86_400_000
    # La tranche reelle qui a echoue : 4 h, 1 jour UTC, 6 requis.
    etroite = _diagnostic_du_split([1_794_528_000_000 + i * 600_000 for i in range(24)],
                                   seuil_jours=6)
    assert etroite["motif"] == "FENETRE_PLUS_ETROITE_QUE_L_UNITE_DE_DECOUPE"
    assert etroite["jours_distincts"] == 1
    assert etroite["jours_requis"] == 6
    assert etroite["jours_possibles_dans_la_fenetre"] == 1, "la fenetre ne PEUT pas en porter 6"
    # Huit jours pleins : la fenetre suffit, donc la cause est ailleurs.
    large = _diagnostic_du_split([1_794_528_000_000 + i * (jour // 3) for i in range(24)],
                                 seuil_jours=6)
    assert large["motif"] == "SPLIT_VIDE_APRES_PURGE"
    assert large["jours_distincts"] >= 6
    # Rien de lisible n'est pas << pas assez de jours >>.
    assert _diagnostic_du_split([], seuil_jours=6)["motif"] == "AUCUN_HORODATAGE_LISIBLE"


def test_le_diagnostic_du_split_refuse_les_horodatages_non_entiers():
    """Un `"1794528000000"` compte pour un jour s'il passe : la mesure deviendrait fausse."""
    from hl_observer.backtesting.copy_vault_local_lab import _diagnostic_du_split
    d = _diagnostic_du_split(["1794528000000", None, True, -5, 0], seuil_jours=6)
    assert d["jours_distincts"] == 0
    assert d["motif"] == "AUCUN_HORODATAGE_LISIBLE"


def test_une_fenetre_LARGE_mais_trouee_n_est_pas_une_fenetre_etroite():
    """Cas qui separe les deux faits -- et que mes premiers tests confondaient.

    Une injection l'a prouve : remplacer `jours_possibles_dans_la_fenetre` par le simple
    nombre de jours OBSERVES passait mes tests, parce qu'aucun cas ne les distinguait.
    Or la distinction est tout l'objet du diagnostic :

    * fenetre de 4 h           -> elle ne PEUT pas porter 6 jours : erreur de conception ;
    * fenetre de 8 j, 2 jours observes -> elle peut, mais le signal manque : TROU de donnees.

    Les confondre renverrait a l'ambiguite que ce diagnostic existe pour lever.
    """
    from hl_observer.backtesting.copy_vault_local_lab import _diagnostic_du_split
    jour = 86_400_000
    debut = 1_794_528_000_000
    # Du signal le premier jour et le huitieme SEULEMENT : la fenetre est large, pas pleine.
    trouee = [debut + i * 600_000 for i in range(5)] + [debut + 7 * jour + i * 600_000
                                                        for i in range(5)]
    d = _diagnostic_du_split(trouee, seuil_jours=6)
    assert d["jours_distincts"] == 2
    assert d["jours_possibles_dans_la_fenetre"] == 8, "la fenetre POUVAIT porter 8 jours"
    assert d["jours_possibles_dans_la_fenetre"] != d["jours_distincts"]
    assert d["motif"] == "JOURS_UTC_INSUFFISANTS_DANS_LA_FENETRE"
    assert d["etendue_h"] > 24 * 6


def test_sans_baseline_mesurable_chaque_nouveau_plus_haut_train_est_gele_contre_l_absence_de_trade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REGLE DU 1/12/2026 : chaque amelioration positive mesuree se gele au registre canonique, en EXPLORATOIRE.

    Constat du meme jour : le registre n'avait rien recu depuis le 25/10. Le moteur ne gelait une hausse que contre
    la baseline, et la baseline (reglages COPY_V21) ne fait aucun trade sur TRAIN : moyenne absente, donc 12 610
    essais sans un seul gel, dont trois a borne basse positive. Quand la baseline n'est pas mesurable, la reference
    explicite est l'absence de trade (0 USD) : un nouveau plus-haut TRAIN au-dessus d'elle est une progression, et
    se gele. Un essai negatif, ou positif mais sous le meilleur deja gele, ne l'est pas.
    """
    monkeypatch.setattr("hl_observer.backtesting.copy_vault_signal_alignment.MIN_SIGNALS_PER_DAY", 1)
    monkeypatch.setattr(local_lab, "sonder_train", lambda *_a, **_k: {"executable": True, "raison": None})
    repository_root = tmp_path / "repo"
    workspace = tmp_path / "workspace"
    data_dir = workspace / "runtime" / "data"
    data_dir.mkdir(parents=True)
    tape_manifest = {}
    for name in local_lab._MATERIALIZED_TAPE_NAMES:
        payload = b"{}\n"
        (data_dir / name).write_bytes(payload)
        tape_manifest[name] = {"bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    manifest = _bind_fixture_safe_asset({
        "paper_read_only": True, "real_execution": False, "source_index_sha256": "b" * 64, "status": "READY",
        "safe_catalog_status": "SAFE_COMPLETE", "replay_inputs_available": True, "unique_fills": 10,
        "unique_books": 10, "data_complete": True, "materialized_tapes": tape_manifest,
    })
    (workspace / "SAFE_INPUT_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    signal_times = [(10 + day) * 86_400_000 + 60_000 for day in range(10)]
    metaorders = [{"signal_ts_ms": ts, "action": "ADD", "coin": "BTC"} for ts in signal_times]
    # 10/12/2026 : un carnet compte à son heure de RÉCEPTION (contrat d'alignement du 10/12, 17:52)
    books = {"BTC": [{"ts_ms": ts - 1_000, "received_at_ms": ts - 1_000} for ts in signal_times]}

    class Pipeline:
        @staticmethod
        def charger_entrees_alpha_notional_fixe_avec_audit(_workspace, **_kw):
            return [], {"live_fill_rows": 10, "causal_live_fill_rows": 10, "historical_fill_rows": 0}

    monkeypatch.setattr(local_lab, "_load_pipeline", lambda: Pipeline())
    from hl_observer.backtesting import copy_vault_labo_deux_phases as labo_two_phases

    complete_days = [day * 86_400_000 for day in range(10, 20)]
    monkeypatch.setattr(labo_two_phases, "entrees_de_phase_2", lambda *_a, **_k: (
        metaorders, books,
        {"complete_utc_day_starts_ms": complete_days, "calendar_coverage_status": "PROVEN_FROM_VERIFIED_PHASE1_MANIFESTS"}))
    ledger = repository_root / "runtime" / "codex_research" / "HYPOTHESIS_LEDGER.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("", encoding="utf-8")
    (repository_root / "runtime" / "codex_research" / "COPY_V21_PHYSICAL_FREEZE.json").write_text(json.dumps(
        {"freeze": {"parameters": {"core_notional_usd": 50, "probe_notional_usd": 10, "daily_profit_lock_usd": 5}}}),
        encoding="utf-8")

    moyennes_des_essais = iter([-0.5, 0.8, 0.3, 1.2])
    appels = {"n": 0}

    def evaluate(_metaorders, _books, _freeze, *, segment, **_kwargs):
        appels["n"] += 1
        commun = {
            "eligible": False, "reasons": ["fixture only"], "candidate_count": 0,
            "calendar_day_statistics": {"status": "UNMEASURABLE", "reason": "CALENDAR_PNL_UNMEASURABLE",
                                        "calendar_day_count": 10, "zero_trade_days": 2, "daily_rows": []},
            "funding_receipt": {"status": "UNMEASURABLE", "reason": "FUNDING_PNL_UNMEASURABLE", "trade_count": 0,
                                "settlement_crossing_count": 0, "settlement_interval_hours": 1,
                                "economic_proof_allowed": False, "trade_receipts": []},
            "placebo_funding_receipt": {"status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "reason": None,
                                        "trade_count": 0, "settlement_crossing_count": 0,
                                        "settlement_interval_hours": 1, "economic_proof_allowed": False,
                                        "trade_receipts": []},
        }
        if appels["n"] == 1:
            # LA BASELINE NE TRADE PAS SUR TRAIN : aucune valeur journaliere, donc aucune moyenne.
            return {**commun, "daily_mean_net_pnl_usd": None, "active_day_mean_net_pnl_usd": None,
                    "statistics": {"sample_count": 0, "distinct_days": 0}}
        moyenne = next(moyennes_des_essais)
        return {**commun, "daily_mean_net_pnl_usd": moyenne, "active_day_mean_net_pnl_usd": moyenne,
                "statistics": {"sample_count": 1, "distinct_days": 1, "daily_net_pnl_usd": [moyenne],
                               "daily_net_pnl_usd_exact_decimal": [str(moyenne)]}}

    monkeypatch.setattr(local_lab, "evaluate_frozen_v21_segment", evaluate)
    mises_a_jour = []

    def arreter_apres_quatre_essais(update):
        mises_a_jour.append(update)
        if len(mises_a_jour) == 4:
            raise KeyboardInterrupt

    resultat = local_lab.run_local_campaign(
        workspace, repository_root=repository_root, continuous=True,
        corpus_prepare=tmp_path / "prepared", on_update=arreter_apres_quatre_essais)

    assert resultat["candidates_tested"] == 4
    campagne = repository_root / "runtime" / "codex_research" / "copy_vault_continuous_lab" / manifest["selection_digest"]
    essais = local_lab._load_campaign_trials(campagne / "TRIALS.jsonl", manifest["selection_digest"])
    assert [row["daily_mean_usd_per_active_day"] for row in essais] == [-0.5, 0.8, 0.3, 1.2]
    assert [row["new_train_pnl_high"] for row in essais] == [False, True, False, True], (
        "une perte n'est pas un plus-haut au-dessus de « ne pas trader » ; +0,3 n'en est pas un au-dessus de +0,8")
    assert [isinstance(row["frozen_record"], dict) for row in essais] == [False, True, False, True], (
        "seuls les nouveaux plus-hauts sont geles ; rien n'est gele pour une perte")
    assert all(row["train_pnl_improved_vs_baseline"] is False for row in essais), "aucune hausse contre une baseline absente"
    assert all(str(row["baseline_comparison_basis"]).startswith("NO_TRADE_REFERENCE") for row in essais), (
        "la reference employee est DITE dans chaque essai : l'absence de trade, pas la baseline")
    assert resultat["pnl_uplift_freeze_count"] == 2
    registre = local_lab.load_improvement_history(repository_root)
    assert len(registre) == 2, "deux lignes au registre canonique, l'ancienne n'est pas remplacee"
    assert all(ligne["economically_proven"] is False for ligne in registre), "exploratoire, jamais une preuve"
    assert [ligne["classification"] for ligne in registre] == ["CANDIDATE_FROZEN_TRAIN_EXPLORATORY_NEW_HIGH_VS_NO_TRADE"] * 2, (
        "l'etiquette dit ce que c'est : ni une preuve, ni un gel sans reference")
    assert [ligne["comparison"]["candidate_daily_mean"] for ligne in registre] == [0.8, 1.2], "le resultat mesure est au registre"
    assert all(str(ligne["comparison"]["baseline_comparison_basis"]).startswith("NO_TRADE_REFERENCE") for ligne in registre)
    assert all(ligne["lifecycle_status"] == "CANDIDATE_FROZEN" and ligne["engine_source_sha256"] for ligne in registre)

