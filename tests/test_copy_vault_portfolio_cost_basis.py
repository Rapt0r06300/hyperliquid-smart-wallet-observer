from __future__ import annotations

import json

import pytest

from tools.portefeuille_global import PortefeuilleGlobal
from tools.portefeuille_paper import PortefeuillePaper


@pytest.mark.parametrize(("sens", "expected_pnl"), [(1, 12.5), (-1, -12.5)])
def test_paper_portfolio_tracks_units_and_realizes_partial_closes(sens, expected_pnl):
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    portfolio.ouvrir("position", coin="HYPE", sens=sens, notional=50.0, prix=100.0)
    portfolio.ajouter("position", notional=50.0, prix=200.0)

    position = portfolio.positions["position"]
    assert position["quantity"] == pytest.approx(0.75)
    assert position["entry_px"] == pytest.approx(100.0 / 0.75)

    partial = portfolio.reduire("position", fraction=0.5, prix=150.0)
    final = portfolio.fermer("position", prix=150.0)

    assert partial["pnl_usd"] == pytest.approx(expected_pnl / 2.0)
    assert final["pnl_usd"] == pytest.approx(expected_pnl / 2.0)
    assert portfolio.realized == pytest.approx(expected_pnl)
    assert portfolio.reconcilier()["coherent"] is True


@pytest.mark.parametrize(("sens", "expected_pnl"), [(1, 12.5), (-1, -12.5)])
def test_global_portfolio_uses_quantity_weighted_basis(sens, expected_pnl, tmp_path):
    portfolio = PortefeuilleGlobal(
        tmp_path / "portfolio",
        capital_initial=100.0,
        levier=1.0,
        max_expo_coin_frac=1.0,
    )
    portfolio.ouvrir("position", coin="HYPE", sens=sens, notional=50.0, prix=100.0)
    portfolio.ajouter("position", notional=50.0, prix=200.0)

    position = portfolio.positions["position"]
    assert position["quantity"] == pytest.approx(0.75)
    assert position["entry_px"] == pytest.approx(100.0 / 0.75)

    partial = portfolio.reduire("position", fraction=0.5, prix=150.0)
    final = portfolio.fermer("position", prix=150.0)

    assert partial["pnl_usd"] == pytest.approx(expected_pnl / 2.0)
    assert final["pnl_usd"] == pytest.approx(expected_pnl / 2.0)
    assert portfolio.realized == pytest.approx(expected_pnl)
    assert portfolio.reconcilier()["coherent"] is True
    resumed = PortefeuilleGlobal(
        tmp_path / "portfolio",
        capital_initial=100.0,
        levier=1.0,
        max_expo_coin_frac=1.0,
    )
    assert resumed.positions == {}
    assert resumed.reconcilier()["coherent"] is True


def test_global_portfolio_add_respects_coin_concentration_cap(tmp_path):
    portfolio = PortefeuilleGlobal(
        tmp_path / "concentration-cap",
        capital_initial=100.0,
        levier=3.0,
        max_expo_coin_frac=0.5,
    )
    opened = portfolio.ouvrir("btc", coin="BTC", sens=1, notional=50.0, prix=100.0)
    assert opened.get("refus") is None
    cash_before_add = portfolio.cash
    quantity_before_add = portfolio.positions["btc"]["quantity"]

    added = portfolio.ajouter("btc", notional=50.0, prix=100.0)

    assert added["refus"] == "LIMITE_CONCENTRATION_COIN"
    assert portfolio.exposition_coin("BTC") == pytest.approx(50.0)
    assert portfolio.cash == pytest.approx(cash_before_add)
    assert portfolio.positions["btc"]["quantity"] == pytest.approx(quantity_before_add)
    events = [json.loads(line) for line in portfolio.ledger_path.read_text(encoding="utf-8").splitlines()]
    assert [event["type"] for event in events] == ["OPEN"]
    assert portfolio.reconcilier()["coherent"] is True


def test_global_portfolio_migrates_legacy_weighted_entry_from_ledger(tmp_path):
    directory = tmp_path / "legacy"
    directory.mkdir()
    (directory / "state.json").write_text(
        json.dumps(
            {
                "capital_initial": 100.0,
                "levier": 1.0,
                "cash": 0.0,
                "realized": 0.0,
                "frais_cumules": 0.0,
                "pic_equity": 100.0,
                "max_drawdown": 0.0,
                "turnover": 100.0,
                "marks": {"HYPE": 200.0},
                "positions": {
                    "position": {
                        "position_id": "position",
                        "coin": "HYPE",
                        "sens": 1,
                        "notional": 100.0,
                        "entry_px": 150.0,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    events = (
        {"type": "OPEN", "position_id": "position", "coin": "HYPE", "sens": 1, "notional": 50.0, "prix": 100.0},
        {"type": "ADD", "position_id": "position", "coin": "HYPE", "sens": 1, "notional": 50.0, "prix": 200.0},
    )
    (directory / "ledger.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events),
        encoding="utf-8",
    )

    portfolio = PortefeuilleGlobal(directory, capital_initial=100.0, levier=1.0)

    assert portfolio.positions["position"]["quantity"] == pytest.approx(0.75)
    assert portfolio.positions["position"]["entry_px"] == pytest.approx(100.0 / 0.75)
    close = portfolio.fermer("position", prix=150.0)
    assert close["pnl_usd"] == pytest.approx(12.5)


def test_global_portfolio_fails_closed_when_legacy_basis_cannot_be_rebuilt(tmp_path):
    directory = tmp_path / "unverifiable-legacy"
    directory.mkdir()
    (directory / "state.json").write_text(
        json.dumps(
            {
                "capital_initial": 100.0,
                "levier": 1.0,
                "cash": 50.0,
                "positions": {
                    "position": {
                        "position_id": "position",
                        "coin": "HYPE",
                        "sens": 1,
                        "notional": 50.0,
                        "entry_px": 100.0,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    portfolio = PortefeuilleGlobal(directory, capital_initial=100.0, levier=1.0)

    report = portfolio.reconcilier()
    assert report["cost_basis_verified"] is False
    assert report["equity"] is None
    assert report["coherent"] is False
    assert portfolio.fermer("position", prix=101.0)["refus"] == "COUT_REVENU_INVERIFIABLE"
    assert portfolio.ouvrir(
        "new-position", coin="ETH", sens=1, notional=10.0, prix=10.0
    )["refus"] == "COUT_REVENU_INVERIFIABLE"


def test_global_portfolio_repairs_legacy_zero_position_after_close(tmp_path):
    directory = tmp_path / "legacy-closed"
    directory.mkdir()
    (directory / "state.json").write_text(
        json.dumps(
            {
                "capital_initial": 100.0,
                "levier": 3.0,
                "cash": 100.3,
                "realized": 0.3,
                "frais_cumules": 0.0,
                "pic_equity": 100.3,
                "max_drawdown": 0.0,
                "turnover": 60.0,
                "marks": {"BTC": 101.0},
                "positions": {
                    "p1": {
                        "position_id": "p1",
                        "coin": "BTC",
                        "sens": 1,
                        "notional": 0.0,
                        "entry_px": 100.0,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    events = (
        {"type": "OPEN", "position_id": "p1", "coin": "BTC", "sens": 1, "notional": 30.0, "prix": 100.0},
        {"type": "CLOSE", "position_id": "p1", "coin": "BTC", "sens": 1, "notional": 30.0, "prix": 101.0, "pnl_usd": 0.3},
    )
    (directory / "ledger.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events),
        encoding="utf-8",
    )

    portfolio = PortefeuilleGlobal(directory, capital_initial=100.0, levier=3.0)
    report = portfolio.reconcilier()

    assert portfolio.positions == {}
    assert report["cost_basis_verified"] is True
    assert report["positions_ouvertes"] == 0
    assert report["coherent"] is True
