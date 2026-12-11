import pytest

from tools.construire_calibration_edge import _ms, _resume_bande


@pytest.mark.parametrize("value", [10**400, float("inf"), float("nan"), True, 0, -1])
def test_invalid_or_unrepresentable_source_timestamps_are_rejected(value):
    assert _ms(value) is None


def test_epoch_seconds_are_converted_to_milliseconds():
    assert _ms(1_700_000_000) == 1_700_000_000_000


def test_millisecond_timestamps_are_preserved():
    assert _ms(1_700_000_000_000) == 1_700_000_000_000


def _episode(index, *, day=None, edge=None):
    day = day if day is not None else index % 5
    return {
        "leader_id": f"leader-{index % 10}",
        "episode_id": f"episode-{index}",
        "day_utc": f"2026-01-{day + 1:02d}",
        "band": [0, 1000],
        "coin": "BTC",
        "side": "LONG",
        "edge_bps": float(index % 7 if edge is None else edge),
    }


def test_repeated_episode_is_counted_once_and_never_opens_a_band():
    duplicated = _episode(1)
    summary = _resume_bande([dict(duplicated) for _ in range(200)])

    assert summary["sample_size_raw"] == 200
    assert summary["sample_size_unique_episodes"] == 1
    assert summary["duplicate_observations_removed"] == 199
    assert summary["effective_sample_size"] == 1
    assert summary["measurable"] is False
    assert summary["edge_bps"] is None
    assert summary["bootstrap_ci_95_bps"] is None


def test_multiple_utc_days_report_day_cluster_support_and_diagnostic_interval():
    observations = [_episode(i) for i in range(200)]

    summary = _resume_bande(observations)

    assert summary["measurable"] is True
    assert summary["sample_size_unique_episodes"] == 200
    assert summary["effective_sample_size"] == 5
    assert summary["utc_day_cluster_count"] == 5
    assert summary["bootstrap_ci_95_bps"] is not None
    assert summary["uncertainty_method"] == "DETERMINISTIC_UTC_DAY_CLUSTER_BOOTSTRAP_DIAGNOSTIC"
    assert "n'est pas établie" in summary["independence_caveat"]
    assert _resume_bande(observations) == summary


def test_conflicting_repeated_episode_is_excluded_instead_of_cherry_picked():
    observations = [_episode(i) for i in range(200)]
    conflict = dict(observations[0], edge_bps=999.0)
    observations.append(conflict)

    summary = _resume_bande(observations)

    assert summary["conflicting_episode_identities_excluded"] == 1
    assert summary["sample_size_unique_episodes"] == 199
    assert summary["measurable"] is False
    assert summary["edge_bps"] is None


def test_missing_identity_is_not_synthesized_from_row_contents():
    observations = [_episode(i) for i in range(200)]
    observations[0].pop("episode_id")

    summary = _resume_bande(observations)

    assert summary["observations_without_stable_identity"] == 1
    assert summary["sample_size_unique_episodes"] == 199


def test_same_day_duplication_does_not_replace_minimum_day_coverage():
    observations = [_episode(i, day=0) for i in range(200)]

    summary = _resume_bande(observations)

    assert summary["sample_size_unique_episodes"] == 200
    assert summary["effective_sample_size"] == 1
    assert summary["measurable"] is False
