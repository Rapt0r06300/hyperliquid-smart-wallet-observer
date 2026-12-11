from __future__ import annotations

from pathlib import Path

from hl_observer.agent.dead_zones_hypersmart import registre_officiel


def test_d319_copy_edge_is_explicitly_historical_and_source_linked() -> None:
    receipt = (
        Path(__file__).resolve().parents[1]
        / "docs/audit/PREUVE_ABSENCE_EDGE_COPYTRADING.md"
    )
    assert receipt.is_file()

    result = registre_officiel().examiner(
        "copier les fills publics des whales",
        entree="fill_public_leader",
    )

    assert result.refuse
    message = result.motif
    assert "historique" in message.lower()
    assert "PnL paper actuel" in message
    assert "partiellement non réconciliée" in message
    assert "agrégateur ni l'horizon exacts" in message
    assert "PREUVE_ABSENCE_EDGE_COPYTRADING.md" in message
    assert "net median" not in message.lower()
