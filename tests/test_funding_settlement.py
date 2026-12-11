"""Funding certification tests: actual settlement evidence beats accrual inference."""
from __future__ import annotations

from decimal import Decimal

import pytest

from hl_observer.paper_trading.funding_settlement import (
    PERIODE_REGLEMENT_MS,
    agreger,
    decouper,
    pnl_stable,
    reglements_franchis,
    sha256_canonique,
    sha256_recu_financement,
)

H = PERIODE_REGLEMENT_MS
T_PILE = (1_760_000_000_000 // H) * H


SOURCE = "HYPERLIQUID_USER_FUNDING"


def _pos(accru=1.0, entree=T_PILE, **kw):
    p = {
        "coin": "BTC",
        "venue": "HYPERLIQUID",
        "account_id": "paper-account-1",
        "paper_position_instance_id": "position-btc-1",
        "funding_accrued_usdt": accru,
        "entry_ts_ms": entree,
        "notional_usdt": 500.0,
    }
    p.update(kw)
    return p


def _make_receipt(position, now_ms, events, by_boundary, *, entry_order="OPEN_AFTER_SETTLEMENT", end_order=None):
    source_proof = {
        "source": SOURCE,
        "query_start_ts_ms": position["entry_ts_ms"],
        "query_end_ts_ms": now_ms,
        "received_at_ms": now_ms,
        "page_count": 1,
        "pagination_complete": True,
        "complete": True,
        "events_sha256": sha256_canonique(events),
    }
    receipt = {
        "schema_version": 1,
        "source": SOURCE,
        "source_receipt": source_proof,
        "source_receipt_sha256": sha256_canonique(source_proof),
        "venue": position["venue"],
        "account_id": position["account_id"],
        "position_id": position["paper_position_instance_id"],
        "coin": position["coin"],
        "start_ts_ms": position["entry_ts_ms"],
        "end_ts_ms": now_ms,
        "period_ms": H,
        "entry_boundary_order": entry_order,
        "end_boundary_order": end_order,
        "events": events,
        "coverage": [
            {
                "settlement_ts_ms": ts,
                "status": "COMPLETE",
                "amount_usdt": str(amount),
                "event_ids": sorted(
                    {event["event_id"] for event in events
                    if event.get("settlement_ts_ms", event.get("timestamp_ms")) == ts
                    and not any(row.get("supersedes_event_id") == event["event_id"] for row in events)}
                ),
            }
            for ts, amount in sorted(by_boundary.items())
        ],
        "net_funding_settled_usdt": str(sum((Decimal(str(amount)) for amount in by_boundary.values()), Decimal(0))),
    }
    receipt["receipt_sha256"] = sha256_recu_financement(receipt)
    return receipt


def _event(event_id, ts, amount, *, venue="HYPERLIQUID", account_id="paper-account-1", position_id="position-btc-1", coin="BTC", supersedes=None):
    event = {
        "event_id": event_id,
        "settlement_ts_ms": ts,
        "amount_usdt": str(amount),
        "venue": venue,
        "account_id": account_id,
        "position_id": position_id,
        "coin": coin,
    }
    if supersedes is not None:
        event["supersedes_event_id"] = supersedes
    return event


def _seal(position, now_ms, events, by_boundary, **orders):
    position["funding_settlements"] = _make_receipt(
        position, now_ms, events, by_boundary, **orders
    )
    position["funding_settlement_source"] = SOURCE
    effective_ids = {
        event.get("event_id") for event in events
        if not any(row.get("supersedes_event_id") == event.get("event_id") for row in events)
    }
    position["funding_settlement_evidence_count"] = len(effective_ids)
    return position


def test_aucun_sommet_franchi_meme_apres_59_minutes():
    assert reglements_franchis(T_PILE + 30_000, T_PILE + H - 1_000) == 0
    assert reglements_franchis(T_PILE + 30_000, T_PILE + H + 1) == 1


def test_boundary_count_never_creates_settled_cash():
    d = decouper(_pos(accru=1.0), now_ms=int(T_PILE + 10.5 * H))
    assert d["heures_reglees"] is None
    assert d["heures_attendues"] == 10.0
    assert d["net_funding_settled"] is None
    assert d["funding_accrual_estimate"] == pytest.approx(1.0)
    assert d["funding_certified"] is False


def test_entry_tied_to_settlement_without_order_is_not_assumed_zero():
    d = decouper(_pos(accru=0.05), now_ms=T_PILE + 20 * 60_000)
    assert d["net_funding_settled"] is None
    assert d["funding_certified"] is False
    assert d["funding_certification_reason"] == "VERSIONED_SETTLEMENT_RECEIPT_REQUIRED"


def test_before_first_boundary_zero_is_certified_when_entry_is_unambiguous():
    entry = T_PILE + 1
    d = decouper(_pos(accru=0.05, entree=entry), now_ms=entry + 20 * 60_000)
    assert d["net_funding_settled"] == 0.0
    assert d["funding_accrual_estimate"] == pytest.approx(0.05)
    assert d["funding_certified"] is True
    assert d["funding_certification_reason"] == "NO_SETTLEMENT_BOUNDARY_CROSSED"


def test_versioned_complete_receipt_is_certified_and_exact_duplicate_is_deduped():
    events = [
        _event("a", T_PILE + H, "0.12"),
        _event("a", T_PILE + H, "0.12"),
        _event("b", T_PILE + 2 * H, "-0.02"),
    ]
    position = _pos(accru=0.15)
    _seal(position, T_PILE + 2 * H + 1, events, {T_PILE + H: "0.12", T_PILE + 2 * H: "-0.02"})
    d = decouper(
        position,
        now_ms=T_PILE + 2 * H + 1,
    )
    assert d["net_funding_settled"] == pytest.approx(0.10)
    assert d["funding_accrual_estimate"] == pytest.approx(0.05)
    assert d["settlement_evidence_count"] == 2
    assert d["funding_certified"] is True


def test_incomplete_event_list_is_diagnostic_only():
    d = decouper(
        _pos(accru=0.4, user_funding_events=[
            {"time": T_PILE + H, "hash": "a", "delta": {"type": "funding", "usdc": "0.2"}}
        ]),
        now_ms=T_PILE + 2 * H,
    )
    assert d["settlement_evidence_count"] == 1
    assert d["net_funding_settled"] is None
    assert d["funding_accrual_estimate"] == pytest.approx(0.4)
    assert d["funding_certified"] is False


def test_scalar_source_label_does_not_replace_a_receipt():
    d = decouper(
        _pos(accru=0.6, net_funding_settled=0.45,
             funding_settlement_source="EXACT_SETTLEMENT_RECONSTRUCTION",
             funding_settlement_evidence_count=3),
        now_ms=T_PILE + 3 * H,
    )
    assert d["net_funding_settled"] is None
    assert d["funding_certified"] is False


def test_untrusted_scalar_cannot_certify_funding():
    d = decouper(_pos(accru=0.6, net_funding_settled=0.45), now_ms=T_PILE + 3 * H)
    assert d["net_funding_settled"] is None
    assert d["funding_certified"] is False


def test_missing_entry_timestamp_is_unmeasurable_not_invented():
    d = decouper({"funding_accrued_usdt": 1.0}, now_ms=T_PILE + H)
    assert d["net_funding_settled"] is None
    assert d["funding_accrual_estimate"] == 1.0
    assert d["funding_certified"] is False


def test_agreger_propagates_unmeasurable_funding():
    a = agreger({"BTC": _pos(accru=0.1), "ETH": _pos(accru=0.2, entree=T_PILE - 3 * H)},
                now_ms=T_PILE + 2 * H)
    assert a["funding_certification_status"] == "UNMEASURABLE"
    assert a["funding_certified"] is False
    assert a["net_funding_settled"] is None
    assert a["funding_total_couru"] is None


def test_empty_portfolio_is_certified_zero():
    a = agreger({}, now_ms=T_PILE)
    assert a["funding_total_couru"] == 0.0
    assert a["positions"] == 0
    assert a["funding_certified"] is True


def test_pnl_stable_only_accepts_already_certified_amount():
    assert pnl_stable(-6.05, 0.20) == pytest.approx(-5.85)
    assert pnl_stable(-6.05, None) is None


def test_every_expected_boundary_requires_coverage_and_explicit_zero_is_valid():
    position = _pos()
    now = T_PILE + 2 * H + 1
    _seal(position, now, [], {T_PILE + H: "0", T_PILE + 2 * H: "0"})
    assert decouper(position, now_ms=now)["funding_certified"] is True
    assert decouper(position, now_ms=now)["net_funding_settled"] == 0.0

    position["funding_settlements"]["coverage"].pop()
    position["funding_settlements"]["receipt_sha256"] = sha256_recu_financement(position["funding_settlements"])
    d = decouper(position, now_ms=now)
    assert d["funding_certified"] is False
    assert d["net_funding_settled"] is None
    assert d["funding_certification_reason"] == "SETTLEMENT_BOUNDARY_COVERAGE_GAP"


def test_event_must_match_expected_hour_boundary_exactly():
    position = _pos()
    now = T_PILE + H + 60_000
    event = _event("off-hour", T_PILE + H + 23_000, "0.2")
    _seal(position, now, [event], {T_PILE + H: "0.2"})
    result = decouper(position, now_ms=now)
    assert result["funding_certified"] is False
    assert result["funding_certification_reason"] == "EVENT_TIMESTAMP_NOT_EXPECTED_BOUNDARY"


@pytest.mark.parametrize("field,value", [
    ("coin", "ETH"), ("venue", "BINANCE"), ("account_id", "other-account"),
    ("position_id", "reopened-position"),
])
def test_event_identity_must_match_the_position(field, value):
    position = _pos()
    event = _event("identity", T_PILE + H, "0.2", **{field: value})
    _seal(position, T_PILE + H + 1, [event], {T_PILE + H: "0.2"})
    result = decouper(position, now_ms=T_PILE + H + 1)
    assert result["funding_certified"] is False
    assert result["funding_certification_reason"] == "EVENT_POSITION_IDENTITY_MISMATCH"


def test_event_id_conflict_is_rejected_but_linked_correction_is_counted_once():
    position = _pos()
    now = T_PILE + H + 1
    conflicting = [
        _event("same", T_PILE + H, "-0.4"),
        _event("same", T_PILE + H, "0.25"),
    ]
    _seal(position, now, conflicting, {T_PILE + H: "0.25"})
    assert decouper(position, now_ms=now)["funding_certification_reason"] == "EVENT_ID_CONFLICT"

    corrected = [
        _event("old", T_PILE + H, "-0.4"),
        _event("replacement", T_PILE + H, "0.25", supersedes="old"),
    ]
    _seal(position, now, corrected, {T_PILE + H: "0.25"})
    result = decouper(position, now_ms=now)
    assert result["funding_certified"] is True
    assert result["net_funding_settled"] == pytest.approx(0.25)
    assert result["settlement_evidence_count"] == 1


def test_scalar_and_receipt_total_must_reconcile_within_eight_decimal_places():
    position = _pos(net_funding_settled=0.25)
    now = T_PILE + H + 1
    _seal(position, now, [_event("e", T_PILE + H, "0.25")], {T_PILE + H: "0.25"})
    assert decouper(position, now_ms=now)["funding_certified"] is True
    position["net_funding_settled"] = 0.25000001
    assert decouper(position, now_ms=now)["funding_certified"] is True
    position["net_funding_settled"] = -0.25
    assert decouper(position, now_ms=now)["funding_certification_reason"] == "POSITION_TOTAL_MISMATCH"


@pytest.mark.parametrize("amount", [True, False, "NaN", "Infinity", None])
def test_invalid_event_amounts_never_become_cash(amount):
    position = _pos()
    now = T_PILE + H + 1
    event = _event("bad", T_PILE + H, "0")
    event["amount_usdt"] = amount
    _seal(position, now, [event], {T_PILE + H: "0"})
    result = decouper(position, now_ms=now)
    assert result["funding_certified"] is False
    assert result["net_funding_settled"] is None


def test_entry_and_close_boundary_order_are_required_and_consistent():
    entry, end = T_PILE, T_PILE + H
    position = _pos(entree=entry)
    event_at_entry = _event("at-entry", entry, "-0.4")
    _seal(position, end + 1, [event_at_entry], {end: "0"})
    result = decouper(position, now_ms=end + 1)
    assert result["funding_certified"] is False
    assert result["funding_certification_reason"] == "EVENT_TIMESTAMP_NOT_EXPECTED_BOUNDARY"

    position = _pos(entree=entry)
    _seal(position, end, [], {end: "0"}, end_order="FUNDING_BEFORE_CLOSE")
    result = decouper(position, now_ms=end)
    assert result["funding_certified"] is True
    assert result["heures_reglees"] == 1.0

    position = _pos(entree=entry)
    _seal(position, end, [], {}, end_order="FUNDING_AFTER_CLOSE")
    result = decouper(position, now_ms=end)
    assert result["funding_certified"] is True
    assert result["net_funding_settled"] == 0.0


def test_open_before_entry_boundary_includes_that_settlement_only_with_explicit_order():
    entry = T_PILE
    now = T_PILE + 10_000
    position = _pos(entree=entry)
    _seal(
        position,
        now,
        [_event("entry-boundary", entry, "-0.1")],
        {entry: "-0.1"},
        entry_order="OPEN_BEFORE_SETTLEMENT",
    )
    result = decouper(position, now_ms=now)
    assert result["funding_certified"] is True
    assert result["net_funding_settled"] == pytest.approx(-0.1)


def test_legacy_scalar_and_boolean_complete_flag_never_certify_pnl():
    position = _pos(
        net_funding_settled=0.25,
        funding_settlement_source="USERFUNDING",
        funding_settlement_evidence_complete=True,
        funding_settlement_evidence_count=1,
    )
    result = decouper(position, now_ms=T_PILE + H + 1)
    assert result["funding_certified"] is False
    assert result["net_funding_settled"] is None


def test_receipt_and_source_hashes_are_verified():
    position = _pos()
    now = T_PILE + H + 1
    _seal(position, now, [_event("e", T_PILE + H, "0.1")], {T_PILE + H: "0.1"})
    receipt = position["funding_settlements"]
    receipt["net_funding_settled_usdt"] = "0.2"
    result = decouper(position, now_ms=now)
    assert result["funding_certified"] is False
    assert result["funding_certification_reason"] == "RECEIPT_HASH_MISMATCH"


@pytest.mark.parametrize("now,entry,period", [(T_PILE - 1, T_PILE + 1, H), (T_PILE + 1, T_PILE + 1, 0), (T_PILE + 1, T_PILE + 1, -H)])
def test_invalid_chronology_or_period_never_certifies_zero(now, entry, period):
    result = decouper(_pos(entree=entry), now_ms=now, periode_ms=period)
    assert result["funding_certified"] is False
    assert result["net_funding_settled"] is None


@pytest.mark.parametrize("value", [True, 1.5, "1.5"])
def test_settlement_boundary_api_rejects_non_integer_timestamps(value):
    with pytest.raises(ValueError):
        reglements_franchis(value, T_PILE + H)


def test_decoupage_est_branche_dans_etat_carry():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src" / "hl_observer" / "funding"
           / "carry_positions_store.py").read_text(encoding="utf-8")
    assert "funding_certification_status" in src
    assert 'stable_net_pnl"] = None' in src
