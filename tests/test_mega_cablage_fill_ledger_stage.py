"""[CABLAGE étage F] fill_ledger_stage : fill contre carnet → PaperLedger → PnL réconcilié."""

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.contrat_paper import PAPER_EQUITY_USD  # noqa: E402
from hl_observer.mega_cablage.fill_ledger_stage import ExecuteurPaper  # noqa: E402

BOOK = {"asks": [(60010.0, 1.0), (60020.0, 1.0)], "bids": [(59990.0, 1.0), (59980.0, 1.0)]}


def _mark_evidence(ts_ms):
    return {
        "exchange_ts_ms": ts_ms,
        "received_ts_ms": ts_ms,
        "source": "test_recorded_l2",
        "data_origin": "RECORDED_REAL",
    }


def test_open_long_puis_mark_positif_reconcilie():
    ex = ExecuteurPaper(starting_balance_usdc=PAPER_EQUITY_USD, fee_bps=4.5)
    cand = {"coin": "BTC", "cote": "BUY", "quantite": 0.001, "prix": 60000.0, "notional": 60.0, "valide": True}
    r = ex.executer(cand, book=BOOK, mid=60000.0, ts_ms=1,
                    current_marks={"BTC": 60000.0}, current_marked_coins={"BTC"},
                    current_mark_observations={"BTC": _mark_evidence(1)})
    assert r["execute"] is True and r["action"] == "OPEN"
    ex.marquer({"BTC": 61000.0}, ts_ms=2, observations={"BTC": _mark_evidence(2)})
    p = ex.pnl()
    assert p["unrealized"] > 0 and p["reconcilie"] is True


def test_missed_fill_carnet_mince_no_trade():
    ex = ExecuteurPaper(min_fill_ratio=0.9)
    cand = {"coin": "BTC", "cote": "BUY", "quantite": 0.00165, "prix": 60000.0, "notional": 99.0, "valide": True}
    thin = {"asks": [(60010.0, 0.001)], "bids": [(59990.0, 0.001)]}
    r = ex.executer(cand, book=thin, mid=60000.0, ts_ms=1)
    assert r["execute"] is False and r["raison"] == "MISSED_FILL"


def test_open_puis_reduce_realise_reconcilie():
    ex = ExecuteurPaper()
    buy = {"coin": "BTC", "cote": "BUY", "quantite": 0.001, "prix": 60000.0, "notional": 60.0, "valide": True}
    marks = {"BTC": 60000.0}
    ex.executer(buy, book=BOOK, mid=60000.0, ts_ms=1,
                current_marks=marks, current_marked_coins={"BTC"},
                current_mark_observations={"BTC": _mark_evidence(1)})
    sell = {"coin": "BTC", "cote": "SELL", "quantite": 0.001, "prix": 60000.0, "notional": 60.0, "valide": True}
    r = ex.executer(sell, book=BOOK, mid=60000.0, ts_ms=2,
                    current_marks=marks, current_marked_coins={"BTC"},
                    current_mark_observations={"BTC": _mark_evidence(2)})
    assert r["action"] == "REDUCE_OR_CLOSE" and ex.pnl()["reconcilie"] is True


def test_stale_book_est_refuse_et_couts_mesures_affectent_le_fill():
    ex = ExecuteurPaper(fee_bps=5.0)
    cand = {
        "coin": "BTC",
        "cote": "BUY",
        "notional": 99.0,
        "max_book_age_ms": 100,
        "latency_cost_bps": 1.0,
        "adverse_selection_bps": 2.0,
        "residual_impact_bps": 3.0,
    }
    stale = ex.executer(cand, book={**BOOK, "received_ts_ms": 1}, mid=60000.0, ts_ms=200)
    assert stale["execute"] is False
    assert stale["raison"] == "STALE_BOOK"

    fresh = ex.executer(cand, book={**BOOK, "received_ts_ms": 150}, mid=60000.0, ts_ms=200)
    assert fresh["execute"] is True
    assert fresh["fill"].replay_safe is True
    assert fresh["fill_price"] > fresh["fill"].average_fill_price


def test_executeur_applique_le_plafond_de_capital_apres_une_perte():
    ex = ExecuteurPaper()
    btc = {"coin": "BTC", "cote": "BUY", "notional": 60.0, "valide": True}
    opened = ex.executer(btc, book=BOOK, mid=60000.0, ts_ms=1,
                         current_marks={"BTC": 60000.0}, current_marked_coins={"BTC"},
                         current_mark_observations={"BTC": _mark_evidence(1)})
    assert opened["execute"] is True
    ex.marquer({"BTC": 50000.0}, ts_ms=2, observations={"BTC": _mark_evidence(2)})
    eth = {"coin": "ETH", "cote": "BUY", "notional": 50.0, "valide": True}
    refused = ex.executer(eth, book=BOOK, mid=10000.0, ts_ms=3,
                          current_marks={"BTC": 50000.0, "ETH": 10000.0},
                          current_marked_coins={"BTC", "ETH"},
                          current_mark_observations={"BTC": _mark_evidence(3),
                                                     "ETH": _mark_evidence(3)})
    assert refused["execute"] is False
    assert refused["raison"] == "CAPITAL_PAPER_INSUFFISANT"


def test_executeur_refuse_capital_initial_non_contractuel_et_frais_invalides():
    import pytest

    with pytest.raises(ValueError, match="capital PAPER contractuel"):
        ExecuteurPaper(starting_balance_usdc=1000.0)
    with pytest.raises(ValueError, match="fee_bps"):
        ExecuteurPaper(fee_bps=float("nan"))


def test_carnet_horodate_dans_le_futur_est_refuse():
    ex = ExecuteurPaper()
    candidate = {"coin": "BTC", "cote": "BUY", "notional": 20.0, "valide": True}
    result = ex.executer(candidate, book={**BOOK, "received_ts_ms": 2},
                         mid=60000.0, ts_ms=1)
    assert result["execute"] is False
    assert result["raison"] == "BOOK_TIMESTAMP_FUTURE"


def test_fill_mesure_sans_couverture_funding_ne_certifie_pas_le_pnl():
    ex = ExecuteurPaper(fee_bps=4.5)
    candidate = {
        "coin": "BTC", "cote": "BUY", "notional": 20.0,
        "max_book_age_ms": 10, "latency_cost_bps": 0.0,
        "adverse_selection_bps": 0.0, "residual_impact_bps": 0.0,
    }
    result = ex.executer(
        candidate, book={**BOOK, "received_ts_ms": 100}, mid=60000.0, ts_ms=100,
        current_marks={"BTC": 60000.0}, current_marked_coins={"BTC"},
        current_mark_observations={"BTC": _mark_evidence(100)},
    )
    assert result["execute"] is True
    assert result["fill"].replay_safe is True
    pnl = ex.pnl()
    assert pnl["reconcilie"] is True
    assert pnl["economic_pnl_eligible"] is False
    assert pnl["economic_status"] == "UNMEASURABLE"
    assert "FUNDING_COVERAGE_UNVERIFIED" in pnl["economic_blockers"]
