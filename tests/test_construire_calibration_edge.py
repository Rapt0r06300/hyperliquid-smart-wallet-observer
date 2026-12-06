import pytest

from tools.construire_calibration_edge import _ms


@pytest.mark.parametrize("value", [10**400, float("inf"), float("nan"), True, 0, -1])
def test_invalid_or_unrepresentable_source_timestamps_are_rejected(value):
    assert _ms(value) is None


def test_epoch_seconds_are_converted_to_milliseconds():
    assert _ms(1_700_000_000) == 1_700_000_000_000


def test_millisecond_timestamps_are_preserved():
    assert _ms(1_700_000_000_000) == 1_700_000_000_000
