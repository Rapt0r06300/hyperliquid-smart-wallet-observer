from __future__ import annotations

from pathlib import Path

import pytest

from hl_observer.research.experiment_protocol import ExperimentSpec, SpecValidationError
from tools.codex_quant_experiment import run_experiment


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = REPO_ROOT / ".agents" / "skills" / "alina-quant-research"


def test_active_research_guidance_matches_current_economic_contract() -> None:
    paths = (
        SKILL_ROOT / "SKILL.md",
        SKILL_ROOT / "references" / "discovery-v31.md",
        SKILL_ROOT / "references" / "discovery-v32.md",
    )
    texts = [path.read_text(encoding="utf-8").casefold() for path in paths]

    for text in texts:
        assert "100 usd" in text
        assert "copy-vault" in text
        assert "objectif quotidien fixe" in text or "no fixed daily" in text
        assert "+4 usd net/day" not in text
        assert "+5.00 usd net/day" not in text
        assert "200 usd paper capital" not in text

    for text in texts[1:]:
        assert "disabled_by_scope" in text


def test_experiment_spec_example_and_allowlist_are_copy_vault_only() -> None:
    text = (SKILL_ROOT / "references" / "experiment-spec.md").read_text(encoding="utf-8").casefold()

    assert '"family": "copy_vault"' in text
    assert "`family`: `copy_vault` only." in text
    family_field = text.split("`family`:", maxsplit=1)[1].split("\n\n", maxsplit=1)[0]
    assert "lead_lag" not in family_field
    assert "cross_venue_dislocation_v2" not in family_field
    assert "held-out" in text or "holdout" in text


def test_canonical_spec_forbids_adaptive_search_on_held_out_phases() -> None:
    text = (
        REPO_ROOT
        / "docs"
        / "superpowers"
        / "specs"
        / "2026-09-25-manual-phase-orchestrator-design.md"
    ).read_text(encoding="utf-8").casefold()

    assert "rejects `oos`, `forward` and `certification` phases for every evaluator" in text
    assert "before cache lookup, evaluator resolution, compute setup or artifact creation" in text
    assert "caller-supplied path strings cannot authenticate receipts or produce `proven`" in text


@pytest.mark.parametrize("phase", ["oos", "forward", "certification"])
def test_generic_optimizer_cannot_tune_on_held_out_phases(
    monkeypatch, tmp_path: Path, phase: str
) -> None:
    payload = {
        "schema_version": 1,
        "experiment_id": f"cv-heldout-{phase}",
        "family": "copy_vault",
        "hypothesis_id": "H-CV-heldout-isolation",
        "phase": phase,
        "base_sha": "a" * 40,
        "data_fingerprint": "sha256:fixture-only",
        "data_cutoff_utc": "2026-09-09T17:00:00Z",
        "evaluator": "hl_observer.fake_quant:evaluate",
        "search_space": {"threshold": [1, 2]},
        "engine": "random",
        "budget": {"max_trials": 2},
        "seed": 7,
        "cost_model": {"fees": "fixture-only"},
        "split_config": {"kind": "fixture-only"},
    }
    spec = ExperimentSpec.from_mapping(payload)

    monkeypatch.setattr(
        "tools.codex_quant_experiment.resolve_evaluator",
        lambda _: pytest.fail("held-out phase must be rejected before evaluator resolution"),
    )
    monkeypatch.setattr(
        "tools.codex_quant_experiment._configure_cpu_first_local_compute",
        lambda: pytest.fail("held-out phase must be rejected before compute setup"),
    )

    with pytest.raises(SpecValidationError, match="held-out.*canonical.*validator"):
        run_experiment(
            spec,
            runtime_root=tmp_path / "experiments",
            current_sha="a" * 40,
        )

    assert not (tmp_path / "experiments").exists()
