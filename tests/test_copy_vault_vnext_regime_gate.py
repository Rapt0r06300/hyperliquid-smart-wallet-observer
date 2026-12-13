from __future__ import annotations

from hl_observer.backtesting.copy_vault_vnext_train import explore_copy_vault_vnext_train


def _row(*, ts: int, vault: str, coin: str, regime_id: str) -> dict:
    # 13/12/2026 : contrat du 11/12 (« guard L4 intent and entity provenance ») — une ligne d'entraînement doit porter
    # ses instants d'entrée/sortie, sa quantité (brut recalculé) et ses preuves de carnet SAFE ; même modèle que
    # tests/test_copy_vault_vnext_train.py. Sans elles, la ligne est écartée et le test ne voit plus 12 lignes.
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
        for role, receive_ts in (("REFERENCE", ts), ("ENTRY", entry_ts), ("EXIT", exit_ts))
    ]
    return {
        "entry_ts_ms": entry_ts,
        "exit_ts_ms": exit_ts,
        "quantity": 1.0,
        "execution_book_safe_evidence_status": "SAFE_CAUSAL_COMPLETE",
        "execution_book_evidence_refs": refs,
        "trade_id": f"train-{vault}-{coin}-{ts}",
        "metaorder_id": f"meta-{vault}-{coin}-{ts}",
        "vault": vault,
        "coin": coin,
        "direction": 1,
        "signal_ts_ms": ts,
        "walk_forward_segment": "train",
        "regime_id": regime_id,
        "liquidatable_net": True,
        "public_entity_id": f"entity-{vault.lower()}",
        "entry_price": 2_000.0,
        "exit_price": 2_001.0,
        "notional_usd": 100.0,
        "entry_capacity_usd": 1_000.0,
        "exit_capacity_usd": 1_000.0,
        "reference_lag_ms": 0,
        "entry_target_lag_ms": 0,
        "exit_target_lag_ms": 0,
        "observed_latency_ms": 0,
        "gross_pnl_usd": 1.0,
        "fees_usd": 0.0,
        "spread_cost_usd": 0.0,
        "slippage_cost_usd": 0.0,
        "latency_cost_usd": 0.0,
        "net_pnl_usd": 1.0,
    }


def test_copy_vnext_rejects_train_candidate_concentrated_in_one_causal_regime() -> None:
    day_ms = 86_400_000
    rows: list[dict] = []
    for day_index in range(4):
        base = (40_000 + day_index) * day_ms
        coin = "ETH" if day_index % 2 == 0 else "SOL"
        for wallet_index in range(3):
            rows.append(
                _row(
                    ts=base + (wallet_index + 1) * 1_000,
                    vault=f"0x{wallet_index}",
                    coin=coin,
                    regime_id="trend-low-vol",
                )
            )

    result = explore_copy_vault_vnext_train(
        {"provisional_without_physical_freeze": False, "trades": rows}
    )

    assert result["train_rows_seen"] == 12
    assert result["selection_eligible"] is False
    assert result["selected"] is None
    assert all(variant["distinct_regimes"] == 1 for variant in result["variants"])
    assert all(variant["train_statistics_eligible"] is False for variant in result["variants"])
