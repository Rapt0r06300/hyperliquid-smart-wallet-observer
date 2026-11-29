"""Legacy Cross-Venue annotations cannot create a hedge intent in the active scope."""

import pytest

from hl_observer.mega_cablage.cross_venue_stage import intent_hedge


@pytest.mark.parametrize(
    "inputs",
    [
        {"coin": "BTC", "notional_copie_signe": 60.0, "edge_cross_venue_bps": 5.0},
        {"coin": "BTC", "notional_copie_signe": 60.0, "edge_cross_venue_bps": None},
        {"coin": "", "notional_copie_signe": 60.0, "edge_cross_venue_bps": 5.0},
    ],
)
def test_disabled_cross_venue_never_emits_a_hedge(inputs):
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:cross_venue_dislocation"):
        intent_hedge(**inputs)
