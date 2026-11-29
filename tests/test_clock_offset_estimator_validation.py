"""Regression tests for fail-closed NTP clock sample validation."""

from __future__ import annotations

import pytest

from hl_observer.realtime.clock_offset import (
    ClockSample,
    estimate_clock_offset,
    estimate_offset_one_way,
)


@pytest.mark.parametrize(
    "sample",
    [
        ClockSample(t0_local_send_ms=float("nan"), t_server_ms=1000, t1_local_recv_ms=1010),
        ClockSample(t0_local_send_ms=0, t_server_ms=float("inf"), t1_local_recv_ms=10),
        ClockSample(t0_local_send_ms=0, t_server_ms=1000, t1_local_recv_ms=float("nan")),
        ClockSample(t0_local_send_ms=100, t_server_ms=1000, t1_local_recv_ms=99),
        ClockSample(t0_local_send_ms=-1, t_server_ms=1000, t1_local_recv_ms=10),
    ],
)
def test_clock_offset_rejects_nonfinite_or_impossible_ntp_samples(sample):
    estimate = estimate_clock_offset([sample])

    assert estimate.method == "none"
    assert estimate.trusted is False
    assert estimate.samples == 0


def test_clock_offset_ignores_invalid_sample_without_poisoning_valid_sample():
    estimate = estimate_clock_offset(
        [
            ClockSample(t0_local_send_ms=float("nan"), t_server_ms=1000, t1_local_recv_ms=1010),
            ClockSample(t0_local_send_ms=0, t_server_ms=1100, t1_local_recv_ms=200),
        ]
    )

    assert estimate.method == "ntp"
    assert estimate.trusted is True
    assert estimate.samples == 1
    assert estimate.offset_ms == 1000.0


def test_one_way_clock_offset_ignores_nonfinite_pairs_and_fails_closed_when_empty():
    estimate = estimate_offset_one_way(
        [(float("nan"), 1000.0), (4000.0, 3100.0)]
    )

    assert estimate.method == "one_way_lower_bound"
    assert estimate.trusted is False
    assert estimate.samples == 1
    assert estimate.offset_ms == 900.0

    empty = estimate_offset_one_way([(float("inf"), 1000.0)])
    assert empty.method == "none"
    assert empty.trusted is False
    assert empty.samples == 0
