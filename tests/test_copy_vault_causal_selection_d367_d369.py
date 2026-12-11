from __future__ import annotations

from hl_observer.backtesting.copy_vault_causal_selection import cluster_metaorders


def _event(action: str, event_id: str, *, received: int | None = 1_000, **extra) -> dict:
    row = {
        "event_id": event_id,
        "ts_ms": 1_000,
        "direction": 1,
        "coin": "ETH",
        "vault": "0xabc",
        "action": action,
        "dir": "Open Long",
        "taille_usd": 20.0 if action == "ADD" else 100.0,
        "move_frac": 0.0,
        "source": "LIVE_POLL",
        "is_snapshot": False,
    }
    if received is not None:
        row["received_at_ms"] = received
    row.update(extra)
    return row


def test_tied_open_add_without_proven_order_is_one_non_actionable_ambiguous_metaorder() -> None:
    open_event = _event("OPEN", "opaque-z")
    add_event = _event("ADD", "opaque-a")
    for entries in ([open_event, add_event], [add_event, open_event],
                    [_event("OPEN", "changed-id"), add_event]):
        metaorders, audit = cluster_metaorders(entries)
        assert len(metaorders) == 1
        assert metaorders[0]["signal_admission_status"] == "AMBIGUOUS_SAME_TIMESTAMP_ORDER"
        assert metaorders[0]["action"] == "AMBIGUOUS"
        assert metaorders[0]["causal_forward_eligible"] is False
        assert metaorders[0]["leader_notional_usd_at_signal"] is None
        assert audit["ambiguous_same_timestamp_orders"] == 1


def test_verified_source_sequence_resolves_tied_open_and_add_order() -> None:
    open_first = [
        _event("OPEN", "z", source_sequence=1, source_sequence_verified=True),
        _event("ADD", "a", source_sequence=2, source_sequence_verified=True),
    ]
    add_first = [
        _event("ADD", "a", source_sequence=1, source_sequence_verified=True),
        _event("OPEN", "z", source_sequence=2, source_sequence_verified=True),
    ]
    joined, _ = cluster_metaorders(open_first)
    separated, _ = cluster_metaorders(add_first)
    assert len(joined) == 1 and joined[0]["action"] == "OPEN"
    assert len(separated) == 2
    assert all(row["signal_admission_status"] == "ADMISSIBLE" for row in separated)


def test_non_finite_notional_product_or_metaorder_sum_is_never_published() -> None:
    product_overflow, audit = cluster_metaorders([
        _event("OPEN", "product", received=None, taille_usd=None, px=1e200, sz=1e200)
    ])
    assert product_overflow == []
    assert audit["numeric_overflow_rejected"] == 1

    sum_overflow, audit = cluster_metaorders([
        _event("OPEN", "first", received=None, ts_ms=1_000, taille_usd=1e308),
        _event("ADD", "second", received=None, ts_ms=1_001, taille_usd=1e308),
    ])
    assert len(sum_overflow) == 1
    assert sum_overflow[0]["leader_notional_usd"] is None
    assert sum_overflow[0]["numeric_validation_status"] == "NON_FINITE_AGGREGATE"
    assert sum_overflow[0]["causal_forward_eligible"] is False
    assert audit["numeric_overflow_rejected"] == 1


def test_live_ws_cannot_use_legacy_observed_clock_as_receipt_proof() -> None:
    row = _event("OPEN", "live", received=None, source="LIVE_WS", observed_at_ms=1_050)
    row["source_dataset_id"] = "safe-dataset"
    row["source_shard_sha256"] = "a" * 64
    row["source_raw_sha256"] = "b" * 64
    row["source_catalog_sha256"] = "c" * 64
    row["source_quality_status"] = "SAFE"
    row["source_manifest_verified"] = True
    row["source_replay_compatible"] = True
    result, _ = cluster_metaorders([row])
    assert len(result) == 1
    assert result[0]["causal_forward_eligible"] is False
    assert result[0]["observed_at_ms"] is None
    assert result[0]["source_evidence_status"] == "INCOMPLETE"
