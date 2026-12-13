from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "comparer_baseline_challengers", ROOT / "tools" / "comparer_baseline_challengers.py"
)
assert SPEC is not None and SPEC.loader is not None
COMPARER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMPARER)
LAB = COMPARER._local_lab


def _contract(selection: str = "a" * 64) -> dict:
    return {
        "schema": "alina.copy_vault_baseline_comparison.v1",
        "family": "copy_vault",
        "selection_digest": selection,
        "source_catalog_sha256": "b" * 64,
        "source_asset_inventory_sha256": "c" * 64,
        "baseline_freeze_sha256": "d" * 64,
        "temporal_windows": {
            "train_start_ms": 100,
            "train_end_ms": 110,
            "validation_start_ms": 113,
            "validation_end_ms": 120,
            "oos_start_ms": 123,
            "oos_end_ms": 130,
            "purge_ms": 3,
            "split_unit": "UTC_DAY",
        },
        "engine_cost_execution_closure_sha256": "e" * 64,
        "paper_capital_usd": COMPARER.PAPER_EQUITY_USD,
        "paper_leverage": LAB.PAPER_LEVERAGE,
    }


def test_producer_contract_binds_dataset_freeze_window_engine_and_stake() -> None:
    bounds = _contract()["temporal_windows"]
    identity = {
        "selection_digest": "a" * 64,
        "source_catalog_sha256": "b" * 64,
        "source_asset_inventory_sha256": "c" * 64,
        "baseline_freeze_sha256": "d" * 64,
        "engine_source_sha256": "e" * 64,
        "bounds": bounds,
    }

    contract = LAB._campaign_comparison_contract(**identity)

    assert contract == _contract()
    assert LAB._campaign_comparison_contract(**{**identity, "baseline_freeze_sha256": None}) is None
    assert LAB._canonical_json_sha256(contract) != LAB._canonical_json_sha256(
        LAB._campaign_comparison_contract(**{**identity, "baseline_freeze_sha256": "f" * 64})
    )


def _write_archive(root: Path, contract: dict, rows: list[dict], *,
                   checkpoint_status: str = "BOUNDED_TRAIN_SEARCH_BATCH_COMPLETE",
                   declared_trials: int | None = None) -> Path:
    campaign_dir = root / "runtime/codex_research/copy_vault_continuous_lab" / contract["selection_digest"]
    campaign_dir.mkdir(parents=True)
    contract_sha = LAB._canonical_json_sha256(contract)
    config = {
        "schema": "hypersmart.copy_vault_search_config.v1",
        "family": "copy_vault",
        "paper_capital_usd": COMPARER.PAPER_EQUITY_USD,
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        "heldout_tuning_allowed": False,
        "temporal_windows": contract["temporal_windows"],
        "comparison_contract": contract,
        "comparison_contract_sha256": contract_sha,
    }
    previous = LAB._TRIAL_CHAIN_GENESIS
    previous_attempt = LAB._TRIAL_CHAIN_GENESIS
    chained_rows = []
    chained_attempts = []
    for index, row in enumerate(rows, 1):
        signature = f"{index:064x}"
        attempt = LAB._attempt_with_receipt_chain(
            {
                "schema": "hypersmart.copy_vault_local_attempt.v1",
                "selection_digest": contract["selection_digest"],
                "source_catalog_sha256": contract["source_catalog_sha256"],
                "source_asset_inventory_sha256": contract["source_asset_inventory_sha256"],
                "engine_source_sha256": contract["engine_cost_execution_closure_sha256"],
                "campaign_config_sha256": LAB._canonical_json_sha256(config),
                "comparison_contract": contract,
                "comparison_contract_sha256": contract_sha,
                "sequence_index": index,
                "trial_number": index,
                "parameter_signature": signature,
                "parameters": {},
                "status": "TRIAL_RESERVED",
                "paper_read_only": True,
                "real_execution": False,
            },
            previous_attempt,
        )
        previous_attempt = attempt["attempt_receipt_sha256"]
        chained_attempts.append(attempt)
        chained = {
            "schema": "hypersmart.copy_vault_local_trial.v2",
            "sequence_index": index,
            "trial_number": index,
            "selection_digest": contract["selection_digest"],
            "comparison_contract": contract,
            "comparison_contract_sha256": contract_sha,
            "campaign_config_sha256": LAB._canonical_json_sha256(config),
            "engine_source_sha256": contract["engine_cost_execution_closure_sha256"],
            "attempt_receipt_sha256": attempt["attempt_receipt_sha256"],
            "parameter_signature": signature,
            "status": "ELIGIBLE",
            "closed_trade_count": 10,
            "active_day_count": 3,
            "daily_mean_usd_per_active_day": 0.0,
            **row,
        }
        chained = LAB._trial_with_receipt_chain(chained, previous)
        previous = chained["trial_receipt_sha256"]
        chained_rows.append(chained)
    trial_chain, _ = LAB._campaign_trial_chain(chained_rows)
    attempt_chain, _ = LAB._campaign_attempt_chain(chained_attempts)
    checkpoint = {
        "schema": COMPARER._CHECKPOINT_SCHEMA,
        "status": checkpoint_status,
        "selection_digest": contract["selection_digest"],
        "source_catalog_sha256": contract["source_catalog_sha256"],
        "source_asset_inventory_sha256": contract["source_asset_inventory_sha256"],
        "comparison_contract": contract,
        "comparison_contract_sha256": contract_sha,
        "campaign_config": config,
        "campaign_config_sha256": LAB._canonical_json_sha256(config),
        "engine_source_sha256": contract["engine_cost_execution_closure_sha256"],
        "campaign_trials": len(chained_rows) if declared_trials is None else declared_trials,
        "campaign_attempts": len(chained_attempts),
        "attempt_receipt_count": len(chained_attempts),
        "trial_receipt_chain_sha256": trial_chain,
        "attempt_receipt_chain_sha256": attempt_chain,
    }
    (campaign_dir / "CHECKPOINT.json").write_text(json.dumps(checkpoint), encoding="utf-8")
    (campaign_dir / "TRIALS.jsonl").write_text(
        "".join(json.dumps(row, allow_nan=True) + "\n" for row in chained_rows), encoding="utf-8"
    )
    (campaign_dir / "ATTEMPTS.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in chained_attempts), encoding="utf-8"
    )
    return campaign_dir


def test_archives_are_joined_by_full_contract_not_mtime(tmp_path: Path) -> None:
    wrong = _contract("f" * 64)
    right = _contract()
    _write_archive(tmp_path, wrong, [{"daily_mean_usd_per_active_day": 99.0}])
    _write_archive(tmp_path, right, [{"daily_mean_usd_per_active_day": 0.25}])

    report = COMPARER.challengers_archives(tmp_path, right)

    assert report["status"] == "TRAIN_EXPLORATORY_ONLY"
    assert report["scores"] == [0.25]
    assert report["archives_accepted"] == 1


def test_an_unattested_partial_journal_is_not_compared(tmp_path: Path) -> None:
    contract = _contract()
    _write_archive(tmp_path, contract, [{"daily_mean_usd_per_active_day": 0.5}], declared_trials=2)

    report = COMPARER.challengers_archives(tmp_path, contract)

    assert report["status"] == "UNMEASURABLE"
    assert report["scores"] == []
    assert report["reasons"]["JOURNAL_COMPLETENESS_UNPROVEN"] == 1


def test_running_checkpoint_is_not_a_completed_comparison_archive(tmp_path: Path) -> None:
    contract = _contract()
    _write_archive(tmp_path, contract, [{"daily_mean_usd_per_active_day": 0.5}],
                   checkpoint_status="SEARCH_RUNNING")

    report = COMPARER.challengers_archives(tmp_path, contract)

    assert report["scores"] == []
    assert report["reasons"]["CHECKPOINT_CONTRACT_INVALID"] == 1


def test_corrupt_jsonl_line_prevents_completeness_claim(tmp_path: Path) -> None:
    contract = _contract()
    campaign = _write_archive(tmp_path, contract, [{"daily_mean_usd_per_active_day": 0.5}])
    with (campaign / "TRIALS.jsonl").open("ab") as stream:
        stream.write(b"{truncated\n")

    report = COMPARER.challengers_archives(tmp_path, contract)

    assert report["scores"] == []
    assert report["reasons"]["JOURNAL_COMPLETENESS_UNPROVEN"] == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("daily_mean_usd_per_active_day", True),
        ("daily_mean_usd_per_active_day", "0.25"),
        ("active_day_count", None),
        ("active_day_count", "3"),
        ("active_day_count", -1),
        ("active_day_count", 2.5),
    ],
)
def test_non_economic_rows_are_counted_but_excluded(tmp_path: Path, field, value) -> None:
    contract = _contract()
    _write_archive(tmp_path, contract, [{field: value}])

    report = COMPARER.challengers_archives(tmp_path, contract)

    assert report["status"] == "UNMEASURABLE"
    assert report["scores"] == []
    assert report["rejected_rows"] == 1


def test_zero_is_a_valid_finite_score_and_not_a_positive_result(tmp_path: Path) -> None:
    contract = _contract()
    _write_archive(tmp_path, contract, [{"daily_mean_usd_per_active_day": 0.0}])

    report = COMPARER.challengers_archives(tmp_path, contract)

    assert report["scores"] == [0.0]
    assert sum(score > 0 for score in report["scores"]) == 0


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_scores_are_never_economic_values(value: float) -> None:
    assert not COMPARER._finite_economic_score(value)


def test_all_three_windows_must_have_positive_duration_and_valid_purge() -> None:
    valid = _contract()["temporal_windows"]
    assert all(ok for _, ok, _ in COMPARER.controle_de_fuite(valid))
    for key, value in (
        ("validation_end_ms", 112),
        ("oos_end_ms", 122),
        ("train_end_ms", 100),
        ("purge_ms", -1),
        ("purge_ms", True),
    ):
        invalid = {**valid, key: value}
        assert not all(ok for _, ok, _ in COMPARER.controle_de_fuite(invalid)), key


def test_train_signal_count_uses_both_inclusive_bounds_and_surfaces_bad_times() -> None:
    bounds = _contract()["temporal_windows"]
    rows = [
        {"signal_ts_ms": 99},
        {"signal_ts_ms": 100},
        {"signal_ts_ms": 110},
        {"signal_ts_ms": 111},
        {"signal_ts_ms": True},
    ]

    assert COMPARER.compter_signaux_train(rows, bounds) == (2, 1)


def test_failed_structure_stops_before_reading_market_inputs(monkeypatch, capsys) -> None:
    invalid = dict(COMPARER.BORNES_PAR_DEFAUT)
    invalid["validation_start_ms"] = invalid["train_end_ms"]
    monkeypatch.setattr(COMPARER, "BORNES_PAR_DEFAUT", invalid)

    def forbidden_read(*args, **kwargs):
        raise AssertionError("market corpus must not be read after failed structural controls")

    monkeypatch.setattr(COMPARER, "entrees_de_phase_2", forbidden_read)
    assert COMPARER.main() == 2
    output = capsys.readouterr().out
    assert "BLOQUÉ" in output
    assert "CHALLENGERS" not in output


def _comparatif_temoins():
    empreinte = "a" * 64
    jour = "2026-12-10"
    def ligne(brut, frais, net, nombre):
        return {jour: {"complet": True, "brut_usd": brut, "couts_usd": frais,
                       "net_usd": net, "executions": nombre}}
    return {
        nom: {"preuve_protocole_sha256": empreinte, "capital_usd": 100,
              "jours": valeurs}
        for nom, valeurs in {
            "copie": ligne("0.12", "0.18", "-0.06", 3),
            "filtre": ligne("0.08", "0.05", "0.03", 1),
            "abstention": ligne("0", "0", "0", 0),
        }.items()
    }


def test_comparatif_identifie_un_gain_brut_mange_par_les_couts():
    resultat = COMPARER.comparer_temoins_oos(
        _comparatif_temoins(), jours_attendus=["2026-12-10"], fin_train="2026-12-09")
    assert resultat["diagnostic_copie"] == "GAIN_BRUT_MANGE_PAR_LES_COUTS"
    assert resultat["variantes"]["filtre"]["net_usd"] == "0.03"
    assert resultat["rentabilite_prouvee"] is False


@pytest.mark.parametrize("defaut", ["jour_absent", "partiel", "decalage", "net_faux", "temoin_actif", "train"])
def test_comparatif_refuse_un_temoignage_incomparable(defaut):
    bras = _comparatif_temoins()
    jours = bras["filtre"]["jours"]
    if defaut == "jour_absent":
        jours.clear()
    elif defaut == "partiel":
        jours["2026-12-10"]["complet"] = False
    elif defaut == "decalage":
        bras["filtre"]["preuve_protocole_sha256"] = "b" * 64
    elif defaut == "net_faux":
        jours["2026-12-10"]["net_usd"] = "0.08"
    elif defaut == "temoin_actif":
        bras["abstention"]["jours"]["2026-12-10"]["executions"] = 1
    with pytest.raises(ValueError):
        COMPARER.comparer_temoins_oos(
            bras, jours_attendus=["2026-12-10"], fin_train="2026-12-10" if defaut == "train" else "2026-12-09")
