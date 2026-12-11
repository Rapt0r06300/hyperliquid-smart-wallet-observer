from __future__ import annotations

import hashlib
import json

import pytest

from tools.portefeuille_paper import PortefeuillePaper


def _closed_winner() -> PortefeuillePaper:
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    assert portfolio.ouvrir("p1", coin="BTC", sens=1, notional=100.0, prix=100.0).get("refus") is None
    assert portfolio.fermer("p1", prix=101.0).get("refus") is None
    return portfolio


def _mark_receipt(coin: str, price: float, exchange_ts_ms: int, received_at_ms: int) -> dict:
    receipt = {
        "schema_version": "alina.paper.mark-receipt.v1",
        "coin": coin,
        "price": price,
        "exchange_ts_ms": exchange_ts_ms,
        "received_at_ms": received_at_ms,
        "source": "deterministic-test-fixture",
        "payload_sha256": hashlib.sha256(f"{coin}:{price}:{exchange_ts_ms}".encode()).hexdigest(),
    }
    encoded = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    receipt["receipt_sha256"] = hashlib.sha256(encoded.encode()).hexdigest()
    return receipt


def test_reconciliation_rejects_cash_drift_after_valid_ledger():
    portfolio = _closed_winner()
    portfolio.cash += 7.0

    report = portfolio.reconcilier()

    assert report["coherent"] is False
    assert report["cash_reconstruit"] == pytest.approx(101.0)
    assert report["ecart_cash"] == pytest.approx(7.0)


def test_reconciliation_rejects_position_quantity_drift():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    portfolio.ouvrir("p1", coin="BTC", sens=1, notional=50.0, prix=100.0)
    portfolio.positions["p1"]["quantity"] += 0.1

    report = portfolio.reconcilier()

    assert report["coherent"] is False
    assert report["positions_reconstruites"]["p1"]["quantity"] == pytest.approx(0.5)


def test_deployed_roi_uses_peak_margin_and_is_undefined_without_deployment():
    idle = PortefeuillePaper(100.0, levier=1.0).reconcilier()
    assert idle["roi_total_pct"] == pytest.approx(0.0)
    assert idle["roi_deploye_pct"] is None
    assert idle["pic_marge_usd"] == pytest.approx(0.0)

    report = _closed_winner().reconcilier()
    assert report["roi_total_pct"] == pytest.approx(1.0)
    assert report["pic_marge_usd"] == pytest.approx(100.0)
    assert report["roi_deploye_pct"] == pytest.approx(1.0)


def test_reconciliation_detects_mutated_cumulative_costs():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    portfolio.ouvrir("p1", coin="BTC", sens=1, notional=50.0, prix=100.0,
                     couts={"fees_bps": 10.0})
    portfolio.frais_cumules += 0.25

    report = portfolio.reconcilier()

    assert report["coherent"] is False
    assert report["frais_reconstruits"] == pytest.approx(0.05)


def test_mark_receipt_is_bound_to_coin_price_and_reconciled_equity():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    portfolio.ouvrir("p1", coin="BTC", sens=1, notional=50.0, prix=100.0, ts_ms=1)
    receipt = _mark_receipt("BTC", 102.0, 2, 3)

    result = portfolio.marquer({"BTC": 102.0}, recus={"BTC": receipt})
    report = portfolio.reconcilier()

    assert result["appliques"] == 1
    assert result["status"] == "RECEIPT_INTEGRITY_ONLY"
    assert report["coherent"] is True
    assert report["equity_reconstruite"] == pytest.approx(101.0)
    assert report["recu_mark_integrite_ok"] is True


def test_mark_without_matching_receipt_does_not_change_equity_or_ledger():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    portfolio.ouvrir("p1", coin="BTC", sens=1, notional=50.0, prix=100.0, ts_ms=1)
    event_count = len(portfolio.ledger)
    receipt = _mark_receipt("BTC", 102.0, 2, 3)
    receipt["price"] = 103.0

    result = portfolio.marquer({"BTC": 102.0}, recus={"BTC": receipt})

    assert result["refus"] == "MARK_RECEIPT_INVALID"
    assert portfolio._marks["BTC"] == pytest.approx(100.0)
    assert len(portfolio.ledger) == event_count


def test_invalid_cost_is_refused_without_mutating_cash_or_ledger():
    portfolio = PortefeuillePaper(100.0, levier=1.0)

    result = portfolio.ouvrir("p1", coin="BTC", sens=1, notional=50.0, prix=100.0,
                               couts={"fees_bps": float("nan")})

    assert result["refus"] == "COUT_INVALIDE"
    assert portfolio.cash == pytest.approx(100.0)
    assert portfolio.ledger == []


def test_mark_older_than_latest_fill_is_refused():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    portfolio.ouvrir("p1", coin="BTC", sens=1, notional=50.0, prix=100.0, ts_ms=5)

    result = portfolio.marquer({"BTC": 99.0}, recus={"BTC": _mark_receipt("BTC", 99.0, 4, 6)})

    assert result["refus"] == "MARK_RECEIPT_STALE"
    assert portfolio._marks["BTC"] == pytest.approx(100.0)


def test_default_diagnostic_portfolio_cannot_open_more_than_cash_at_x1():
    portfolio = PortefeuillePaper(100.0)

    result = portfolio.ouvrir("p1", coin="BTC", sens=1, notional=101.0, prix=100.0)

    assert result["refus"] == "CAPITAL_INSUFFISANT"
    assert portfolio.cash == pytest.approx(100.0)
    assert portfolio.ledger == []
