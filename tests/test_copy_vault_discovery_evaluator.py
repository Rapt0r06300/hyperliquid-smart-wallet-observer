from __future__ import annotations

import json
import os
import random
from copy import deepcopy
from decimal import Decimal

import pytest

import tools.copy_vault_discovery_evaluator as discovery_evaluator
from tools import pipeline_copie_reel
from tools.copy_vault_discovery_evaluator import _enrich, evaluate_feature_rows


def _rows() -> list[dict]:
    day = 86_400_000
    rows = []
    for index in range(12):
        signal_ts_ms = 1_800_000_000_000 + index * day
        rows.append(
            {
                "trade_id": f"t{index}",
                "walk_forward_segment": "train",
                "signal_ts_ms": signal_ts_ms,
                "vault": f"v{index % 4}",
                "coin": "ETH" if index % 2 else "SOL",
                "direction": 1,
                "net_pnl_usd": float(index - 3),
                "carry_status": "MEASURED_ZERO_NO_SETTLEMENT_CROSSED",
                "settlement_crossing_count": 0,
                "carry_pnl_usd": 0.0,
                "carry_pnl_usd_exact_decimal": "0",
                "net_after_carry_usd": float(index - 3),
                "net_after_carry_usd_exact_decimal": str(index - 3),
                "gross_pnl_usd": float(index - 2),
                "fees_usd": 0.5,
                "spread_cost_usd": 0.25,
                "slippage_cost_usd": 0.15,
                "latency_cost_usd": 0.10,
                "notional_usd": 50.0,
                "entry_ts_ms": signal_ts_ms + 1_000,
                "exit_ts_ms": signal_ts_ms + 31_000,
                "financeable_under_paper_policy": True,
                "entry_fee_reserve_usd": 0.25,
                "entry_fee_reserve_usd_exact_decimal": "0.25",
                "entry_fee_reserve_basis_usd": 50.0,
                "entry_fee_reserve_basis_usd_exact_decimal": "50",
                "entry_fee_reserve_rate_bps": 50.0,
                "entry_fee_reserve_formula_id": "copy_vault.entry_fee_reserved_before_admission.v1",
                "paper_cost_reserve_usd_exact_decimal": "0.25",
                "paper_portfolio_final_equity_usd_exact_decimal": "100",
                "signal_reference_capacity_usd": 500.0 + index * 100,
                "regime_source": "REFERENCE_BOOK_PRE_SIGNAL",
                "reference_ts_ms": signal_ts_ms - 1_000,
                "regime_reference_ts_ms": signal_ts_ms - 1_000,
                "entry_capacity_usd": 500.0 + index * 100,
                "exit_capacity_usd": 600.0 + index * 100,
                "observed_latency_ms": 12_000 - index * 500,
                "reference_lag_ms": 2_000 + index,
                "regime_reference_spread_bps": 8.0 - index * 0.2,
                "feature_fill_count": 2 + index,
                "feature_burst_rate_hz": 0.1 + index * 0.1,
                "feature_burst_acceleration_hz_per_s": 0.1 + index * 0.1,
                "feature_size_acceleration": 0.5 + index * 0.1,
                "feature_prior_consensus": index % 5,
                "feature_independent_consensus": index % 5,
                "feature_rotation": bool(index % 3 == 0),
            }
        )
    return rows


def _train_bounds_payload() -> dict:
    timestamp = 1_800_000_000_000
    return {
        "walk_forward": {
            "bounds": {
                "train_start_ms": timestamp - 1_000,
                "train_end_ms": timestamp + 1_000,
            }
        }
    }


def _set_zero_funding_net(row: dict, net: float) -> None:
    row.update(net_pnl_usd=net, gross_pnl_usd=net + 1.0,
               net_after_carry_usd=net, net_after_carry_usd_exact_decimal=str(net))


def test_chargeur_refuse_un_rapport_hors_schema_paper(monkeypatch, tmp_path) -> None:
    report = tmp_path / "raw.json"
    report.write_text(
        json.dumps({
            "schema_version": "unrelated.report.v1",
            "paper_read_only": True,
            "real_execution": False,
            "trades": [],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_metaorder_feature_index", lambda: {})
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    with pytest.raises(RuntimeError, match="RAW_REPORT_SCHEMA_OR_SAFETY_INVALID"):
        discovery_evaluator._load_rows()


def test_chargeur_refuse_les_identites_de_trade_dupliquees(monkeypatch, tmp_path) -> None:
    report = tmp_path / "raw.json"
    trade = {"trade_id": "same-id", "signal_ts_ms": 1_800_000_000_000}
    report.write_text(
        json.dumps({
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "paper_read_only": True,
            "real_execution": False,
            "trades": [trade, trade],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_metaorder_feature_index", lambda: {})
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    with pytest.raises(RuntimeError, match="RAW_REPORT_TRADE_ID_INVALID"):
        discovery_evaluator._load_rows()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("signal_ts_ms", None),
        ("signal_ts_ms", True),
        ("vault", ""),
        ("coin", None),
        ("direction", 0),
        ("direction", True),
        ("walk_forward_segment", "unknown"),
    ],
)
def test_chargeur_refuse_les_lignes_causales_incompletes_avant_enrichissement(
    monkeypatch, tmp_path, field, value
) -> None:
    report = tmp_path / "raw.json"
    trade = {
        "trade_id": "trade-a",
        "signal_ts_ms": 1_800_000_000_000,
        "walk_forward_segment": "train",
        "vault": "0xabc",
        "coin": "BTC",
        "direction": 1,
    }
    trade[field] = value
    report.write_text(
        json.dumps({
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "paper_read_only": True,
            "real_execution": False,
            "trades": [trade],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)
    monkeypatch.setattr(
        discovery_evaluator,
        "_enrich",
        lambda *_args, **_kwargs: pytest.fail("invalid raw rows must not influence features"),
    )

    with pytest.raises(RuntimeError, match="RAW_REPORT_CAUSAL_ROW_INVALID"):
        discovery_evaluator._load_rows()


def test_chargeur_refuse_une_ligne_train_hors_des_bornes_du_replay(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    trade = {
        "trade_id": "trade-outside-train",
        "signal_ts_ms": 1_800_000_000_000,
        "walk_forward_segment": "train",
        "vault": "0xabc",
        "coin": "BTC",
        "direction": 1,
    }
    report.write_text(
        json.dumps({
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "paper_read_only": True,
            "real_execution": False,
            "walk_forward": {
                "bounds": {
                    "train_start_ms": 1_900_000_000_000,
                    "train_end_ms": 1_999_999_999_999,
                }
            },
            "trades": [trade],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    with pytest.raises(
        RuntimeError, match="RAW_REPORT_TRAIN_ROW_OUTSIDE_DECLARED_BOUNDS"
    ):
        discovery_evaluator._load_rows()


def test_evaluate_bloque_un_rapport_train_hors_des_bornes_du_replay(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    _write_empty_identity_report(
        report, fingerprint="sha256:dataset", cutoff_ms=1_800_000_000_000
    )
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["walk_forward"] = {
        "bounds": {
            "train_start_ms": 1_900_000_000_000,
            "train_end_ms": 1_999_999_999_999,
        }
    }
    payload["trades"] = [{
        "trade_id": "trade-outside-train",
        "signal_ts_ms": 1_800_000_000_000,
        "walk_forward_segment": "train",
        "vault": "0xabc",
        "coin": "BTC",
        "direction": 1,
    }]
    report.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=_identity_context(fingerprint="sha256:dataset"),
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == [
        "RAW_REPORT_TRAIN_ROW_OUTSIDE_DECLARED_BOUNDS"
    ]
    assert result["sample_count"] is None
    assert result["net_usd"] is None


def test_evaluate_marque_un_rapport_causalement_incomplet_comme_blocked(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    _write_empty_identity_report(
        report, fingerprint="sha256:dataset", cutoff_ms=1_800_000_000_000
    )
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["trades"] = [{
        "trade_id": "trade-a",
        "walk_forward_segment": "train",
        "vault": "0xabc",
        "coin": "BTC",
        "direction": 1,
    }]
    report.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=_identity_context(fingerprint="sha256:dataset"),
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["RAW_REPORT_CAUSAL_ROW_INVALID"]
    assert result["sample_count"] is None
    assert result["net_usd"] is None


def test_chargeur_vide_ne_reconstruit_pas_le_coffre_de_fills(monkeypatch, tmp_path) -> None:
    report = tmp_path / "raw.json"
    report.write_text(
        json.dumps({
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "paper_read_only": True,
            "real_execution": False,
            "trades": [],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(
        discovery_evaluator,
        "_metaorder_feature_index",
        lambda: (_ for _ in ()).throw(AssertionError("empty report must not scan fills")),
    )
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    assert discovery_evaluator._load_rows() == []


def test_chargeur_sans_metaorder_id_ne_reconstruit_pas_le_coffre_de_fills(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    report.write_text(
        json.dumps({
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "paper_read_only": True,
            "real_execution": False,
            **_train_bounds_payload(),
            "trades": [{
                "trade_id": "trade-a",
                "signal_ts_ms": 1_800_000_000_000,
                "walk_forward_segment": "train",
                "vault": "0xabc",
                "coin": "BTC",
                "direction": 1,
            }],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(
        discovery_evaluator,
        "_metaorder_feature_index",
        lambda: (_ for _ in ()).throw(AssertionError("no metaorder IDs to join")),
    )
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    assert discovery_evaluator._load_rows()[0]["trade_id"] == "trade-a"


def test_cache_rapport_detecte_un_remplacement_de_meme_taille_et_mtime(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"

    def write_report(trade_id: str) -> None:
        report.write_text(
            json.dumps({
                "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
                "paper_read_only": True,
                "real_execution": False,
                **_train_bounds_payload(),
                "trades": [{
                    "trade_id": trade_id,
                    "signal_ts_ms": 1_800_000_000_000,
                    "walk_forward_segment": "train",
                    "vault": "0xabc",
                    "coin": "BTC",
                    "direction": 1,
                }],
            },
            separators=(",", ":")),
            encoding="utf-8",
        )

    write_report("trade-a")
    first_stat = report.stat()
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_metaorder_feature_index", lambda: {})
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)
    assert discovery_evaluator._load_rows()[0]["trade_id"] == "trade-a"

    write_report("trade-b")
    os.utime(report, ns=(first_stat.st_atime_ns, first_stat.st_mtime_ns))
    assert report.stat().st_size == first_stat.st_size
    assert report.stat().st_mtime_ns == first_stat.st_mtime_ns

    assert discovery_evaluator._load_rows()[0]["trade_id"] == "trade-b"


def test_cache_caracteristiques_invalide_si_les_sources_de_fills_changent(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    report.write_text(
        json.dumps({
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "paper_read_only": True,
            "real_execution": False,
            **_train_bounds_payload(),
            "trades": [{
                "trade_id": "trade-a",
                "metaorder_id": "meta-a",
                "signal_ts_ms": 1_800_000_000_000,
                "walk_forward_segment": "train",
                "vault": "0xabc",
                "coin": "BTC",
                "direction": 1,
                "leader_fill_evidence_status": "SAFE_CAUSAL_COMPLETE",
                "leader_fill_evidence_refs": [{"event_id": "event-a", "source_catalog_sha256": "c" * 64,
                    "dataset_id": "dataset-a", "shard_sha256": "d" * 64, "raw_frame_sha256": "e" * 64,
                    "quality": "SAFE", "manifest_verified": True, "replay_compatible": True,
                    "forward_evidence_allowed": True}],
            }],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)
    source_state = {"version": "fills-v1"}
    monkeypatch.setattr(
        discovery_evaluator,
        "_feature_source_signature",
        lambda: ((source_state["version"], 1, 1, 1, 1, 1),),
    )
    feature_builds = {"count": 0}

    def build_features():
        feature_builds["count"] += 1
        return {"meta-a": {"feature_rotation": float(feature_builds["count"]),
            "_source_catalog_sha256": "c" * 64, "_source_dataset_id": "dataset-a",
            "_source_shard_sha256": "d" * 64, "_source_raw_sha256": "e" * 64,
            "_first_event_id": "event-a", "_signal_ts_ms": 1_800_000_000_000}}

    monkeypatch.setattr(discovery_evaluator, "_metaorder_feature_index", build_features)

    first = discovery_evaluator._load_rows()
    cached = discovery_evaluator._load_rows()
    assert first[0]["feature_rotation"] == cached[0]["feature_rotation"] == 1.0
    assert feature_builds["count"] == 1

    source_state["version"] = "fills-v2"
    refreshed = discovery_evaluator._load_rows()

    assert refreshed[0]["feature_rotation"] == 2.0
    assert feature_builds["count"] == 2


def test_signature_des_sources_detecte_un_remplacement_atomique_de_meme_taille_mtime(
    monkeypatch, tmp_path
) -> None:
    from tools import pipeline_copie_reel

    monkeypatch.setattr(discovery_evaluator, "ROOT", tmp_path)
    relative = pipeline_copie_reel.FILLS
    source = tmp_path / relative
    source.parent.mkdir(parents=True)
    source.write_bytes(b"before")
    original_stat = source.stat()
    before = discovery_evaluator._feature_source_signature()

    replacement = source.with_suffix(".replacement")
    replacement.write_bytes(b"after!")
    os.utime(
        replacement,
        ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
    )
    os.replace(replacement, source)

    assert source.stat().st_size == original_stat.st_size
    assert source.stat().st_mtime_ns == original_stat.st_mtime_ns
    assert discovery_evaluator._feature_source_signature() != before


def test_sources_modifiees_pendant_la_construction_refusent_le_cache(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    report.write_text(
        json.dumps({
            "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
            "paper_read_only": True,
            "real_execution": False,
            **_train_bounds_payload(),
            "trades": [{
                "trade_id": "trade-a",
                "metaorder_id": "meta-a",
                "leader_fill_evidence_status": "SAFE_CAUSAL_COMPLETE",
                "leader_fill_evidence_refs": [{"quality": "SAFE", "manifest_verified": True,
                    "replay_compatible": True, "forward_evidence_allowed": True}],
                "signal_ts_ms": 1_800_000_000_000,
                "walk_forward_segment": "train",
                "vault": "0xabc",
                "coin": "BTC",
                "direction": 1,
            }],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)
    signatures = iter((((("fills-v1", 1, 1, 1, 1, 1),)), ((("fills-v2", 1, 1, 1, 1, 1),))))
    monkeypatch.setattr(
        discovery_evaluator,
        "_feature_source_signature",
        lambda: next(signatures),
    )
    monkeypatch.setattr(discovery_evaluator, "_metaorder_feature_index", lambda: {})

    with pytest.raises(RuntimeError, match="RAW_REPORT_FEATURE_SOURCES_CHANGED_DURING_READ"):
        discovery_evaluator._load_rows()
    assert discovery_evaluator._CACHE is None


def test_feature_selection_ne_lit_pas_le_pnl() -> None:
    rows = _rows()
    first = evaluate_feature_rows(
        rows,
        mechanism="BURST_ACCELERATION",
        keep_fraction=0.5,
        family_trial_count=24,
    )
    changed = deepcopy(rows)
    for index, row in enumerate(changed):
        _set_zero_funding_net(row, 10.0 if index % 2 else -10.0)
    second = evaluate_feature_rows(
        changed,
        mechanism="BURST_ACCELERATION",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert first["selected_trade_ids"] == second["selected_trade_ids"]
    assert first["selection_scope"] == "TRAIN_ONLY_PRE_FREEZE"
    assert first["candidate_verdict"] != "FREEZE_CANDIDATE"


def test_tournament_expose_headroom_et_concentration_sans_certifier() -> None:
    result = evaluate_feature_rows(
        _enrich(_rows()),
        mechanism="CAPACITY_SLACK",
        keep_fraction=0.75,
        family_trial_count=24,
    )

    assert result["sample_count"] == 11
    assert result["distinct_days"] == 11
    selected_ids = set(result["selected_trade_ids"])
    expected_day_starts = sorted(
        {
            (int(row["exit_ts_ms"]) // 86_400_000) * 86_400_000
            for row in _enrich(_rows())
            if row["trade_id"] in selected_ids
        }
    )
    assert result["observed_utc_day_starts_ms"] == expected_day_starts
    assert result["net_usd"] > 0.0
    assert result["daily_net_usd"] is not None
    assert result["family_trial_count"] == 24
    assert 0.0 <= result["largest_vault_share"] <= 1.0
    assert result["candidate_verdict"] in {"ITERATE", "REJECT"}


def test_tournament_ne_rejette_pas_un_resultat_sous_un_ancien_seuil_journalier() -> None:
    rows = _rows()
    for row in rows:
        _set_zero_funding_net(row, row["net_pnl_usd"] * 0.1)

    result = evaluate_feature_rows(
        rows,
        mechanism="BURST_ACCELERATION",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["daily_net_usd"] is not None
    assert result["daily_net_usd"] < 4.0
    assert "NET_HEADROOM_BELOW_TARGET" not in result["candidate_reasons"]


def test_tournament_rejoue_le_capital_sur_le_sous_ensemble_selectionne() -> None:
    rows = _rows()[:3]
    start = rows[0]["signal_ts_ms"]
    rows[0].update(
        trade_id="prior-profit",
        signal_ts_ms=start,
        entry_ts_ms=start + 1_000,
        exit_ts_ms=start + 10_000,
        feature_independent_consensus=0.0,
        net_pnl_usd=0.6,
        gross_pnl_usd=1.6,
    )
    rows[1].update(
        trade_id="first-open-position",
        signal_ts_ms=start + 86_400_000,
        entry_ts_ms=start + 86_401_000,
        exit_ts_ms=start + 86_410_000,
        feature_independent_consensus=1.0,
        net_pnl_usd=0.0,
        gross_pnl_usd=1.0,
    )
    rows[2].update(
        trade_id="overlapping-position",
        signal_ts_ms=start + 86_405_000,
        entry_ts_ms=start + 86_406_000,
        exit_ts_ms=start + 86_416_000,
        feature_independent_consensus=2.0,
        net_pnl_usd=5.0,
        gross_pnl_usd=6.0,
    )
    for row in rows:
        _set_zero_funding_net(row, row["net_pnl_usd"])

    result = evaluate_feature_rows(
        rows,
        mechanism="INDEPENDENT_CONSENSUS",
        keep_fraction=2 / 3,
        family_trial_count=24,
    )

    assert result["selected_trade_ids"] == ["first-open-position"]
    assert result["net_usd"] == 0.0
    assert result["portfolio_rejected_trade_count"] == 1
    assert result["portfolio_rejection_reasons"] == {
        "PAPER_COST_RESERVE_REJECTED": 1
    }


def test_portefeuille_alloue_les_signaux_simultanes_selon_le_rang_du_filtre() -> None:
    rows = _rows()[:2]
    start = rows[0]["signal_ts_ms"]
    rows[0].update(
        trade_id="a-lower-score",
        signal_ts_ms=start,
        entry_ts_ms=start + 1_000,
        exit_ts_ms=start + 10_000,
        feature_independent_consensus=1.0,
    )
    rows[1].update(
        trade_id="z-higher-score",
        signal_ts_ms=start,
        entry_ts_ms=start + 1_000,
        exit_ts_ms=start + 10_000,
        feature_independent_consensus=2.0,
    )

    result = evaluate_feature_rows(
        rows,
        mechanism="INDEPENDENT_CONSENSUS",
        keep_fraction=1.0,
        family_trial_count=24,
    )

    assert result["feature_selected_trade_ids"] == ["z-higher-score", "a-lower-score"]
    assert result["selected_trade_ids"] == ["z-higher-score"]
    assert result["portfolio_rejected_trade_ids"] == ["a-lower-score"]


def test_feature_absente_echoue_ferme() -> None:
    rows = _rows()
    for row in rows:
        row.pop("feature_independent_consensus")

    result = evaluate_feature_rows(
        rows,
        mechanism="INDEPENDENT_CONSENSUS",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert "FEATURE_UNAVAILABLE" in result["candidate_reasons"]


def test_profondeur_de_reference_absente_echoue_ferme() -> None:
    rows = _rows()
    for row in rows:
        row.pop("signal_reference_capacity_usd")

    result = evaluate_feature_rows(
        _enrich(rows),
        mechanism="CAPACITY_SLACK",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert "FEATURE_UNAVAILABLE" in result["candidate_reasons"]


def test_profondeur_reference_future_ou_sans_provenance_est_inconnue() -> None:
    base = _rows()[0]
    future = _enrich([{
        **base,
        "regime_reference_ts_ms": base["signal_ts_ms"] + 1,
        "reference_ts_ms": base["signal_ts_ms"] + 1,
    }])[0]
    provenance_absente = _enrich([{
        **base,
        "regime_source": "UNKNOWN",
    }])[0]

    assert future["feature_signal_capacity_slack"] is None
    assert future["feature_l2_state_quality"] is None
    assert provenance_absente["feature_signal_capacity_slack"] is None
    assert provenance_absente["feature_l2_state_quality"] is None


def test_metric_economique_manquante_ne_devient_pas_zero() -> None:
    rows = _rows()
    for row in rows:
        row.pop("net_pnl_usd")

    result = evaluate_feature_rows(
        rows,
        mechanism="BURST_ACCELERATION",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert "ECONOMIC_INPUT_UNMEASURABLE" in result["candidate_reasons"]
    assert result["net_usd"] is None
    assert result["roi"] is None


def test_metric_economique_non_finie_echoue_ferme() -> None:
    rows = _rows()
    rows[0]["gross_pnl_usd"] = float("nan")

    result = evaluate_feature_rows(
        rows,
        mechanism="BURST_ACCELERATION",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert "ECONOMIC_INPUT_UNMEASURABLE" in result["candidate_reasons"]
    assert result["net_usd"] is None


def test_entry_features_ne_lisent_pas_la_capacite_de_sortie_future() -> None:
    base = _rows()[0]
    low_exit = _enrich([{**base, "exit_capacity_usd": 1.0}])[0]
    high_exit = _enrich([{**base, "exit_capacity_usd": 1_000_000.0}])[0]

    assert low_exit["feature_execution_efficiency"] == high_exit[
        "feature_execution_efficiency"
    ]
    assert low_exit["feature_l2_state_quality"] == high_exit[
        "feature_l2_state_quality"
    ]


def test_filtre_capacite_ne_lit_ni_la_capacite_ni_la_latence_future_d_entree() -> None:
    base = {**_rows()[0], "signal_reference_capacity_usd": 500.0}
    low_future = _enrich([{
        **base,
        "entry_capacity_usd": 1.0,
        "observed_latency_ms": 5_000,
    }])[0]
    high_future = _enrich([{
        **base,
        "entry_capacity_usd": 1_000_000.0,
        "observed_latency_ms": 1,
    }])[0]

    assert low_future["feature_signal_capacity_slack"] == 10.0
    assert high_future["feature_signal_capacity_slack"] == 10.0
    assert low_future["feature_execution_efficiency"] is None
    assert high_future["feature_execution_efficiency"] is None
    assert low_future["feature_l2_state_quality"] == high_future[
        "feature_l2_state_quality"
    ]


def test_capacite_au_signal_independante_du_notionnel_execute():
    base = {**_rows()[0], "signal_reference_capacity_usd": 500.0}
    low, high = _enrich([{**base, "notional_usd": 1.0}, {**base, "notional_usd": 50.0}])
    assert low["feature_signal_capacity_slack"] == high["feature_signal_capacity_slack"] == 10.0
    assert low["feature_l2_state_quality"] == high["feature_l2_state_quality"]

    low_rows = [
        {**row, "entry_capacity_usd": 1.0, "observed_latency_ms": 5_000}
        for row in _rows()
    ]
    high_rows = [
        {**row, "entry_capacity_usd": 1_000_000.0, "observed_latency_ms": 1}
        for row in _rows()
    ]
    low_tournament = evaluate_feature_rows(
        _enrich(low_rows),
        mechanism="CAPACITY_SLACK",
        keep_fraction=0.5,
        family_trial_count=24,
    )
    high_tournament = evaluate_feature_rows(
        _enrich(high_rows),
        mechanism="CAPACITY_SLACK",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert low_tournament["selected_trade_ids"] == high_tournament[
        "selected_trade_ids"
    ]


def test_metaorder_discovery_features_ne_emploient_pas_les_fills_apres_le_signal(
    monkeypatch,
) -> None:
    entries = [
        {
            "event_id": "first",
            "ts_ms": 1_000,
            "coin": "BTC",
            "direction": 1,
            "action": "OPEN",
            "dir": "Open Long",
            "vault": "0xA",
            "taille_usd": 20.0,
            "move_frac": 0.01,
        },
        {
            "event_id": "later",
            "ts_ms": 8_000,
            "coin": "BTC",
            "direction": 1,
            "action": "ADD",
            "dir": "Open Long",
            "vault": "0xA",
            "taille_usd": 80.0,
            "move_frac": 0.50,
        },
    ]
    available_entries = [entries[:1]]
    monkeypatch.setattr(
        pipeline_copie_reel,
        "charger_entrees_alpha_avec_audit",
        lambda _root: (available_entries[0], {}),
    )

    at_signal = discovery_evaluator._metaorder_feature_index()
    available_entries[0] = entries
    after_later_slice = discovery_evaluator._metaorder_feature_index()
    row = next(iter(after_later_slice.values()))

    assert at_signal == after_later_slice
    assert row["feature_fill_count"] == 1.0
    assert row["feature_burst_rate_hz"] is None
    assert row["feature_size_acceleration"] is None
    assert row["feature_leader_notional_usd"] == 20.0
    assert row["feature_move_fraction"] == 0.01


def test_signaux_au_meme_timestamp_ne_se_comptent_pas_comme_consensus_anterieur() -> None:
    rows = [
        {"trade_id": "a", "signal_ts_ms": 1_000, "vault": "v1", "coin": "BTC", "direction": 1},
        {"trade_id": "b", "signal_ts_ms": 1_000, "vault": "v2", "coin": "BTC", "direction": 1},
        {"trade_id": "c", "signal_ts_ms": 2_000, "vault": "v3", "coin": "BTC", "direction": 1},
    ]

    enriched = {row["trade_id"]: row for row in _enrich(rows)}

    # Executed trade rows alone cannot establish the observed signal universe.
    assert all(row["feature_prior_consensus"] is None for row in enriched.values())


def _observed_signal(identity, received, vault, coin="BTC", direction=1):
    return {
        "event_id": identity, "ts_ms": received - 10, "received_at_ms": received,
        "source": "LIVE_WS", "is_snapshot": False, "vault": vault, "coin": coin,
        "direction": direction, "action": "OPEN", "dir": "Open Long" if direction == 1 else "Open Short",
        "taille_usd": 20.0, "source_dataset_id": "fixture", "source_shard_sha256": "a" * 64,
        "source_raw_sha256": "b" * 64, "source_catalog_sha256": "c" * 64,
        "source_quality_status": "SAFE", "source_manifest_verified": True, "source_replay_compatible": True,
    }


def _observed_target(identity, received, vault, coin="BTC", direction=1):
    return {"metaorder_id": "m-" + identity, "first_event_id": identity, "signal_ts_ms": received,
            "signal_time_basis": "LOCAL_RECEIPT", "causal_forward_eligible": True,
            "vault": vault, "coin": coin, "direction": direction}


def test_contexte_observe_independant_des_sorties_et_des_signaux_futurs():
    entries = [_observed_signal("seed", 1_000, "seed", "SOL"),
               _observed_signal("prior", 301_000, "a"),
               _observed_signal("target", 302_000, "b"),
               _observed_signal("same-time", 302_000, "c"),
               _observed_signal("late", 303_000, "d")]
    targets = [_observed_target("target", 302_000, "b")]
    context = discovery_evaluator._observed_signal_context(entries, targets)
    assert context["m-target"]["feature_prior_consensus"] == 1.0
    assert context["m-target"]["feature_rotation"] is None
    assert context == discovery_evaluator._observed_signal_context(list(reversed(entries)), targets)
    # Removing a finalized trade cannot remove an observed prior signal.
    row = {"trade_id": "target", "metaorder_id": "m-target", "signal_ts_ms": 302_000,
           "vault": "b", "coin": "BTC", "direction": 1}
    assert _enrich([row], metaorder_features=context)[0]["feature_prior_consensus"] == 1.0


def test_contexte_observe_refuse_source_inconnue_et_fenetre_incomplete():
    prior = _observed_signal("prior", 301_000, "a")
    prior["source_quality_status"] = "PARTIAL"
    target = _observed_signal("target", 302_000, "b")
    targets = [_observed_target("target", 302_000, "b")]
    context = discovery_evaluator._observed_signal_context([prior, target], targets)
    assert context["m-target"]["feature_prior_consensus"] is None
    target["source"] = "TELECHARGE_RECU_EXTERNE"
    assert discovery_evaluator._observed_signal_context([target], targets)["m-target"]["feature_rotation"] is None


def test_rotation_observee_refuse_egalite_ambigue():
    entries = [_observed_signal("p1", 1_000, "a", "ETH"),
               _observed_signal("p2", 1_000, "a", "SOL"),
               _observed_signal("target", 2_000, "a", "BTC")]
    target = [_observed_target("target", 2_000, "a")]
    assert discovery_evaluator._observed_signal_context(entries, target)["m-target"]["feature_rotation"] is None
    context = discovery_evaluator._observed_signal_context([entries[0], entries[2]], target)
    assert context["m-target"]["feature_rotation"] == 1.0


def test_contexte_ne_transforme_pas_une_provenance_inconnue_en_absence():
    seed = _observed_signal("seed", 1_000, "seed", "SOL")
    unknown = _observed_signal("unknown", 301_000, "a")
    unknown["source_quality_status"] = "PARTIAL"
    target = _observed_signal("target", 302_000, "b")
    context = discovery_evaluator._observed_signal_context(
        [seed, unknown, target], [_observed_target("target", 302_000, "b")]
    )
    assert context["m-target"]["feature_prior_consensus"] is None
    unknown["vault"] = "b"
    context = discovery_evaluator._observed_signal_context(
        [seed, unknown, target], [_observed_target("target", 302_000, "b")]
    )
    assert context["m-target"]["feature_rotation"] is None


def test_contexte_observe_cable_au_moteur_sans_dependre_des_trades(monkeypatch):
    entries = [_observed_signal("seed", 1_000, "seed", "SOL"),
               _observed_signal("prior", 301_000, "a"),
               _observed_signal("target", 302_000, "b")]
    monkeypatch.setattr(pipeline_copie_reel, "charger_entrees_alpha_avec_audit", lambda _: (entries, {}))
    from hl_observer.backtesting.copy_vault_causal_selection import cluster_metaorders

    orders, _ = cluster_metaorders(entries)
    target = next(row for row in orders if row["first_event_id"] == "target")
    features = discovery_evaluator._metaorder_feature_index()
    trade = {"trade_id": "only-completed", "metaorder_id": target["metaorder_id"],
             "signal_ts_ms": 302_000, "vault": "b", "coin": "BTC", "direction": 1}
    assert _enrich([trade], metaorder_features=features)[0]["feature_prior_consensus"] == 1.0


def test_rotation_inconnue_si_leader_a_plusieurs_coins_au_meme_instant() -> None:
    rows = [
        {"trade_id": "a", "signal_ts_ms": 1_000, "vault": "v1", "coin": "BTC", "direction": 1},
        {"trade_id": "b", "signal_ts_ms": 1_000, "vault": "v1", "coin": "ETH", "direction": 1},
        {"trade_id": "c", "signal_ts_ms": 2_000, "vault": "v1", "coin": "SOL", "direction": 1},
    ]

    enriched = {row["trade_id"]: row for row in _enrich(rows)}

    assert enriched["a"]["feature_rotation"] is None
    assert enriched["b"]["feature_rotation"] is None
    assert enriched["c"]["feature_rotation"] is None


def test_resultat_cloture_d_un_signal_futur_ne_devient_pas_historique_passe() -> None:
    rows = [
        {
            "trade_id": "current",
            "signal_ts_ms": 1_000,
            "vault": "v1",
            "coin": "BTC",
            "direction": 1,
        },
        {
            "trade_id": "future",
            "signal_ts_ms": 2_000,
            "exit_ts_ms": 500,
            "vault": "v1",
            "coin": "ETH",
            "direction": 1,
            "net_pnl_usd": 999.0,
        },
    ]

    enriched = {row["trade_id"]: row for row in _enrich(rows)}

    assert enriched["current"]["feature_prior_vault_mean_net"] is None


def test_evaluateur_refuse_une_feature_sans_variation() -> None:
    rows = _rows()
    for row in rows:
        row["feature_exit_hazard"] = 1.0

    result = evaluate_feature_rows(
        rows,
        mechanism="EXIT_HAZARD",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "REJECT"
    assert result["candidate_reasons"] == ["FEATURE_CONSTANT"]
    assert result["sample_count"] is None
    assert result["train_row_count"] == len(rows)
    assert result["feature_row_count"] == len(rows)


@pytest.mark.parametrize("mechanism", ["EXIT_HAZARD", "INDEPENDENT_CONSENSUS", "TOXICITY_VETO",
                                       "REGIME_PERSISTENCE", "NET_EXPOSURE_IMBALANCE",
                                       "DEVIATION_REENTRY", "FUNDING_CONTEXT"])
def test_une_proxy_ou_une_valeur_fournie_ne_prouve_pas_le_mecanisme(mechanism):
    feature = discovery_evaluator.MECHANISM_FEATURES[mechanism]
    rows = _rows()
    for row in rows:
        row[feature] = 100.0
    result = evaluate_feature_rows(_enrich(rows), mechanism=mechanism, keep_fraction=0.5,
                                   family_trial_count=24)
    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["FEATURE_UNAVAILABLE"]


def test_anticipation_multi_venues_reste_desactivee_meme_avec_des_valeurs():
    rows = _rows()
    for row in rows:
        row["feature_cross_venue_lead_ms"] = 100.0
    result = evaluate_feature_rows(rows, mechanism="CROSS_VENUE_ANTICIPATION", keep_fraction=0.5,
                                   family_trial_count=24)
    assert result["candidate_verdict"] == "REJECT"
    assert result["candidate_reasons"] == ["MECHANISM_DISABLED_BY_SCOPE"]


def test_donnees_train_vides_bloquent_sans_rejeter_l_hypothese() -> None:
    result = evaluate_feature_rows(
        [],
        mechanism="BURST_ACCELERATION",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["TRAIN_DATA_UNAVAILABLE"]
    assert result["sample_count"] is None
    assert result["train_row_count"] == 0
    assert result["feature_row_count"] == 0
    assert result["net_usd"] is None


def test_echec_identite_de_donnees_ne_presente_pas_un_echantillon_nul_mesure(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    _write_empty_identity_report(report, fingerprint=None, cutoff_ms=None)
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=_identity_context(fingerprint="sha256:unverifiable"),
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["sample_count"] is None
    assert result["train_row_count"] is None
    assert result["feature_row_count"] is None


def test_feature_absente_distingue_lignes_train_et_echantillon_non_mesurable() -> None:
    rows = _rows()
    for row in rows:
        row.pop("feature_independent_consensus", None)

    result = evaluate_feature_rows(
        rows,
        mechanism="INDEPENDENT_CONSENSUS",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["FEATURE_UNAVAILABLE"]
    assert result["sample_count"] is None
    assert result["train_row_count"] == len(rows)
    assert result["feature_row_count"] == 0


def test_mecanisme_inconnu_est_rejete_comme_erreur_de_specification() -> None:
    result = evaluate_feature_rows(
        _rows(),
        mechanism="NOT_A_COPY_VAULT_MECHANISM",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "REJECT"
    assert result["candidate_reasons"] == ["MECHANISM_UNSUPPORTED"]


def test_erreur_de_ledger_bloque_sans_classer_le_candidat_economiquement(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        discovery_evaluator,
        "_replay_selected_portfolio",
        lambda *_args, **_kwargs: ([], {}, [], None, "PAPER_FINALIZATION_FAILED"),
    )

    result = evaluate_feature_rows(
        _rows(),
        mechanism="BURST_ACCELERATION",
        keep_fraction=0.5,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["PAPER_FINALIZATION_FAILED"]
    assert result["net_usd"] is None
    assert result["sample_count"] is None
    assert result["feature_selected_count"] > 0


def test_capacite_d_entree_absente_reste_inconnue_dans_le_resume() -> None:
    rows = _rows()
    rows[0].pop("entry_capacity_usd")

    result = evaluate_feature_rows(
        rows,
        mechanism="BURST_ACCELERATION",
        keep_fraction=1.0,
        family_trial_count=24,
    )

    assert result["candidate_verdict"] in {"ITERATE", "REJECT"}
    assert result["capacity"] is None
    assert result["sample_count"] > 0
    assert result["train_row_count"] == len(rows)
    assert result["feature_row_count"] == len(rows)

def _closed_paper_row(row):
    net = row["net_pnl_usd"]
    return {**_rows()[0], **row, "entry_ts_ms": row["signal_ts_ms"], "gross_pnl_usd": net + 1.0,
            "net_after_carry_usd": net, "net_after_carry_usd_exact_decimal": str(net)}


def test_prior_vault_history_consumes_each_closed_result_once(monkeypatch) -> None:
    rows = [
        {
            "trade_id": f"prior-{index}",
            "signal_ts_ms": index * 10 + 10,
            "entry_ts_ms": index * 10 + 11,
            "exit_ts_ms": index * 10 + 12,
            "vault": "same-vault",
            "coin": "BTC",
            "direction": 1,
            "net_pnl_usd": float(1000 + index),
        }
        for index in range(96)
    ]
    rows = [_closed_paper_row(row) for row in rows]
    counted: dict[float, int] = {}
    original_number = discovery_evaluator._number

    def count_prior_values(value: object) -> float | None:
        if isinstance(value, (int, float, Decimal)) and 1000 <= value < 1100:
            counted[float(value)] = counted.get(float(value), 0) + 1
        return original_number(value)

    monkeypatch.setattr(discovery_evaluator, "_number", count_prior_values)
    enriched = _enrich(rows)

    assert enriched[0]["feature_prior_vault_mean_net"] is None
    assert enriched[1]["feature_prior_vault_mean_net"] == 1000.0
    assert enriched[-1]["feature_prior_vault_mean_net"] == 1047.0
    assert counted[1000.0] == 1
    assert max(counted.values()) == 1
def test_prior_vault_mean_waits_for_each_exit_with_strict_timestamp_boundary() -> None:
    rows = [
        {"trade_id": "slow", "signal_ts_ms": 100, "exit_ts_ms": 300, "vault": "v", "net_pnl_usd": 1.0},
        {"trade_id": "fast", "signal_ts_ms": 200, "exit_ts_ms": 201, "vault": "v", "net_pnl_usd": 10.0},
        {"trade_id": "middle", "signal_ts_ms": 250, "exit_ts_ms": 251, "vault": "v", "net_pnl_usd": 100.0},
        {"trade_id": "at-boundary", "signal_ts_ms": 301, "exit_ts_ms": 302, "vault": "v", "net_pnl_usd": 1000.0},
        {"trade_id": "exact-exit", "signal_ts_ms": 302, "exit_ts_ms": 303, "vault": "v", "net_pnl_usd": 2000.0},
        {"trade_id": "after-boundary", "signal_ts_ms": 304, "exit_ts_ms": 305, "vault": "v", "net_pnl_usd": 3000.0},
    ]
    rows = [_closed_paper_row(row) for row in rows]

    enriched = {row["trade_id"]: row for row in _enrich(rows)}

    assert enriched["slow"]["feature_prior_vault_mean_net"] is None
    assert enriched["fast"]["feature_prior_vault_mean_net"] is None
    assert enriched["middle"]["feature_prior_vault_mean_net"] == 10.0
    assert enriched["at-boundary"]["feature_prior_vault_mean_net"] == 37.0
    assert enriched["exact-exit"]["feature_prior_vault_mean_net"] == 37.0
    assert enriched["after-boundary"]["feature_prior_vault_mean_net"] == 622.2


def test_resultat_passe_non_reconcilie_ne_nourrit_pas_la_memoire_economique():
    prior = _closed_paper_row({"trade_id": "bad", "signal_ts_ms": 100, "exit_ts_ms": 150,
                              "vault": "v", "net_pnl_usd": 1000.0})
    prior.pop("fees_usd")
    current = {"trade_id": "current", "signal_ts_ms": 200, "vault": "v"}
    assert _enrich([prior, current])[-1]["feature_prior_vault_mean_net"] is None


def test_memoire_passee_independante_de_equity_finale_du_portefeuille():
    prior = _closed_paper_row({"trade_id": "past", "signal_ts_ms": 100, "exit_ts_ms": 150,
                              "vault": "v", "net_pnl_usd": 2.0})
    current = {"trade_id": "current", "signal_ts_ms": 200, "vault": "v"}
    for final_equity in ("100", "0", None):
        candidate = {**prior, "paper_portfolio_final_equity_usd_exact_decimal": final_equity}
        assert _enrich([candidate, current])[-1]["feature_prior_vault_mean_net"] == 2.0


def test_selection_train_ne_change_pas_avec_les_signaux_futurs():
    rows = [
        {"trade_id": str(i), "signal_ts_ms": 100 + i * 10, "exit_ts_ms": 105 + i * 10,
         "score": score}
        for i, score in enumerate((2.0, 1.0, 3.0, 2.5, 0.0, 4.0))
    ]
    prefix = discovery_evaluator._causal_feature_selection(rows[:4], "score", 0.5)
    full = discovery_evaluator._causal_feature_selection(rows, "score", 0.5)
    assert [r["trade_id"] for r in prefix] == ["2", "3"]
    assert [r["trade_id"] for r in full if r["signal_ts_ms"] <= 130] == ["2", "3"]


def test_selection_attend_la_cloture_et_ne_melange_pas_les_signaux_simultanes():
    rows = [
        {"trade_id": "slow", "signal_ts_ms": 100, "exit_ts_ms": 300, "score": 100.0},
        {"trade_id": "fast", "signal_ts_ms": 110, "exit_ts_ms": 120, "score": 1.0},
        {"trade_id": "at", "signal_ts_ms": 120, "exit_ts_ms": 125, "score": 2.0},
        {"trade_id": "a", "signal_ts_ms": 121, "exit_ts_ms": 126, "score": 2.0},
        {"trade_id": "b", "signal_ts_ms": 121, "exit_ts_ms": 127, "score": 3.0},
    ]
    selected = discovery_evaluator._causal_feature_selection(rows, "score", 0.5)
    assert [r["trade_id"] for r in selected] == ["b", "a"]


@pytest.mark.parametrize("fraction", (0.05, 0.25, 0.5, 0.8, 1.0))
def test_seuil_incremental_egale_le_quantile_historique_de_reference(fraction):
    import math

    rng = random.Random(72)
    rows = []
    for i in range(250):
        signal = 100 + (i // 3) * 10
        rows.append({"trade_id": str(i), "signal_ts_ms": signal,
                     "exit_ts_ms": signal + rng.randint(1, 80), "score": rng.randrange(12)})
    expected = []
    for signal in sorted({row["signal_ts_ms"] for row in rows}):
        past = sorted((row["score"] for row in rows if row["exit_ts_ms"] < signal), reverse=True)
        cutoff = past[max(1, math.ceil(len(past) * fraction)) - 1] if past else None
        group = [row for row in rows if row["signal_ts_ms"] == signal]
        expected.extend(sorted((row for row in group if fraction == 1 or
                                (cutoff is not None and row["score"] >= cutoff)),
                               key=lambda row: (-row["score"], row["trade_id"])))
    actual = discovery_evaluator._causal_feature_selection(list(reversed(rows)), "score", fraction)
    assert [row["trade_id"] for row in actual] == [row["trade_id"] for row in expected]


def test_portage_estime_ou_inconnu_interdit_la_preuve_economique():
    row = _rows()[1]
    assert discovery_evaluator._economic_row_is_valid(row)
    for status in ("ESTIMATED", "UNMEASURABLE", None):
        assert not discovery_evaluator._economic_row_is_valid(dict(row, carry_status=status))
    assert not discovery_evaluator._economic_row_is_valid(dict(row, net_after_carry_usd=999))
    # A crossing cannot be certified from an entry-notional rate estimate.
    crossed = dict(row, entry_ts_ms=3_599_999, exit_ts_ms=3_600_001,
                   settlement_crossing_count=1, carry_status="MEASURED", carry_provenance="rate")
    assert not discovery_evaluator._economic_row_is_valid(crossed)
    boundary = dict(row, entry_ts_ms=3_600_000, exit_ts_ms=3_600_001)
    assert not discovery_evaluator._economic_row_is_valid(boundary)


def test_contexte_sans_couverture_ne_fabrique_pas_un_consensus_nul():
    entries = [_observed_signal("seed", 1_000, "seed", "SOL"),
               _observed_signal("target", 302_000, "b")]
    context = discovery_evaluator._observed_signal_context(entries, [_observed_target("target", 302_000, "b")])
    assert context["m-target"]["feature_prior_consensus"] is None


def test_contexte_ne_melange_pas_les_generations_et_ignore_le_futur():
    entries = [_observed_signal("seed", 1_000, "seed", "SOL"),
               _observed_signal("prior", 301_000, "a"),
               _observed_signal("target", 302_000, "b")]
    future = _observed_signal("future", 303_000, "c")
    future["source_catalog_sha256"] = "d" * 64
    target = [_observed_target("target", 302_000, "b")]
    before = discovery_evaluator._observed_signal_context(entries, target)
    after = discovery_evaluator._observed_signal_context([*entries, future], target)
    assert before == after
    future["received_at_ms"] = 301_500
    future["ts_ms"] = 301_490
    mixed = discovery_evaluator._observed_signal_context([*entries, future], target)
    assert mixed["m-target"] == {"feature_prior_consensus": None, "feature_rotation": None}


def test_contexte_refuse_deux_empreintes_pour_un_meme_evenement():
    target = _observed_target("target", 302_000, "b")
    original = _observed_signal("target", 302_000, "b")
    contradictory = dict(original, source_raw_sha256="d" * 64)
    with pytest.raises(RuntimeError, match="CONTRADICTORY_SIGNAL_CONTEXT_IDENTITY"):
        discovery_evaluator._observed_signal_context([original, contradictory], [target])


def test_jointure_refuse_une_autre_generation_ou_un_autre_signal():
    row = {"metaorder_id": "m", "signal_ts_ms": 100, "leader_fill_evidence_status": "SAFE_CAUSAL_COMPLETE",
           "leader_fill_evidence_refs": [{"event_id": "e", "source_catalog_sha256": "a" * 64,
               "dataset_id": "dataset-a", "shard_sha256": "b" * 64, "raw_frame_sha256": "c" * 64,
               "quality": "SAFE", "manifest_verified": True, "replay_compatible": True,
               "forward_evidence_allowed": True}]}
    features = {"m": {"_source_catalog_sha256": "a" * 64, "_first_event_id": "e",
                      "_source_dataset_id": "dataset-a", "_source_shard_sha256": "b" * 64,
                      "_source_raw_sha256": "c" * 64,
                      "_signal_ts_ms": 100, "feature_fill_count": 1.0}}
    assert discovery_evaluator._bound_metaorder_features([row], features) == {"m": {"feature_fill_count": 1.0}}
    for key, value in (("_source_catalog_sha256", "b" * 64), ("_first_event_id", "other"),
                       ("_signal_ts_ms", 101), ("_source_dataset_id", "dataset-b"),
                       ("_source_shard_sha256", "d" * 64), ("_source_raw_sha256", "e" * 64),
                       ("_source_raw_sha256", None)):
        altered = {"m": {**features["m"], key: value}}
        assert discovery_evaluator._bound_metaorder_features([row], altered) == {}


def _prefix_signal_row():
    refs = [{"event_id": event, "dataset_id": "dataset-a", "shard_sha256": "a" * 64,
             "raw_frame_sha256": "b" * 64, "source_catalog_sha256": "c" * 64,
             "quality": "SAFE", "manifest_verified": True, "replay_compatible": True,
             "forward_evidence_allowed": True, "source": "LIVE_WS", "event_ts_ms": received - 10,
             "received_at_ms": received} for event, received in (("e1", 1000), ("e2", 1500))]
    return {"signal_ts_ms": 1500, "signal_time_basis": "LOCAL_RECEIPT", "causal_forward_eligible": True,
            "leader_fill_evidence_status": "SAFE_CAUSAL_COMPLETE", "confirmation_fill_count": 2,
            "member_event_ids_at_signal": ["e1", "e2"], "leader_fill_evidence_refs": refs}


def test_caracteristiques_prefixe_utilisent_les_receptions_et_non_le_futur():
    row = _prefix_signal_row()
    assert discovery_evaluator._signal_prefix_features(row) == {
        "feature_fill_count": 2.0, "feature_burst_rate_hz": 2.0,
        "feature_burst_acceleration_hz_per_s": None}
    row["fill_count"] = 999
    assert _enrich([row])[0]["feature_fill_count"] == 2.0
    assert _enrich([row])[0]["feature_burst_rate_hz"] == 2.0


@pytest.mark.parametrize("field,value", [
    ("received_at_ms", 1501), ("event_ts_ms", 1501), ("source_catalog_sha256", "d" * 64),
    ("raw_frame_sha256", None), ("manifest_verified", False), ("source", "REST_BACKFILL"),
    ("event_id", "e1"),
])
def test_prefixe_refuse_reception_future_et_preuve_contradictoire(field, value):
    row = _prefix_signal_row()
    row["leader_fill_evidence_refs"][1][field] = value
    assert discovery_evaluator._signal_prefix_features(row) == {
        "feature_fill_count": None, "feature_burst_rate_hz": None,
        "feature_burst_acceleration_hz_per_s": None}


def test_prefixe_simultane_ne_fabrique_pas_un_debit():
    row = _prefix_signal_row()
    row["leader_fill_evidence_refs"][0]["received_at_ms"] = 1500
    assert discovery_evaluator._signal_prefix_features(row) == {
        "feature_fill_count": 2.0, "feature_burst_rate_hz": None,
        "feature_burst_acceleration_hz_per_s": None}


def test_acceleration_prefixe_exige_trois_receptions_distinctes():
    row = _prefix_signal_row()
    row["signal_ts_ms"] = 2500
    row["confirmation_fill_count"] = 3
    row["member_event_ids_at_signal"].append("e3")
    row["leader_fill_evidence_refs"][1].update(event_ts_ms=1990, received_at_ms=2000)
    row["leader_fill_evidence_refs"].append(dict(row["leader_fill_evidence_refs"][1],
                                                  event_id="e3", event_ts_ms=2490, received_at_ms=2500))
    features = discovery_evaluator._signal_prefix_features(row)
    assert features["feature_burst_rate_hz"] == pytest.approx(4 / 3)
    assert features["feature_burst_acceleration_hz_per_s"] == pytest.approx(4 / 3)
    row["leader_fill_evidence_refs"][1]["received_at_ms"] = 2500
    assert discovery_evaluator._signal_prefix_features(row)["feature_burst_acceleration_hz_per_s"] is None


def test_prefixe_du_jaunisseur_canonique_reste_invariant_aux_fills_ulterieurs():
    from hl_observer.backtesting.copy_vault_causal_selection import (
        cluster_metaorders,
        select_observed_continuations,
    )

    entries = [_observed_signal(f"e{i}", at, "vault") for i, at in enumerate((1000, 2000, 2500, 3000))]
    for row in entries[1:]:
        row.update(action="ADD", dir="Open Long")

    def prefix_features(events):
        clusters, _ = cluster_metaorders(events)
        candidates, _ = select_observed_continuations(clusters, required_observed_fills=3)
        assert len(candidates) == 1
        candidate = candidates[0]
        ids = candidate["member_event_ids_at_signal"]
        row = dict(candidate, leader_fill_evidence_status="SAFE_CAUSAL_COMPLETE",
                   leader_fill_evidence_refs=[ref for ref in candidate["source_evidence_refs"]
                                              if ref["event_id"] in ids])
        return discovery_evaluator._signal_prefix_features(row)

    prefix = prefix_features(entries[:3])
    assert prefix == prefix_features(entries)
    assert prefix["feature_fill_count"] == 3.0
    assert prefix["feature_burst_acceleration_hz_per_s"] == pytest.approx(4 / 3)
@pytest.mark.parametrize(
    "context",
    [
        None,
        {},
        {"cost_model": {}},
        {"cost_model": {"family_trial_count": 0}},
        {"cost_model": {"family_trial_count": True}},
        {"cost_model": {"family_trial_count": "24"}},
    ],
)
def test_evaluate_requires_explicit_positive_family_trial_count_before_loading_rows(
    monkeypatch, context
) -> None:
    monkeypatch.setattr(discovery_evaluator, "_load_rows", lambda: [])

    with pytest.raises(ValueError, match="family_trial_count"):
        discovery_evaluator.evaluate(
            {"mechanism": "TOXICITY_VETO", "keep_fraction": 0.5},
            context=context,
        )


def _write_empty_identity_report(path, *, fingerprint: str | None, cutoff_ms: int | None) -> None:
    payload = {
        "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
        "paper_read_only": True,
        "real_execution": False,
        "trades": [],
    }
    if fingerprint is not None:
        payload["dataset_fingerprint"] = fingerprint
    if cutoff_ms is not None:
        payload["data_cutoff_ms"] = cutoff_ms
    path.write_text(json.dumps(payload), encoding="utf-8")


def _identity_context(*, fingerprint: str, cutoff: str = "2027-01-15T08:00:00Z") -> dict:
    return {
        "phase": "train_search",
        "data_fingerprint": fingerprint,
        "data_cutoff_utc": cutoff,
        "cost_model": {"family_trial_count": 24},
    }


@pytest.mark.parametrize("phase", [None, "feasibility", "oos", "forward", "certification"])
def test_tournoi_train_refuse_les_phases_qui_ne_sont_pas_train_search(
    monkeypatch, phase: str | None
) -> None:
    monkeypatch.setattr(
        discovery_evaluator,
        "_load_rows",
        lambda **_kwargs: pytest.fail("a phase mismatch must be rejected before report I/O"),
    )
    context = _identity_context(fingerprint="sha256:dataset")
    context["phase"] = phase

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=context,
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["TRAIN_ONLY_EVALUATOR_PHASE_REQUIRED"]
    assert result["sample_count"] is None
    assert result["net_usd"] is None


def test_evaluate_bloque_un_fingerprint_de_dataset_different_du_rapport(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    _write_empty_identity_report(
        report, fingerprint="sha256:actual-dataset", cutoff_ms=1_800_000_000_000
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=_identity_context(fingerprint="sha256:stale-dataset"),
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["DATA_FINGERPRINT_MISMATCH"]
    assert result["net_usd"] is None


def test_evaluate_bloque_une_coupure_differente_de_la_coupure_du_rapport(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    _write_empty_identity_report(
        report, fingerprint="sha256:actual-dataset", cutoff_ms=1_800_000_000_000
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=_identity_context(
            fingerprint="sha256:actual-dataset", cutoff="2027-01-15T08:00:01Z"
        ),
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["DATA_CUTOFF_MISMATCH"]
    assert result["net_usd"] is None


def test_evaluate_bloque_un_rapport_sans_identite_de_dataset(monkeypatch, tmp_path) -> None:
    report = tmp_path / "raw.json"
    _write_empty_identity_report(report, fingerprint=None, cutoff_ms=None)
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=_identity_context(fingerprint="sha256:unverifiable"),
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["REPORT_DATA_IDENTITY_UNVERIFIED"]
    assert result["net_usd"] is None


def test_evaluate_identite_alignee_ne_transforme_pas_un_rapport_vide_en_pnl(
    monkeypatch, tmp_path
) -> None:
    report = tmp_path / "raw.json"
    _write_empty_identity_report(
        report, fingerprint="sha256:actual-dataset", cutoff_ms=1_800_000_000_000
    )
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", report)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)

    result = discovery_evaluator.evaluate(
        {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5},
        context=_identity_context(fingerprint="sha256:actual-dataset"),
    )

    assert result["candidate_verdict"] == "BLOCKED"
    assert result["candidate_reasons"] == ["TRAIN_DATA_UNAVAILABLE"]
    assert result["net_usd"] is None
@pytest.mark.parametrize("trial_count", [0, True, 1.0, "24", None])
def test_feature_rows_rejects_missing_or_coerced_trial_count(trial_count) -> None:
    with pytest.raises(ValueError, match="family_trial_count"):
        evaluate_feature_rows(
            [],
            mechanism="TOXICITY_VETO",
            keep_fraction=0.5,
            family_trial_count=trial_count,
        )

@pytest.mark.parametrize(("results", "expected_pf", "status"), [
    ([2.0] * 12, None, "NO_LOSSES"),
    ([0.0] * 12, None, "NO_NONZERO_PNL"),
    ([2.0, -1.0] * 6, 2.0, "MEASURED"),
])
def test_profit_factor_sans_pertes_ne_fabrique_pas_un_nombre(results, expected_pf, status):
    rows = _rows()
    for row, net in zip(rows, results, strict=True):
        _set_zero_funding_net(row, net)
    result = evaluate_feature_rows(rows, mechanism="BURST_ACCELERATION",
                                   keep_fraction=1.0, family_trial_count=24)
    assert result["pf"] == expected_pf
    assert result["pf_status"] == status

def test_budget_train_independant_du_nombre_de_lignes_oos(monkeypatch):
    train = _rows()
    contexte = _identity_context(fingerprint="sha256:dataset")
    params = {"mechanism": "BURST_ACCELERATION", "keep_fraction": 1.0}
    monkeypatch.setattr(discovery_evaluator, "_load_rows", lambda **kwargs: train)
    reference = discovery_evaluator.evaluate(params, budget=0.5, context=contexte)
    oos = [{**row, "trade_id": "oos-" + row["trade_id"], "walk_forward_segment": "oos",
            "signal_ts_ms": row["signal_ts_ms"] + 20 * 86_400_000} for row in train]
    monkeypatch.setattr(discovery_evaluator, "_load_rows", lambda **kwargs: train + oos)
    modifie = discovery_evaluator.evaluate(params, budget=0.5, context=contexte)
    assert modifie["train_row_count"] == reference["train_row_count"] == 6
    assert modifie["selected_trade_ids"] == reference["selected_trade_ids"]

@pytest.mark.parametrize("valeur", [0, -0.5, 1.01, float("nan"), float("inf"), True, "0.5", None])
@pytest.mark.parametrize("champ", ["budget", "keep_fraction"])
def test_tournoi_refuse_parametres_invalides_avant_lecture(monkeypatch, valeur, champ):
    monkeypatch.setattr(discovery_evaluator, "_load_rows",
                        lambda **kwargs: pytest.fail("invalid inputs must not read data"))
    params = {"mechanism": "BURST_ACCELERATION", "keep_fraction": 0.5}
    budget = 1.0
    if champ == "budget":
        budget = valeur
    else:
        params[champ] = valeur
    with pytest.raises(ValueError, match=champ):
        discovery_evaluator.evaluate(params, budget=budget, context=_identity_context(fingerprint="sha256:dataset"))


def test_budget_ne_separe_pas_les_signaux_simultanes(monkeypatch):
    rows = _rows()[:3]
    rows[1]["signal_ts_ms"] = rows[0]["signal_ts_ms"]
    monkeypatch.setattr(discovery_evaluator, "_load_rows", lambda **kwargs: rows)
    result = discovery_evaluator.evaluate({"mechanism": "BURST_ACCELERATION", "keep_fraction": 1.0},
                                          budget=0.1, context=_identity_context(fingerprint="sha256:dataset"))
    assert result["train_row_count"] == 2


def test_chargeur_ne_transmet_pas_le_oos_aux_caracteristiques_train(monkeypatch, tmp_path):
    train = {"trade_id": "train", "signal_ts_ms": 1_800_000_000_000, "walk_forward_segment": "train",
             "vault": "v", "coin": "ETH", "direction": 1}
    heldout = {**train, "trade_id": "oos", "signal_ts_ms": train["signal_ts_ms"] - 1000,
               "walk_forward_segment": "oos"}
    payload = {"schema_version": "hypersmart.copy_vault_executable_campaign.v1", "paper_read_only": True,
               "real_execution": False, **_train_bounds_payload(), "trades": [heldout, train]}
    rapport = tmp_path / "raw.json"
    rapport.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(discovery_evaluator, "RAW_REPORT", rapport)
    monkeypatch.setattr(discovery_evaluator, "_CACHE", None)
    assert [r["trade_id"] for r in discovery_evaluator._load_rows()] == ["train"]
