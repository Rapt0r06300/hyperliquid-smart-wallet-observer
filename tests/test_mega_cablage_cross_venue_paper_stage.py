"""Cross-Venue cannot materialize PAPER positions through the legacy stage."""

import pytest

from hl_observer.mega_cablage.cross_venue_paper_stage import executer_paire_cross_venue
from hl_observer.simulation.paper_ledger import PaperLedger


def test_cross_venue_stage_refuses_before_building_books_or_mutating_ledger() -> None:
    ledger = PaperLedger(starting_balance_usdc=100.0, session_id="disabled-cross-venue")
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:cross_venue_dislocation"):
        executer_paire_cross_venue(
            coin="BTC", venue1="HYPERLIQUID", venue2="BINANCE", action1="BUY", action2="SELL",
            notional_usdc=100.0, ts_ms=1_000_000, latences_ms=(),
            carnet1_entree={}, carnet2={}, carnet1_unwind={}, ledger=ledger,
        )
    assert ledger.positions == {}
    assert ledger.verify_event_chain() is True
