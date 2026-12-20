"""Adversarial clock checks for Copy-Vault's observed L2 contract."""

import json

import pytest

from hl_observer.backtesting.copy_vault_book_loader import load_observed_books
from hl_observer.backtesting.copy_vault_carnet_validation import (
    decode_book_json_object,
    future_book_access_receipt,
    validate_complete_causal_l2,
)


@pytest.mark.parametrize("line", [b'{"levels":{"px":1,"px":2}}', b'{"price":Infinity}'])
def test_nested_duplicate_and_nonfinite_json_are_rejected(line):
    with pytest.raises(ValueError):
        decode_book_json_object(line)


@pytest.fixture
def carnet():
    return {
        "ts_ms": 1_000,
        "received_at_ms": 1_100,
        "exchange_ts_ms": 990,
        "causal_observation": True,
        "bid": 99.0,
        "ask": 101.0,
        "bids5": [[99.0, 10.0]],
        "asks5": [[101.0, 10.0]],
    }


def test_received_after_cutoff_is_rejected_even_with_old_exchange_time(carnet):
    receipt = future_book_access_receipt(carnet, as_of_ms=1_050)
    assert receipt["verdict"] == "REJECTED"
    assert receipt["future_snapshot_never_admitted"] is True
    assert validate_complete_causal_l2(carnet, as_of_ms=1_100)["status"] == "PROVEN"


@pytest.mark.parametrize("field", ["received_at_ms", "exchange_ts_ms", "causal_observation"])
def test_missing_observation_evidence_is_not_proven(carnet, field):
    del carnet[field]
    assert future_book_access_receipt(carnet, as_of_ms=1_100)["verdict"] == "UNMEASURABLE"


@pytest.mark.parametrize(
    "change",
    [
        {"exchange_ts_ms": 1_101},
        {"ts_ms": 1_101},
        {"bid": True},
        {"ask": float("nan")},
    ],
)
def test_inconsistent_observation_is_rejected(carnet, change):
    assert future_book_access_receipt({**carnet, **change}, as_of_ms=1_200)["verdict"] == "REJECTED"


def test_false_observation_flag_cannot_prove_a_book(carnet):
    assert validate_complete_causal_l2(
        {**carnet, "causal_observation": False}, as_of_ms=1_100
    )["status"] == "UNMEASURABLE"


@pytest.mark.parametrize("causal", [False, True])
def test_corrupt_utf8_is_not_silently_repaired(tmp_path, causal):
    data = tmp_path / "runtime" / "data"
    data.mkdir(parents=True)
    if causal:
        path = data / "copy_vault_l2_tape.jsonl"
        row = {
            "coin": "BTC", "schema_version": "hypersmart.copy_vault_l2.v1",
            "source": "HYPERLIQUID_L2_WS", "data_origin": "REAL_OBSERVED",
            "causal_observation": True, "received_at_ms": 1_000, "exchange_ts_ms": 999,
            "bid": 99.0, "ask": 101.0, "capacity_usd": 1_000.0,
            "bids5": [[99.0, 10.0]], "asks5": [[101.0, 10.0]],
        }
    else:
        path = data / "carnet_venues.jsonl"
        row = {"coin": "BTC", "collecte_ts": 1.0, "hl_bid": 99.0,
               "hl_ask": 101.0, "taille_min_usd": 1_000.0}
    encoded = json.dumps(row).encode("utf-8")
    invalid = [
        encoded.replace(b"BTC", b"B\xffTC"), b"[]", b"null",
        encoded.replace(b'"coin": "BTC"', b'"coin": "ETH", "coin": "BTC"'),
        encoded.replace(b'"coin": "BTC"', b'"coin": NaN'),
    ]
    path.write_bytes(b"\n".join([*invalid, encoded]) + b"\n")
    books, audit = load_observed_books(tmp_path)
    assert len(books["BTC"]) == 1
    assert audit["invalid_rows"] >= len(invalid)
    assert audit["replay_grade_ready"] is False
