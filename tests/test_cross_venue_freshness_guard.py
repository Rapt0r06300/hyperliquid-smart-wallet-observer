"""The Cross-Venue execution API remains closed regardless of its market inputs."""

import pytest

from hl_observer.paper_trading.cross_venue_execution import execute_non_atomic_cross_venue


def test_stale_or_fresh_books_cannot_bypass_disabled_strategy_scope() -> None:
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:cross_venue_dislocation"):
        execute_non_atomic_cross_venue(
            None,
            latency_distribution=None,
            base=None,
            stress_p95=None,
            stress_p99=None,
            ledger=None,
        )
