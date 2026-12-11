from __future__ import annotations

import hashlib
import json
import os

import pytest

from hl_observer.economics.assumptions import EconomicRunMode
from hl_observer.economics.families import build_copy_vault_contract
from hl_observer.economics.proof_binding import audit_economic_contract_receipt
from tools.persist_analysis_scoreboard import build_improvement_ledger, build_receipt, main


def _manifest():
    return {
        "schema_version": "alina.resumable_campaign.v2",
        "campaign_id": "analysis-e3-scoreboard-v2",
        "kind": "scoreboard",
        "creation_phase": "ANALYZE",
        "phase_epoch": 3,
        "source_collection_epoch": 2,
        "collection_cutoff_at_utc": "2026-09-29T10:56:59Z",
        "dataset_selection_id": "phase-2-cutoff",
        "code_sha": "a" * 40,
    }


def _scoreboard():
    return {
        "schema_version": "hypersmart.economic_family_scoreboards.v2",
        "families": {"copy_vault": {"verdict": "MORE_DATA"}},
        "active_families": ["copy_vault"],
        "paper_read_only": True,
        "real_execution": False,
    }


def _environment_receipt(scoreboard_artifact="catalog/economic_family_scoreboards.json"):
    receipt = {
        "schema": "alina.analysis_stage_artifact.v1",
        "analysis_stage": "SCOREBOARD",
        "paper_only": True,
        "read_only": True,
        "real_execution": False,
        "environment_provenance": {"runner": "github-hosted"},
        "scoreboard_artifact": scoreboard_artifact,
    }
    receipt["artifact_digest"] = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return receipt


def test_receipt_binds_current_epoch_selection_and_scoreboard_hash():
    receipt = build_receipt(
        _manifest(),
        _scoreboard(),
        evidence_tag="campaign-evidence-analysis-e3-scoreboard-v2-u0",
        repository="Rapt0r06300/hyperliquid-smart-wallet-observer",
        unit_id="0",
    )
    expected = hashlib.sha256(
        json.dumps(_scoreboard(), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert receipt["phase_epoch"] == 3
    assert receipt["source_collection_epoch"] == 2
    assert receipt["dataset_selection_id"] == "phase-2-cutoff"
    assert receipt["scoreboard_sha256"] == expected
    assert len(receipt["receipt_digest"]) == 64
    assert receipt["real_execution"] is False


def test_receipt_rejects_non_scoreboard_or_unpinned_selection():
    manifest = _manifest()
    manifest["kind"] = "backtest"
    with pytest.raises(ValueError):
        build_receipt(manifest, _scoreboard(), evidence_tag="tag", repository="repo", unit_id="0")

    manifest = _manifest()
    manifest["dataset_selection_id"] = ""
    with pytest.raises(ValueError):
        build_receipt(manifest, _scoreboard(), evidence_tag="tag", repository="repo", unit_id="0")


def test_receipt_rejects_non_paper_scoreboard():
    scoreboard = _scoreboard()
    scoreboard["real_execution"] = True
    with pytest.raises(ValueError):
        build_receipt(_manifest(), scoreboard, evidence_tag="tag", repository="repo", unit_id="0")


def test_receipt_rejects_scoreboard_from_disabled_scope():
    scoreboard = _scoreboard()
    scoreboard["active_families"] = [
        "copy_vault",
        "lead_lag",
        "cross_venue_dislocation_v2",
    ]
    with pytest.raises(ValueError, match="scope"):
        build_receipt(_manifest(), scoreboard, evidence_tag="tag", repository="repo", unit_id="0")


def test_receipt_rejects_scoreboard_without_explicit_scope():
    scoreboard = _scoreboard()
    scoreboard.pop("active_families")
    with pytest.raises(ValueError, match="missing or invalid"):
        build_receipt(_manifest(), scoreboard, evidence_tag="tag", repository="repo", unit_id="0")


def test_receipt_refuse_un_recu_de_phase_scoreboard_modifie_apres_emission():
    stage_receipt = _environment_receipt()
    stage_receipt["environment_provenance"] = {"runner": "local-unbound"}

    with pytest.raises(ValueError, match="artifact digest"):
        build_receipt(
            _manifest(), _scoreboard(), evidence_tag="tag", repository="repo",
            unit_id="0", environment_receipt=stage_receipt,
            scoreboard_artifact_path=stage_receipt["scoreboard_artifact"],
        )


def test_receipt_refuse_un_recu_de_phase_sans_digest():
    stage_receipt = _environment_receipt()
    stage_receipt.pop("artifact_digest")

    with pytest.raises(ValueError, match="artifact digest"):
        build_receipt(
            _manifest(), _scoreboard(), evidence_tag="tag", repository="repo",
            unit_id="0", environment_receipt=stage_receipt,
            scoreboard_artifact_path=stage_receipt["scoreboard_artifact"],
        )


def test_receipt_conserve_le_digest_du_recu_scoreboard_de_phase_valide():
    stage_receipt = _environment_receipt()

    receipt = build_receipt(
        _manifest(), _scoreboard(), evidence_tag="tag", repository="repo",
        unit_id="0", environment_receipt=stage_receipt,
        scoreboard_artifact_path=stage_receipt["scoreboard_artifact"],
    )

    assert receipt["environment_provenance"] == stage_receipt["environment_provenance"]
    assert receipt["environment_receipt_sha256"] == hashlib.sha256(
        json.dumps(stage_receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _full_scoreboard(copy_net, lead_net, cross_net):
    def family(net):
        return {
            "net_pnl_usd": net,
            "closed_positions": 1 if net is not None else 0,
            "verdict": "MORE_DATA",
        }

    return {
        "schema_version": "hypersmart.economic_family_scoreboards.v2",
        "families": {
            "copy_vault": family(copy_net),
            "lead_lag": family(lead_net),
            "cross_venue_dislocation_v2": family(cross_net),
        },
        "paper_read_only": True,
        "real_execution": False,
    }


def _proof_scoreboard(
    net,
    *,
    metric_source="proof_net_pnl_usd",
    verdict="PROMOTE",
    capital=100.0,
    dataset_fingerprint="f" * 64,
    window_shift=0,
    copy_delay_ms=60_000.0,
):
    scoreboard = _full_scoreboard(net, None, None)
    row = scoreboard["families"]["copy_vault"]
    contract = build_copy_vault_contract(
        mode=EconomicRunMode.CERTIFIABLE,
        notional_usd=100.0,
        copy_delay_ms=copy_delay_ms,
        max_reference_lag_ms=30_000.0,
        max_target_lag_ms=30_000.0,
    ).receipt()
    row.update(
        {
            "family": "copy_vault",
            "closed_positions": 30,
            "net_pnl_usd": net,
            "roi_pct": net / 100.0,
            "max_drawdown_usd": 0.5,
            "hit_rate": 0.6,
            "profit_factor": 1.2,
            "oos": {"net_pnl_usd": net / 2.0, "sample_count": 15},
            "forward": {"net_pnl_usd": net / 2.0, "sample_count": 15},
            "placebos": {"beaten": True},
            "liquidatable_net": True,
            "positive_net_proof": True,
            "quality_gates_passed": True,
            "proof_economics": {"net_pnl_usd": net},
            "proof_net_pnl_usd": net,
            "comparison_metric_usd": net,
            "comparison_metric_source": metric_source,
            "measurement_status": "MEASURED",
            "verdict": verdict,
            "starting_capital_usd": capital,
            "economic_contract": contract,
            "economic_binding": audit_economic_contract_receipt(
                contract,
                expected_family="copy_vault",
                require_certifiable_mode=True,
            ),
            "dataset_provenance": {"dataset_fingerprint": dataset_fingerprint},
            "period": {
                "walk_forward_bounds": {
                    "train_start_ms": 1,
                    "train_end_ms": 99,
                    "validation_start_ms": 100,
                    "validation_end_ms": 149,
                    "oos_start_ms": 150,
                    "oos_end_ms": 199,
                },
                "proof_window": {
                    "frozen_at_ms": 100,
                    "proof_start_ms": 200,
                    "completed_cutoff_exclusive_ms": 400 + window_shift,
                    "oos_day_start_ms": 200,
                    "oos_day_end_ms": 299,
                    "forward_start_ms": 300 + window_shift,
                    "forward_end_ms": 399 + window_shift,
                },
            },
        }
    )
    return scoreboard


def _build_proof_ledger(scoreboard, previous=None, *, selection="sel-1", code="a"):
    return build_improvement_ledger(
        scoreboard,
        previous,
        campaign_id="campaign-1",
        phase_epoch=3,
        source_collection_epoch=2,
        dataset_selection_id=selection,
        code_sha=code * 40,
        analysis_stage="OOS",
        unit_id="0",
    )


def test_ledger_etablit_reference_puis_ne_garde_que_les_ameliorations():
    first = build_improvement_ledger(
        _full_scoreboard(-4.0, 1.0, None),
        None,
        campaign_id="backtest-1",
        phase_epoch=3,
        source_collection_epoch=2,
        dataset_selection_id="sel-1",
        code_sha="a" * 40,
        analysis_stage="BACKTEST",
    )
    assert first["families"]["copy_vault"]["latest"]["status"] == "OBSERVATION_NON_PROUVEE"
    assert first["families"]["copy_vault"]["champion"] is None
    assert first["families"]["copy_vault"]["reference_stage"] is None
    assert "lead_lag" not in first["families"]
    assert "cross_venue_dislocation_v2" not in first["families"]

    second = build_improvement_ledger(
        _full_scoreboard(-2.0, 0.5, -1.0),
        first,
        campaign_id="backtest-2",
        phase_epoch=4,
        source_collection_epoch=3,
        dataset_selection_id="sel-2",
        code_sha="b" * 40,
        analysis_stage="BACKTEST",
    )
    copy_row = second["families"]["copy_vault"]
    assert copy_row["latest"]["status"] == "OBSERVATION_NON_PROUVEE"
    assert copy_row["latest"]["delta_vs_previous_champion_usd"] is None
    assert copy_row["champion"] is None

    assert "lead_lag" not in second["families"]
    assert "cross_venue_dislocation_v2" not in second["families"]


def test_ledger_ne_compare_jamais_des_etapes_differentes():
    backtest = build_improvement_ledger(
        _full_scoreboard(-4.0, None, None),
        None,
        campaign_id="backtest-1",
        phase_epoch=3,
        source_collection_epoch=2,
        dataset_selection_id="sel-1",
        code_sha="a" * 40,
        analysis_stage="BACKTEST",
    )
    oos = build_improvement_ledger(
        _full_scoreboard(-10.0, None, None),
        backtest,
        campaign_id="oos-1",
        phase_epoch=3,
        source_collection_epoch=2,
        dataset_selection_id="sel-1",
        code_sha="a" * 40,
        analysis_stage="OOS",
    )
    assert oos["families"]["copy_vault"]["latest"]["status"] == "OBSERVATION_NON_PROUVEE"
    assert oos["families"]["copy_vault"]["stages"]["BACKTEST"]["champion"] is None
    assert oos["families"]["copy_vault"]["stages"]["OOS"]["champion"] is None
    assert oos["families"]["copy_vault"]["reference_stage"] is None


def test_zero_sans_trade_n_est_pas_un_resultat_mesurable():
    scoreboard = _full_scoreboard(0.0, None, None)
    scoreboard["families"]["copy_vault"]["closed_positions"] = 0
    result = build_improvement_ledger(
        scoreboard,
        None,
        campaign_id="backtest-zero",
        phase_epoch=3,
        source_collection_epoch=2,
        dataset_selection_id="sel-1",
        code_sha="a" * 40,
        analysis_stage="BACKTEST",
    )
    assert result["families"]["copy_vault"]["latest"]["status"] == "NON_MESURABLE"
    assert result["families"]["copy_vault"]["champion"] is None


def test_ledger_ne_compare_que_des_preuves_dans_le_meme_contexte_complet():
    first = _build_proof_ledger(_proof_scoreboard(1.0))
    same_context = _build_proof_ledger(
        _proof_scoreboard(1.5), first, code="b"
    )
    row = same_context["families"]["copy_vault"]
    assert row["latest"]["status"] == "AMELIORATION"
    assert row["latest"]["delta_vs_previous_champion_usd"] == 0.5

    other_selection = _build_proof_ledger(
        _proof_scoreboard(2.0), same_context, selection="sel-2", code="c"
    )
    row = other_selection["families"]["copy_vault"]
    assert row["latest"]["status"] == "REFERENCE_ETABLIE"
    assert row["latest"]["delta_vs_previous_champion_usd"] is None
    assert row["champion"] is None
    assert len(row["stages"]["OOS"]["comparison_groups"]) == 2


def test_d55_pnl_observe_sur_une_autre_selection_ne_devient_pas_une_amelioration():
    certified = _build_proof_ledger(_proof_scoreboard(1.0), selection="setA")
    observed = _full_scoreboard(2.0, None, None)
    observed_row = observed["families"]["copy_vault"]
    observed_row.update(
        {
            "family": "copy_vault",
            "closed_positions": 1,
            "verdict": "UNMEASURABLE",
            "measurement_status": "MEASURED",
            "comparison_metric_usd": 2.0,
            "comparison_metric_source": "net_pnl_usd",
        }
    )
    result = build_improvement_ledger(
        observed,
        certified,
        campaign_id="campaign-observed-setB",
        phase_epoch=4,
        source_collection_epoch=3,
        dataset_selection_id="setB",
        code_sha="b" * 40,
        analysis_stage="OOS",
        unit_id="0",
    )
    row = result["families"]["copy_vault"]
    assert row["latest"]["status"] == "OBSERVATION_NON_PROUVEE"
    assert row["latest"]["delta_vs_previous_champion_usd"] is None
    assert row["champion"]["net_pnl_usd"] == 1.0


@pytest.mark.parametrize(
    "context_change",
    [
        {"capital": 200.0},
        {"dataset_fingerprint": "0" * 64},
        {"window_shift": 100},
        {"copy_delay_ms": 61_000.0},
    ],
)
def test_ledger_isole_capital_donnees_fenetre_et_protocole(context_change):
    first = _build_proof_ledger(_proof_scoreboard(1.0))
    other_context = _build_proof_ledger(
        _proof_scoreboard(3.0, **context_change), first, code="b"
    )
    row = other_context["families"]["copy_vault"]
    assert row["latest"]["status"] == "REFERENCE_ETABLIE"
    assert row["latest"]["delta_vs_previous_champion_usd"] is None
    assert row["champion"] is None
    assert len(row["stages"]["OOS"]["comparison_groups"]) == 2


@pytest.mark.parametrize(
    ("mutation", "expected_status"),
    [
        (lambda row: row.update(comparison_metric_source="net_pnl_usd"), "OBSERVATION_NON_PROUVEE"),
        (lambda row: row.update(verdict="UNMEASURABLE"), "OBSERVATION_NON_PROUVEE"),
        (lambda row: row.update(verdict=["PROMOTE"]), "OBSERVATION_NON_PROUVEE"),
        (lambda row: row.update(measurement_status="NON_MESURABLE"), "OBSERVATION_NON_PROUVEE"),
        (lambda row: row.update(proof_net_pnl_usd=True, comparison_metric_usd=True), "OBSERVATION_NON_PROUVEE"),
        (lambda row: row.update(starting_capital_usd=None), "NON_COMPARABLE"),
        (lambda row: row.update(dataset_provenance={}), "NON_COMPARABLE"),
        (lambda row: row.update(period={}), "NON_COMPARABLE"),
        (lambda row: row.update(economic_binding={"ready": False}), "OBSERVATION_NON_PROUVEE"),
    ],
)
def test_ledger_refuse_une_preuve_incomplete_ou_non_admissible(mutation, expected_status):
    scoreboard = _proof_scoreboard(1.0)
    mutation(scoreboard["families"]["copy_vault"])
    ledger = _build_proof_ledger(scoreboard)
    row = ledger["families"]["copy_vault"]
    assert row["latest"]["status"] == expected_status
    assert row["champion"] is None


def test_ledger_rejeu_exact_est_idempotent_mais_sha_different_est_conflit():
    original = _proof_scoreboard(1.0)
    first = _build_proof_ledger(original)
    exact_replay = _build_proof_ledger(original, first)
    exact_row = exact_replay["families"]["copy_vault"]
    assert exact_row["latest"]["status"] == "REFERENCE_ETABLIE"
    assert len(exact_row["stages"]["OOS"]["history"]) == 1

    conflicting = _build_proof_ledger(_proof_scoreboard(-5.0, verdict="KILL"), first)
    conflict_row = conflicting["families"]["copy_vault"]
    assert conflict_row["latest"]["status"] == "CONFLIT_IDENTITE"
    assert len(conflict_row["stages"]["OOS"]["history"]) == 2
    assert conflict_row["champion"]["net_pnl_usd"] == 1.0
    body = dict(conflicting)
    supplied_digest = body.pop("ledger_digest")
    expected_digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    assert supplied_digest == expected_digest

    repeated_conflict = _build_proof_ledger(
        _proof_scoreboard(-5.0, verdict="KILL"), conflicting
    )
    repeated_row = repeated_conflict["families"]["copy_vault"]
    assert repeated_row["latest"]["status"] == "CONFLIT_IDENTITE"
    assert len(repeated_row["stages"]["OOS"]["history"]) == 2


def test_ledger_refuse_un_historique_dont_le_digest_est_invalide():
    previous = _build_proof_ledger(_proof_scoreboard(1.0))
    previous["ledger_digest"] = "0" * 64
    with pytest.raises(ValueError, match="previous improvement ledger digest"):
        _build_proof_ledger(_proof_scoreboard(1.5), previous, code="b")


def test_ledger_quarantaine_un_ancien_champion_sans_contexte_de_preuve():
    legacy = {
        "schema": "alina.economic_improvement_ledger.v2",
        "families": {
            "copy_vault": {
                "stages": {
                    "OOS": {
                        "champion": {
                            "net_pnl_usd": 99.0,
                            "metric_source": "net_pnl_usd",
                            "scoreboard_sha256": "1" * 64,
                        },
                        "history": [],
                    }
                }
            }
        },
    }
    legacy["ledger_digest"] = hashlib.sha256(
        json.dumps(legacy, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    result = _build_proof_ledger(_proof_scoreboard(1.0), legacy)
    row = result["families"]["copy_vault"]
    assert row["latest"]["status"] == "REFERENCE_ETABLIE"
    assert row["champion"]["net_pnl_usd"] == 1.0
    assert row["stages"]["OOS"]["legacy_unverified_champion"]["net_pnl_usd"] == 99.0


def test_cli_refuse_de_confondre_le_recu_et_le_registre_sans_ecraser(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    scoreboard_path = tmp_path / "scoreboard.json"
    shared_output = tmp_path / "shared.json"
    manifest_path.write_text(json.dumps(_manifest()), encoding="utf-8")
    scoreboard_path.write_text(json.dumps(_scoreboard()), encoding="utf-8")
    shared_output.write_text("contenu à préserver\n", encoding="utf-8")

    with pytest.raises(ValueError, match="output paths must be different"):
        main([
            "--campaign-manifest", str(manifest_path),
            "--scoreboard", str(scoreboard_path),
            "--evidence-tag", "tag",
            "--repository", "repo",
            "--unit-id", "0",
            "--output", str(shared_output),
            "--improvement-ledger", str(shared_output),
        ])

    assert shared_output.read_text(encoding="utf-8") == "contenu à préserver\n"


def test_cli_ecriture_atomique_preserve_le_recu_si_le_remplacement_echoue(tmp_path, monkeypatch):
    manifest_path = tmp_path / "manifest.json"
    scoreboard_path = tmp_path / "scoreboard.json"
    output_path = tmp_path / "receipt.json"
    ledger_path = tmp_path / "ledger.json"
    manifest_path.write_text(json.dumps(_manifest()), encoding="utf-8")
    scoreboard_path.write_text(json.dumps(_scoreboard()), encoding="utf-8")
    output_path.write_text("ancien reçu intègre\n", encoding="utf-8")

    def fail_replace(*_args, **_kwargs):
        raise OSError("replacement interrupted")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="replacement interrupted"):
        main([
            "--campaign-manifest", str(manifest_path),
            "--scoreboard", str(scoreboard_path),
            "--evidence-tag", "tag",
            "--repository", "repo",
            "--unit-id", "0",
            "--output", str(output_path),
            "--improvement-ledger", str(ledger_path),
        ])

    assert output_path.read_text(encoding="utf-8") == "ancien reçu intègre\n"
    assert not ledger_path.exists()
    assert list(tmp_path.glob(".receipt.json.*.tmp")) == []


def test_cli_refuse_un_recu_de_phase_qui_pointe_vers_un_autre_scoreboard(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    scoreboard_path = tmp_path / "scoreboard.json"
    environment_path = tmp_path / "environment.json"
    output_path = tmp_path / "receipt.json"
    ledger_path = tmp_path / "ledger.json"
    manifest_path.write_text(json.dumps(_manifest()), encoding="utf-8")
    scoreboard_path.write_text(json.dumps(_scoreboard()), encoding="utf-8")
    environment = _environment_receipt(str(tmp_path / "another-scoreboard.json"))
    environment_path.write_text(json.dumps(environment), encoding="utf-8")

    with pytest.raises(ValueError, match="scoreboard artifact path mismatch"):
        main([
            "--campaign-manifest", str(manifest_path),
            "--scoreboard", str(scoreboard_path),
            "--environment-receipt", str(environment_path),
            "--evidence-tag", "tag",
            "--repository", "repo",
            "--unit-id", "0",
            "--output", str(output_path),
            "--improvement-ledger", str(ledger_path),
        ])

    assert not output_path.exists()
    assert not ledger_path.exists()


def test_cli_persiste_le_recu_quand_le_chemin_scoreboard_est_identique(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    scoreboard_path = tmp_path / "scoreboard.json"
    environment_path = tmp_path / "environment.json"
    output_path = tmp_path / "receipt.json"
    ledger_path = tmp_path / "ledger.json"
    manifest_path.write_text(json.dumps(_manifest()), encoding="utf-8")
    scoreboard_path.write_text(json.dumps(_scoreboard()), encoding="utf-8")
    environment = _environment_receipt(str(scoreboard_path.resolve()))
    environment_path.write_text(json.dumps(environment), encoding="utf-8")

    assert main([
        "--campaign-manifest", str(manifest_path),
        "--scoreboard", str(scoreboard_path),
        "--environment-receipt", str(environment_path),
        "--evidence-tag", "tag",
        "--repository", "repo",
        "--unit-id", "0",
        "--output", str(output_path),
        "--improvement-ledger", str(ledger_path),
    ]) == 0

    saved_receipt = json.loads(output_path.read_text(encoding="utf-8"))
    saved_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert saved_receipt["scoreboard_sha256"] == hashlib.sha256(
        json.dumps(_scoreboard(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert saved_receipt["environment_receipt_sha256"] == hashlib.sha256(
        json.dumps(environment, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert saved_ledger["schema"] == "alina.economic_improvement_ledger.v3"

