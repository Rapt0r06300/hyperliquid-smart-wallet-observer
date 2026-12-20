"""Le plan Copy-Vault distingue les refus de continuité et de funding."""
from hl_observer.simulation.economic_collection_plan import build_collection_plan


def _plan(grid):
    raw = {"copy_vault": {
        "schema_version": "hypersmart.copy_vault_executable_campaign.v1",
        "calibration": {"selection_eligible": False, "grid": [
            {"diagnostics": diagnostics} for diagnostics in grid
        ]},
    }}
    return build_collection_plan([{"family": "copy_vault"}], raw, now_ms=123)["families"][0]


def test_gaps_et_funding_restent_visibles_sans_promesse_de_simple_attente():
    plan = _plan([
        {"L2_CONNECTION_GAP_CROSSED": 3, "FUNDING_RATES_UNAVAILABLE": 2},
        {"L2_CONNECTION_GAP_CROSSED": 4, "L2_GAP_EPOCH_CROSSED": 1},
    ])
    assert plan["progress"]["replay_coverage_rejections_across_grid"] == {
        "FUNDING_RATES_UNAVAILABLE": 2, "L2_CONNECTION_GAP_CROSSED": 7, "L2_GAP_EPOCH_CROSSED": 1,
    }
    assert plan["future_data_required_only"] is False
    assert any("continuity" in x for x in plan["exact_missing_evidence"])
    assert any("funding settlement" in x for x in plan["exact_missing_evidence"])


def test_compteurs_invalides_non_presentes_comme_mesures():
    plan = _plan([{"L2_CONNECTION_GAP_CROSSED": True, "FUNDING_RATES_UNAVAILABLE": -1}])
    assert plan["progress"]["replay_coverage_rejections_across_grid"] == {}
    assert plan["progress"]["replay_coverage_diagnostics_invalid"] is True
    assert plan["future_data_required_only"] is False
