from __future__ import annotations

import json

import pytest

from tools import forward_portefeuille as FPF
from tools.portefeuille_paper import PortefeuillePaper


def _case():
    candidate = {"trial_id": "candidate", "coin": "BTC", "regime": None,
                 "direction": 1, "horizon_ms": 10}
    episode = {"episode_id": "episode-1", "coin": "BTC", "ts_ms": 10, "price": 100.0}

    def evaluate(ep, *, sens, horizon_ms, notional_usd):
        return {"status": "OK", "promotable": True, "exit_source": "FWD_BOOK",
                "entry_ts": ep["ts_ms"], "exit_ts": ep["ts_ms"] + horizon_ms,
                "entry_px": ep["price"], "exit_px": ep["price"] + 1.0,
                "filled_notional_usd": notional_usd,
                "filled_quantity": notional_usd / ep["price"],
                "quantity_verified": True, "requested_notional_usd": notional_usd,
                "fees_bps": 0.0, "slippage_bps": 0.0, "impact_bps": 0.0,
                "funding_bps": 0.0, "latency_bps": 0.0}

    return candidate, [episode], evaluate


def _run(pf, pending_path, *, now):
    candidate, episodes, evaluate = _case()
    return FPF.simuler([candidate], episodes,
                       filtrer=lambda corpus, coin=None, regime=None: corpus,
                       evaluer=evaluate, notional_par_trade=100.0, levier=1.0,
                       portefeuille=pf, pending_path=pending_path, maintenant_ms=now)


def test_unconfirmed_close_keeps_exit_pending_and_reports_block(tmp_path):
    pending_path = tmp_path / "pending.json"
    pending_path.write_text(json.dumps([{"position_id": "missing", "signal_id": "a" * 64,
                                        "exit_ts": 20, "exit_px": 101.0}]), encoding="utf-8")
    portfolio = PortefeuillePaper(100.0, levier=1.0)

    result = _run(portfolio, pending_path, now=20)

    assert result["n_sorties_non_confirmees"] == 1
    assert result["n_sorties_en_attente"] == 1
    assert json.loads(pending_path.read_text(encoding="utf-8"))[0]["position_id"] == "missing"
    assert result["statut_sorties"] == "BLOCKED_CLOSE_UNCONFIRMED"


def test_pending_store_corruption_is_not_silently_treated_as_empty(tmp_path):
    pending_path = tmp_path / "pending.json"
    pending_path.write_text("{truncated", encoding="utf-8")

    with pytest.raises(RuntimeError, match="PENDING_STORE_UNREADABLE"):
        FPF.SortiesEnAttente(pending_path)


def test_close_persisted_before_pending_removal_is_idempotently_reconciled(tmp_path, monkeypatch):
    pending_path = tmp_path / "pending.json"
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    first = _run(portfolio, pending_path, now=10)
    assert first["n_sorties_en_attente"] == 1

    original_remove = FPF.SortiesEnAttente.retirer

    def interrupt_after_close(store, position_ids):
        raise OSError("simulated interruption after durable CLOSE")

    monkeypatch.setattr(FPF.SortiesEnAttente, "retirer", interrupt_after_close)
    with pytest.raises(OSError, match="after durable CLOSE"):
        _run(portfolio, pending_path, now=20)
    assert any(event.get("type") == "CLOSE" for event in portfolio.ledger)
    assert json.loads(pending_path.read_text(encoding="utf-8"))

    monkeypatch.setattr(FPF.SortiesEnAttente, "retirer", original_remove)
    recovered = _run(portfolio, pending_path, now=20)

    assert recovered["n_sorties_non_confirmees"] == 0
    assert recovered["n_sorties_en_attente"] == 0
    assert json.loads(pending_path.read_text(encoding="utf-8")) == []
    assert recovered["reconciliation"]["coherent"] is True
