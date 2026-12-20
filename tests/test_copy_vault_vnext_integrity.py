from __future__ import annotations

from pathlib import Path

from hl_observer.backtesting import copy_vault_vnext_integrity as module


def _valid_raw() -> dict[str, object]:
    return {
        "universe_integrity": {
            "universe_complete": True,
            "correlations_complete": True,
            "complete_universe": ["A", "B"],
            "observed_survivors": ["A"],
            "cohort": [
                {"wallet": "A", "liquide": False},
                {"wallet": "B", "liquide": True},
            ],
            "correlations": [
                {"left": "A", "right": "B", "correlation": 0.2},
            ],
            "entity_groups": {"A": "entity-a", "B": "entity-b"},
            "behavioral_fingerprint": {
                "complete": True,
                "wallet_fills": {
                    "A": [
                        {"ts_ms": 0, "coin": "BTC", "maker": True},
                        {"ts_ms": 1_000, "coin": "BTC", "maker": False},
                        {"ts_ms": 2_000, "coin": "BTC", "maker": True},
                    ],
                    "B": [
                        {"ts_ms": 0, "coin": "ETH", "maker": False},
                        {"ts_ms": 5_000, "coin": "ETH", "maker": False},
                        {"ts_ms": 10_000, "coin": "ETH", "maker": False},
                    ],
                },
            },
        }
    }


def test_missing_integrity_evidence_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(
        module,
        "evaluate_copy_vault_universe_integrity",
        lambda **_kwargs: {"eligible": False, "reasons": ["UNIVERSE_NOT_DECLARED"]},
    )

    evidence = module.evaluate_copy_vault_vnext_integrity({})

    assert evidence["eligible"] is False
    assert "UNIVERSE_INTEGRITY_INPUT_MISSING" in evidence["reasons"]
    assert evidence["paper_read_only"] is True
    assert evidence["real_execution"] is False


def test_missing_behavioral_fingerprint_evidence_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(
        module,
        "evaluate_copy_vault_universe_integrity",
        lambda **_kwargs: {"eligible": True, "reasons": []},
    )
    raw = _valid_raw()
    del raw["universe_integrity"]["behavioral_fingerprint"]  # type: ignore[index]

    evidence = module.evaluate_copy_vault_vnext_integrity(raw)

    assert evidence["eligible"] is False
    assert "BEHAVIORAL_FINGERPRINT_EVIDENCE_MISSING" in evidence["reasons"]
    assert evidence["behavioral_fingerprint"]["present"] is False


def test_json_correlation_rows_are_adapted_and_candidate_stays_eligible(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def evaluate(**kwargs):
        captured.update(kwargs)
        return {"eligible": True, "reasons": []}

    monkeypatch.setattr(module, "evaluate_copy_vault_universe_integrity", evaluate)
    evidence = module.evaluate_copy_vault_vnext_integrity(_valid_raw())
    gated = module.gate_copy_vault_candidate(
        {
            "status": "ROBUST_TRAIN_CANDIDATE",
            "selection_eligible": True,
            "physical_freeze_allowed": True,
            "freeze_candidate_sha256": "abc",
        },
        evidence,
    )

    assert captured["correlations"] == {("a", "b"): 0.2}
    assert evidence["eligible"] is True
    assert gated["selection_eligible"] is True
    assert gated["physical_freeze_allowed"] is True
    assert gated["freeze_candidate_sha256"] == "abc"


def test_incomplete_correlation_coverage_clears_freeze_candidate(monkeypatch) -> None:
    monkeypatch.setattr(
        module,
        "evaluate_copy_vault_universe_integrity",
        lambda **_kwargs: {"eligible": True, "reasons": []},
    )
    raw = _valid_raw()
    raw["universe_integrity"]["correlations_complete"] = False  # type: ignore[index]

    evidence = module.evaluate_copy_vault_vnext_integrity(raw)
    gated = module.gate_copy_vault_candidate(
        {
            "status": "ROBUST_TRAIN_CANDIDATE",
            "selection_eligible": True,
            "physical_freeze_allowed": True,
            "freeze_candidate_sha256": "abc",
        },
        evidence,
    )

    assert evidence["eligible"] is False
    assert "CORRELATION_COVERAGE_UNPROVEN" in evidence["reasons"]
    assert gated["selection_eligible"] is False
    assert gated["physical_freeze_allowed"] is False
    assert gated["freeze_candidate_sha256"] is None
    assert gated["universe_integrity"]["eligible"] is False


def test_malformed_cohort_and_nonfinite_correlation_fail_closed(monkeypatch) -> None:
    def evaluate(**kwargs):
        for row in kwargs["cohort"]:
            row.get("wallet")
        return {"eligible": True, "reasons": []}

    monkeypatch.setattr(module, "evaluate_copy_vault_universe_integrity", evaluate)
    raw = _valid_raw()
    raw["universe_integrity"]["cohort"] = ["not-a-row"]  # type: ignore[index]
    raw["universe_integrity"]["correlations"] = [  # type: ignore[index]
        {"left": "A", "right": "B", "correlation": float("nan")}
    ]

    evidence = module.evaluate_copy_vault_vnext_integrity(raw)

    assert evidence["eligible"] is False
    assert "COHORT_EVIDENCE_INVALID" in evidence["reasons"]
    assert "CORRELATION_EVIDENCE_INVALID" in evidence["reasons"]


def test_correlations_declarees_completes_exigent_une_couverture_reelle() -> None:
    for correlations in (
        [],
        [{"left": "A", "right": "A", "correlation": 0.2}],
        [{"left": "A", "right": "B", "correlation": 1.5}],
        [{"left": "A", "right": "B", "correlation": True}],
        [{"left": "A", "right": "B", "correlation": 0.2},
         {"left": "B", "right": "A", "correlation": 0.3}],
        [{"left": "A", "right": "C", "correlation": 0.2}],
    ):
        raw = _valid_raw()
        raw["universe_integrity"]["correlations"] = correlations  # type: ignore[index]
        evidence = module.evaluate_copy_vault_vnext_integrity(raw)
        assert evidence["eligible"] is False
        assert "CORRELATION_COVERAGE_UNPROVEN" in evidence["reasons"]


def test_groupes_absents_ne_prouvent_pas_l_independance_des_wallets() -> None:
    raw = _valid_raw()
    raw["universe_integrity"]["entity_groups"] = {"A": "entity-a"}  # type: ignore[index]
    evidence = module.evaluate_copy_vault_vnext_integrity(raw)
    assert evidence["eligible"] is False
    assert "ENTITY_GROUP_COVERAGE_UNPROVEN" in evidence["reasons"]


def test_univers_et_cohorte_ne_peuvent_pas_doubler_une_liquidation() -> None:
    raw = _valid_raw()
    raw["universe_integrity"]["complete_universe"] = ["A", "a", "B"]  # type: ignore[index]
    evidence = module.evaluate_copy_vault_vnext_integrity(raw)
    assert evidence["eligible"] is False and "UNIVERSE_EVIDENCE_INVALID" in evidence["reasons"]
    raw = _valid_raw()
    raw["universe_integrity"]["cohort"] = [  # type: ignore[index]
        {"wallet": "A", "liquide": "false"}, {"wallet": "B", "liquide": True},
        {"wallet": "B", "liquide": True},
    ]
    evidence = module.evaluate_copy_vault_vnext_integrity(raw)
    assert evidence["eligible"] is False and "COHORT_EVIDENCE_INVALID" in evidence["reasons"]


def test_behaviorally_related_wallets_require_same_declared_entity() -> None:
    raw = _valid_raw()
    raw["universe_integrity"]["behavioral_fingerprint"] = {  # type: ignore[index]
        "complete": True,
        "wallet_fills": {
            "A": [
                {"ts_ms": 0, "coin": "BTC", "maker": True},
                {"ts_ms": 1_000, "coin": "ETH", "maker": False},
                {"ts_ms": 2_000, "coin": "BTC", "maker": True},
                {"ts_ms": 3_000, "coin": "ETH", "maker": False},
            ],
            "B": [
                {"ts_ms": 100, "coin": "BTC", "maker": True},
                {"ts_ms": 1_100, "coin": "ETH", "maker": False},
                {"ts_ms": 2_100, "coin": "BTC", "maker": True},
                {"ts_ms": 3_100, "coin": "ETH", "maker": False},
            ],
        },
    }

    evidence = module.evaluate_copy_vault_vnext_integrity(raw)

    assert evidence["eligible"] is False
    assert "BEHAVIORAL_ENTITY_NORMALIZATION_MISSING" in evidence["reasons"]
    assert evidence["behavioral_fingerprint"]["related_wallet_groups"] == [["a", "b"]]


def test_economic_pack_wires_integrity_before_copy_reports() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "src" / "hl_observer" / "backtesting" / "economic_vnext_pack.py").read_text(
        encoding="utf-8"
    )

    evaluate = text.index("copy_integrity = evaluate_copy_vault_vnext_integrity(copy_raw)")
    gate_family = text.index("copy = gate_copy_vault_candidate(copy, copy_integrity)")
    gate_v5 = text.index("copy_v5 = gate_copy_vault_candidate(copy_v5, copy_integrity)")
    write_reports = text.index("paths = {")
    assert evaluate < gate_family < gate_v5 < write_reports
    assert '"copy_vault_universe_integrity": copy_integrity' in text
