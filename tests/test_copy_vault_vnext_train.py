from __future__ import annotations

from hl_observer.backtesting.copy_vault_vnext_train import (
    _execution_evidence_complete,
    _identity_vote,
    _reconciled,
    _train_rows,
    admit_consensus_train_rows,
    explore_copy_vault_vnext_train,
)


def _row(
    *, ts: int, vault: str, coin: str = "ETH", segment: str = "train", net: float = 1.0
) -> dict:
    entry_ts, exit_ts = ts + 1, ts + 2
    refs = [
        {
            "role": role,
            "dataset_id": f"safe-{role.lower()}",
            "shard_sha256": "a" * 64,
            "raw_frame_sha256": "b" * 64,
            "source_catalog_sha256": "c" * 64,
            "quality": "SAFE",
            "manifest_verified": True,
            "replay_compatible": True,
            "exchange_ts_ms": receive_ts - 1,
            "received_at_ms": receive_ts,
        }
        for role, receive_ts in (
            ("REFERENCE", ts),
            ("ENTRY", entry_ts),
            ("EXIT", exit_ts),
        )
    ]
    return {
        "trade_id": f"{segment}-{vault}-{coin}-{ts}",
        "vault": vault,
        "coin": coin,
        "direction": 1,
        "signal_ts_ms": ts,
        "walk_forward_segment": segment,
        "regime_id": "trend" if (ts // 86_400_000) % 2 == 0 else "range",
        "liquidatable_net": True,
        "public_entity_id": f"entity-{vault.lower()}",
        "entry_ts_ms": entry_ts,
        "exit_ts_ms": exit_ts,
        "entry_price": 100.0,
        "exit_price": 100.0 + net,
        "quantity": 1.0,
        "notional_usd": 100.0,
        "entry_capacity_usd": 1_000.0,
        "exit_capacity_usd": 1_000.0,
        "reference_lag_ms": 0,
        "entry_target_lag_ms": 0,
        "exit_target_lag_ms": 0,
        "observed_latency_ms": 0,
        "gross_pnl_usd": net,
        "fees_usd": 0.0,
        "spread_cost_usd": 0.0,
        "slippage_cost_usd": 0.0,
        "latency_cost_usd": 0.0,
        "net_pnl_usd": net,
        "execution_book_safe_evidence_status": "SAFE_CAUSAL_COMPLETE",
        "execution_book_evidence_refs": refs,
    }


def test_vnext_reconciliation_uses_absolute_only_error_bound() -> None:
    row = _row(ts=1_000, vault="0xa", net=4.99999995)
    row["gross_pnl_usd"] = 5.0
    row["fees_usd"] = 0.00000001

    assert _reconciled(row) is False


def test_vnext_train_rows_never_credit_tolerated_overstatement() -> None:
    row = _row(ts=1_000, vault="0xa", net=5.000000005)
    row["gross_pnl_usd"] = 5.0
    accepted = _train_rows({"trades": [row]})

    assert len(accepted) == 1
    assert accepted[0]["net_pnl_usd_exact_decimal"] == "5.0"
    assert accepted[0]["net_pnl_usd"] <= 5.0


def test_vnext_train_rows_refuse_timestamp_direction_and_numeric_bool_coercion() -> None:
    base = _row(ts=1_000, vault="0xa")
    for field, value in (
        ("signal_ts_ms", 1_000.5),
        ("signal_ts_ms", "1000"),
        ("signal_ts_ms", True),
        ("direction", True),
        ("entry_price", True),
    ):
        row = dict(base)
        row[field] = value
        assert _train_rows({"trades": [row]}) == []


def test_vnext_train_requires_causal_entry_exit_times_and_book_receipts() -> None:
    valid = _row(ts=1_000, vault="0xa")
    assert len(_train_rows({"trades": [valid]})) == 1

    missing_entry = dict(valid)
    missing_entry.pop("entry_ts_ms")
    reversed_legs = {**valid, "entry_ts_ms": 1_100, "exit_ts_ms": 1_050}
    missing_exit_book = {
        **valid,
        "execution_book_evidence_refs": [
            row for row in valid["execution_book_evidence_refs"] if row["role"] != "EXIT"
        ],
    }
    assert _train_rows({"trades": [missing_entry]}) == []
    assert _train_rows({"trades": [reversed_legs]}) == []
    assert _train_rows({"trades": [missing_exit_book]}) == []


def test_vnext_reconstructs_gross_pnl_from_both_prices_quantity_and_direction() -> None:
    row = _row(ts=1_000, vault="0xa", net=-10.0)
    assert len(_train_rows({"trades": [row]})) == 1
    forged = {**row, "gross_pnl_usd": 5.0, "net_pnl_usd": 5.0}
    assert _train_rows({"trades": [forged]}) == []

    short = {
        **_row(ts=2_000, vault="0xb", net=10.0),
        "direction": -1,
        "exit_price": 90.0,
    }
    assert len(_train_rows({"trades": [short]})) == 1


def test_vnext_conflicting_metaorder_results_are_excluded_independent_of_row_order() -> None:
    positive = {**_row(ts=1_000, vault="0xa", net=5.0), "trade_id": "a", "metaorder_id": "same"}
    negative = {**_row(ts=1_000, vault="0xa", net=-10.0), "trade_id": "b", "metaorder_id": "same"}
    assert _train_rows({"trades": [positive, negative]}) == []
    assert _train_rows({"trades": [negative, positive]}) == []
    assert len(_train_rows({"trades": [positive, dict(positive)]})) == 1


def test_vnext_consensus_rejette_parametres_et_lignes_ambigus() -> None:
    base = _row(ts=1_000, vault="0xa")
    admitted, audit = admit_consensus_train_rows(
        [dict(base, signal_ts_ms=True)],
        window_ms=30_000,
        minimum_distinct_wallets=2,
    )
    assert admitted == []
    assert audit["INVALID_SIGNAL_TIMESTAMP_OR_DIRECTION"] == 1

    admitted, audit = admit_consensus_train_rows(
        [base],
        window_ms=30_000.0,
        minimum_distinct_wallets=2,
    )
    assert admitted == []
    assert audit["INVALID_CONSENSUS_PARAMETERS"] == 1


def test_vnext_candidate_rank_uses_exact_net_when_lcb_and_float_tie(monkeypatch) -> None:
    import hl_observer.backtesting.copy_vault_vnext_train as module

    rows = [
        {
            "coin": "ETH" if index % 2 == 0 else "SOL",
            "regime_id": "trend" if index < 4 else "range",
            "entity_concentration_key_at_signal": f"entity-{index % 2}",
        }
        for index in range(8)
    ]
    monkeypatch.setattr(module, "_train_rows", lambda _report: rows)

    def admit(_rows, *, window_ms, minimum_distinct_wallets):
        key = f"{window_ms}_{minimum_distinct_wallets}"
        return [{**row, "rank_key": key} for row in rows], {"ADMITTED": len(rows)}

    def summarize(admitted, **_kwargs):
        key = admitted[0]["rank_key"]
        exact = "5.0000000000000002" if key == "300000_3" else "5.0000000000000001"
        return {
            "sample_count": 8,
            "distinct_days": 4,
            "net_pnl_usd": 5.0,
            "net_pnl_usd_exact_decimal": exact,
            "profit_factor": 2.0,
            "top_positive_trade_share": 0.5,
            "largest_positive_trade_pnl_usd_exact_decimal": "0.5",
            "total_positive_trade_pnl_usd_exact_decimal": "1",
            "total_lcb_usd": 1.0,
            "lcb_status": "MEASURED",
            "total_lcb_usd_exact_decimal": (
                "1.00000000000000002"
                if key == "300000_3"
                else "1.00000000000000001"
            ),
            "total_lcb_numeric_error_bound_usd_exact_decimal": "0.000000000000000001",
        }

    monkeypatch.setattr(module, "admit_consensus_train_rows", admit)
    monkeypatch.setattr(module, "summarize_train_rows", summarize)

    result = module.explore_copy_vault_vnext_train(
        {"provisional_without_physical_freeze": False}
    )

    assert result["selected"]["consensus_window_ms"] == 300_000
    assert result["selected"]["minimum_distinct_wallets"] == 3


def test_copy_vnext_selection_ignore_totalement_oos_et_exige_consensus_prior_only() -> None:
    day = 86_400_000
    rows: list[dict] = []
    for day_index in range(4):
        base = (20_000 + day_index) * day
        coin = "ETH" if day_index % 2 == 0 else "SOL"
        rows.extend(
            [
                _row(ts=base + 1_000, vault="0xa", coin=coin),
                _row(ts=base + 2_000, vault="0xb", coin=coin),
                _row(ts=base + 3_000, vault="0xc", coin=coin),
            ]
        )
    # A gigantic heldout winner must not alter TRAIN selection or its net.
    rows.append(
        _row(
            ts=99_999 * day,
            vault="0xdead",
            coin="BTC",
            segment="oos",
            net=1_000_000.0,
        )
    )
    report = {
        "provisional_without_physical_freeze": False,
        "trades": rows,
    }

    result = explore_copy_vault_vnext_train(report)

    assert result["selection_scope"] == "TRAIN_ONLY_PRE_FREEZE"
    assert result["heldout_evaluated"] is False
    assert result["train_rows_seen"] == 12
    assert result["selection_eligible"] is False
    assert result["selection_numeric_resolution"] == "NUMERIC_LCB_RANK_UNRESOLVED"
    assert result["selected"] is None
    assert result["diagnostic_train_candidate"]["statistics"]["net_pnl_usd"] == 8.0
    assert result["diagnostic_train_candidate"]["largest_coin_trade_share"] == 0.5


def test_vnext_preserve_le_symbole_natif_dans_les_lignes_et_votes():
    raw = _row(ts=1_800_000_000_000, vault="0xa", coin="kPEPE")
    [normalized] = _train_rows({"trades": [raw]})

    assert normalized["coin"] == "kPEPE"
    assert _identity_vote(normalized)["coin"] == "kPEPE"


def test_copy_vnext_refuse_de_selectionner_avant_freeze_physique_de_base() -> None:
    day = 86_400_000
    result = explore_copy_vault_vnext_train(
        {
            "provisional_without_physical_freeze": True,
            "trades": [
                _row(
                    ts=1_800_000_000_000 + day_index * day + wallet_index * 1_000,
                    vault=f"0x{wallet_index}",
                    coin="ETH" if day_index % 2 == 0 else "SOL",
                )
                for day_index in range(4)
                for wallet_index in range(3)
            ],
        }
    )
    assert result["status"] == "BASE_COPY_PARAMETERS_NOT_PHYSICALLY_FROZEN"
    assert result["selection_eligible"] is False
    assert result["physical_freeze_allowed"] is False
    assert result["freeze_candidate"] is None
    assert result["diagnostic_only"] is True
    assert result["diagnostic_not_admitted_pnl"] is True
    assert result["train_rows_seen"] == 12
    assert result["diagnostic_train_candidate_count"] >= 1
    assert result["diagnostic_selection_numeric_resolution"] == "NUMERIC_LCB_RANK_UNRESOLVED"
    assert result["diagnostic_train_candidate"]["statistics"]["net_pnl_usd"] > 0
    assert all(variant["eligible"] is False for variant in result["variants"])


def test_copy_vnext_fail_closed_when_execution_capacity_is_missing() -> None:
    day = 86_400_000
    rows: list[dict] = []
    for day_index in range(4):
        base = (30_000 + day_index) * day
        coin = "ETH" if day_index % 2 == 0 else "SOL"
        for wallet_index in range(3):
            rows.append(
                _row(
                    ts=base + (wallet_index + 1) * 1_000,
                    vault=f"0x{wallet_index}",
                    coin=coin,
                )
            )
    rows[0].pop("entry_capacity_usd")

    result = explore_copy_vault_vnext_train(
        {"provisional_without_physical_freeze": False, "trades": rows}
    )

    assert result["train_rows_seen"] == 11


def test_copy_vnext_fail_closed_when_execution_evidence_is_incomplete() -> None:
    required_fields = (
        "entry_price",
        "exit_price",
        "notional_usd",
        "entry_capacity_usd",
        "exit_capacity_usd",
        "reference_lag_ms",
        "entry_target_lag_ms",
        "exit_target_lag_ms",
        "observed_latency_ms",
        "fees_usd",
        "spread_cost_usd",
        "slippage_cost_usd",
        "latency_cost_usd",
    )
    for index, field in enumerate(required_fields):
        row = _row(ts=1_900_000_000_000 + index, vault=f"0x{index}")
        row.pop(field)
        result = explore_copy_vault_vnext_train(
            {"provisional_without_physical_freeze": False, "trades": [row]}
        )
        assert result["train_rows_seen"] == 0, field


def test_copy_vnext_refuses_capacity_below_notional() -> None:
    row = _row(ts=1_900_100_000_000, vault="0xcapacity")
    row["entry_capacity_usd"] = row["notional_usd"] - 0.01

    result = explore_copy_vault_vnext_train(
        {"provisional_without_physical_freeze": False, "trades": [row]}
    )

    assert result["train_rows_seen"] == 0


def test_copy_vnext_accepts_proven_cumulative_l2_depth_above_top_level() -> None:
    row = _row(ts=1_900_100_100_000, vault="0xl2-depth")
    row.update({
        "entry_capacity_usd": 20.0,
        "exit_capacity_usd": 20.0,
        "exact_l2_vwap_observed": True,
        "entry_executable_quote_depth_usd": 120.0,
        "entry_executable_quote_depth_exact_decimal": "120.0",
        "exit_executable_base_depth": 1.2,
        "exit_executable_base_depth_exact_decimal": "1.2",
    })

    assert _execution_evidence_complete(row) is True


def test_copy_vnext_rejects_cumulative_l2_exit_depth_below_position_quantity() -> None:
    row = _row(ts=1_900_100_200_000, vault="0xl2-short-exit")
    row.update({
        "entry_capacity_usd": 20.0,
        "exit_capacity_usd": 20.0,
        "exact_l2_vwap_observed": True,
        "entry_executable_quote_depth_usd": 120.0,
        "entry_executable_quote_depth_exact_decimal": "120.0",
        "exit_executable_base_depth": 0.99,
        "exit_executable_base_depth_exact_decimal": "0.99",
        "quantity": 1.0,
    })

    assert _execution_evidence_complete(row) is False


def test_copy_vnext_does_not_count_same_public_entity_as_independent_wallets() -> None:
    rows = [
        {
            **_row(ts=2_000_000_000_000 + index * 1_000, vault=f"0x{index}"),
            "public_entity_id": "public-entity-one",
        }
        for index in range(3)
    ]

    admitted, reasons = admit_consensus_train_rows(
        rows,
        window_ms=30_000,
        minimum_distinct_wallets=2,
    )

    assert admitted == []
    assert reasons["ENTITY_INDEPENDENCE_NOT_PROVEN"] >= 1


def test_copy_vnext_counts_each_metaorder_only_once_for_train_statistics() -> None:
    first = _row(ts=2_100_000_000_000, vault="0xa")
    second = _row(ts=2_100_000_001_000, vault="0xb")
    first["metaorder_id"] = "metaorder-shared"
    second["metaorder_id"] = "metaorder-shared"

    result = explore_copy_vault_vnext_train(
        {"provisional_without_physical_freeze": False, "trades": [first, second]}
    )

    assert result["train_rows_seen"] == 1


def test_copy_vnext_persists_causal_economic_entity_key_for_concentration() -> None:
    base = 2_200_000_000_000
    first = {**_row(ts=base, vault="0xa1"), "public_entity_id": "entity-a"}
    independent = {**_row(ts=base + 1_000, vault="0xb"), "public_entity_id": "entity-b"}
    same_entity = {**_row(ts=base + 2_000, vault="0xa2"), "public_entity_id": "entity-a"}

    admitted, reasons = admit_consensus_train_rows(
        [first, independent, same_entity],
        window_ms=30_000,
        minimum_distinct_wallets=2,
    )

    assert reasons["ADMITTED"] >= 2
    assert admitted[-1]["entity_concentration_key_at_signal"] == "public:entity-a"
    assert admitted[-1]["entity_cluster_id_at_signal"].startswith("entity-")


def test_vnext_window_index_preserves_boundary_and_prior_only_consensus() -> None:
    rows = [
        _row(ts=1_000, vault="0xa"),
        _row(ts=2_000, vault="0xb"),
        _row(ts=2_500, vault="0xother", coin="BTC"),
        _row(ts=2_600, vault="0xshort", coin="ETH") | {"direction": -1},
        _row(ts=3_000, vault="0xc"),
        _row(ts=3_000, vault="0xd"),
        _row(ts=4_000, vault="0xe"),
    ]

    admitted, reasons = admit_consensus_train_rows(
        rows, window_ms=2_000, minimum_distinct_wallets=4,
    )

    assert [row["trade_id"] for row in admitted] == ["train-0xe-ETH-4000"]
    assert reasons["INSUFFICIENT_PRIOR_DISTINCT_WALLET_CONSENSUS"] == 6
