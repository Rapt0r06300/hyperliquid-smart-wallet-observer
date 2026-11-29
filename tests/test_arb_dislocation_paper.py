"""Le moteur Cross-Venue historique reste présent mais ses entrées économiques sont fermées."""
from __future__ import annotations

import pytest

from hl_observer.funding import arb_dislocation_paper as arb


def test_tick_refuse_le_scope_avant_toute_lecture_ou_ecriture(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERSMART_ARB_DISLOCATION_PAPER", "1")
    monkeypatch.setattr(arb, "dernieres_mesures",
                        lambda *a, **k: pytest.fail("lecture économique interdite"))

    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE:cross_venue_dislocation"):
        arb.tick(tmp_path, now=1000.0, session_id="TEST")
    assert not (tmp_path / "runtime").exists()


def test_tick_desactive_preserve_les_positions_et_ledgers_historiques(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERSMART_ARB_DISLOCATION_PAPER", "1")
    fichiers = {
        tmp_path / arb.STORE_RELPATH: b'{"ouvertes":{"BTC":{"notional_usd":50}}}',
        tmp_path / arb.LEDGER_RELPATH: b"ancienne-ligne\n",
        tmp_path / arb.VENUES_RELPATH: b"ancienne-mesure\n",
    }
    for path, contenu in fichiers.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contenu)

    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        arb.tick(tmp_path, now=1000.0)
    assert {path: path.read_bytes() for path in fichiers} == fichiers


def test_scope_authoritaire_interdit_la_dislocation_cross_venue():
    from hl_observer.strategies.active_scope import strategy_can_materialize

    assert strategy_can_materialize("cross_venue_dislocation") is False
