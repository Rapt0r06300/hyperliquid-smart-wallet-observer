from __future__ import annotations

import json
import os
from copy import deepcopy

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
                "feature_size_acceleration": 0.5 + index * 0.1,
                "feature_prior_consensus": index % 5,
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
        return {"meta-a": {"feature_fill_count": float(feature_builds["count"])}}

    monkeypatch.setattr(discovery_evaluator, "_metaorder_feature_index", build_features)

    first = discovery_evaluator._load_rows()
    cached = discovery_evaluator._load_rows()
    assert first[0]["feature_fill_count"] == cached[0]["feature_fill_count"] == 1.0
    assert feature_builds["count"] == 1

    source_state["version"] = "fills-v2"
    refreshed = discovery_evaluator._load_rows()

    assert refreshed[0]["feature_fill_count"] == 2.0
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
        row["net_pnl_usd"] = 10.0 if index % 2 else -10.0
        row["gross_pnl_usd"] = row["net_pnl_usd"] + 1.0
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

    assert result["sample_count"] == 9
    assert result["distinct_days"] == 9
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
        row["net_pnl_usd"] *= 0.1
        row["gross_pnl_usd"] = row["net_pnl_usd"] + 1.0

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
        feature_prior_consensus=0.0,
        net_pnl_usd=0.6,
        gross_pnl_usd=1.6,
    )
    rows[1].update(
        trade_id="first-open-position",
        signal_ts_ms=start + 86_400_000,
        entry_ts_ms=start + 86_401_000,
        exit_ts_ms=start + 86_410_000,
        feature_prior_consensus=1.0,
        net_pnl_usd=0.0,
        gross_pnl_usd=1.0,
    )
    rows[2].update(
        trade_id="overlapping-position",
        signal_ts_ms=start + 86_405_000,
        entry_ts_ms=start + 86_406_000,
        exit_ts_ms=start + 86_416_000,
        feature_prior_consensus=2.0,
        net_pnl_usd=5.0,
        gross_pnl_usd=6.0,
    )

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
        feature_prior_consensus=1.0,
    )
    rows[1].update(
        trade_id="z-higher-score",
        signal_ts_ms=start,
        entry_ts_ms=start + 1_000,
        exit_ts_ms=start + 10_000,
        feature_prior_consensus=2.0,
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
        row.pop("feature_prior_consensus")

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

    assert enriched["a"]["feature_prior_consensus"] == 0.0
    assert enriched["b"]["feature_prior_consensus"] == 0.0
    assert enriched["c"]["feature_prior_consensus"] == 2.0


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
        row["feature_fill_count"] = 1.0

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
        row.pop("feature_prior_consensus", None)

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
    counted: dict[float, int] = {}
    original_number = discovery_evaluator._number

    def count_prior_values(value: object) -> float | None:
        if isinstance(value, (int, float)) and 1000 <= value < 1100:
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
        {"trade_id": "exact-exit", "signal_ts_ms": 302, "exit_ts_ms": 302, "vault": "v", "net_pnl_usd": 2000.0},
        {"trade_id": "after-boundary", "signal_ts_ms": 303, "exit_ts_ms": 304, "vault": "v", "net_pnl_usd": 3000.0},
    ]

    enriched = {row["trade_id"]: row for row in _enrich(rows)}

    assert enriched["slow"]["feature_prior_vault_mean_net"] is None
    assert enriched["fast"]["feature_prior_vault_mean_net"] is None
    assert enriched["middle"]["feature_prior_vault_mean_net"] == 10.0
    assert enriched["at-boundary"]["feature_prior_vault_mean_net"] == 37.0
    assert enriched["exact-exit"]["feature_prior_vault_mean_net"] == 37.0
    assert enriched["after-boundary"]["feature_prior_vault_mean_net"] == 622.2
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
