"""Cross-Venue economic execution is outside the active Copy-Vault scope."""

import pytest

from hl_observer.paper_trading.cross_venue_execution import execute_non_atomic_cross_venue


def test_non_atomic_execution_refuses_before_reading_inputs_or_mutating_a_ledger() -> None:
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:cross_venue_dislocation"):
        execute_non_atomic_cross_venue(
            None,
            latency_distribution=None,
            base=None,
            stress_p95=None,
            stress_p99=None,
            ledger=None,
        )
