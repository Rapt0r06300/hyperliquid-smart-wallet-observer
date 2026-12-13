"""D87 — reprise d'un stop refusé sur les prochains carnets exécutables (PAPER)."""
from __future__ import annotations

from hl_observer.backtesting import copy_vault_executable as executable
from hl_observer.backtesting import copy_vault_v21_frozen as frozen


def _event() -> dict:
    return {
        "event_id": "risk-exit-open",
        "ts_ms": 1_000,
        "coin": "BTC",
        "direction": 1,
        "action": "OPEN",
        "dir": "Open Long",
        "vault": "0xA",
        "taille_usd": 100.0,
        "move_frac": 0.01,
    }


def _book(
    ts_ms: int,
    bid: float,
    ask: float,
    *,
    capacity: float = 1_000.0,
    l2_depth_usd: float | None = None,
    causal: bool = True,
    epoch: int = 0,
) -> dict:
    l2_depth = capacity if l2_depth_usd is None else l2_depth_usd
    return {
        "coin": "BTC",
        "ts_ms": ts_ms,
        "bid": bid,
        "ask": ask,
        "capacity_usd": capacity,
        # By default, the L2 size agrees with the declared top-level capacity.
        # D82 integration below explicitly exercises larger cumulative depth.
        "bids5": [[bid, l2_depth / bid]],
        "asks5": [[ask, l2_depth / ask]],
        "source_line": ts_ms,
        "causal_observation": causal,
        "connection_id": "risk-exit-test-session",
        "l2_gap_epoch": epoch,
    }


def _books(
    *,
    first_capacity: float,
    second_capacity: float,
    first_l2_depth_usd: float | None = None,
    second_l2_depth_usd: float | None = None,
    first_causal: bool = True,
    second_causal: bool = True,
    second_epoch: int = 0,
    first_epoch: int = 0,
    fallback_capacity: float = 1_000.0,
    fallback_l2_depth_usd: float | None = None,
    fallback_causal: bool = True,
    fallback_epoch: int = 0,
) -> list[dict]:
    return [
        _book(1_000, 99.99, 100.01),
        _book(61_000, 100.0, 100.02),
        _book(
            71_000, 98.8, 98.82, capacity=first_capacity,
            l2_depth_usd=first_l2_depth_usd, causal=first_causal,
            epoch=first_epoch,
        ),
        _book(
            81_000, 98.5, 98.52, capacity=second_capacity,
            l2_depth_usd=second_l2_depth_usd, causal=second_causal,
            epoch=second_epoch,
        ),
        _book(
            961_000, 101.5, 101.52, capacity=fallback_capacity,
            l2_depth_usd=fallback_l2_depth_usd, causal=fallback_causal,
            epoch=fallback_epoch,
        ),
    ]


def _initial_trade(metaorder: dict, books: list[dict]) -> dict:
    trade, reason = executable.execute_metaorder(
        metaorder,
        books,
        horizon_ms=900_000,
        notional_usd=50.0,
        copy_delay_ms=60_000,
        max_reference_lag_ms=30_000,
        max_target_lag_ms=30_000,
        require_causal_books=True,
    )
    assert reason == "LIQUIDATABLE_NET" and trade is not None
    return trade


def _manual_open_trade() -> dict:
    return {
        "entry_ts_ms": 61_000,
        "exit_ts_ms": 961_000,
        "direction": 1,
        "entry_price": 100.02,
        "quantity": 50.0 / 100.02,
        "notional_usd": 50.0,
        "paper_read_only": True,
        "real_execution": False,
    }


def test_stop_refuse_a_71s_puis_est_execute_au_prochain_carnet_admissible():
    metaorder = executable.cluster_metaorders([_event()])[0][0]
    books = _books(
        first_capacity=40.0,
        first_l2_depth_usd=1_000.0,
        first_causal=False,
        second_capacity=1_000.0,
    )
    trade = _initial_trade(metaorder, books)

    adjusted, reason = frozen._apply_risk_exit(
        trade,
        metaorder,
        books,
        stop_loss_bps=40.0,
        take_profit_bps=1_000.0,
        horizon_ms=900_000,
        copy_delay_ms=60_000,
        max_reference_lag_ms=30_000,
    )

    assert reason == "EXECUTABLE_NET_STOP"
    assert adjusted["exit_ts_ms"] == 81_000
    assert adjusted["risk_exit_retry_count"] == 1
    assert adjusted["risk_exit_attempts"][0]["reason"] == "NON_CAUSAL_FORWARD_BOOK"
    assert adjusted["net_pnl_usd"] < 0.0
    assert adjusted["paper_read_only"] is True and adjusted["real_execution"] is False


def test_stop_uses_cumulative_l2_when_top_level_capacity_is_lower():
    metaorder = executable.cluster_metaorders([_event()])[0][0]
    books = _books(
        first_capacity=40.0,
        first_l2_depth_usd=1_000.0,
        second_capacity=1_000.0,
    )
    trade = _initial_trade(metaorder, books)

    adjusted, reason = frozen._apply_risk_exit(
        trade,
        metaorder,
        books,
        stop_loss_bps=40.0,
        take_profit_bps=1_000.0,
        horizon_ms=900_000,
        copy_delay_ms=60_000,
        max_reference_lag_ms=30_000,
    )

    assert reason == "EXECUTABLE_NET_STOP"
    assert adjusted["exit_ts_ms"] == 71_000
    assert adjusted["risk_exit_retry_count"] == 0


def test_premier_stop_executable_est_applique_sans_retard():
    metaorder = executable.cluster_metaorders([_event()])[0][0]
    books = _books(first_capacity=1_000.0, second_capacity=1_000.0)
    trade = _initial_trade(metaorder, books)

    adjusted, reason = frozen._apply_risk_exit(
        trade, metaorder, books, stop_loss_bps=40.0, take_profit_bps=1_000.0,
        horizon_ms=900_000, copy_delay_ms=60_000, max_reference_lag_ms=30_000,
    )

    assert reason == "EXECUTABLE_NET_STOP"
    assert adjusted["exit_ts_ms"] == 71_000
    assert adjusted["risk_exit_retry_count"] == 0


def test_si_tous_les_carnets_refusent_le_stop_le_repli_garde_les_motifs():
    metaorder = executable.cluster_metaorders([_event()])[0][0]
    books = _books(
        first_capacity=1_000.0,
        second_capacity=1_000.0,
        first_causal=False,
        second_causal=False,
        fallback_causal=False,
    )

    adjusted, reason = frozen._apply_risk_exit(
        _manual_open_trade(), metaorder, books, stop_loss_bps=40.0, take_profit_bps=1_000.0,
        horizon_ms=900_000, copy_delay_ms=60_000, max_reference_lag_ms=30_000,
    )

    assert reason == "RECONSTRUCTION_REFUSED_FALLBACK"
    assert adjusted["risk_exit_trigger"] == "RECONSTRUCTION_REFUSED_FALLBACK"
    assert adjusted["risk_exit_pending_at_fallback"] is True
    assert [attempt["attempt_ts_ms"] for attempt in adjusted["risk_exit_attempts"]] == [71_000, 81_000, 961_000]
    assert all(attempt["reason"] == "NON_CAUSAL_FORWARD_BOOK" for attempt in adjusted["risk_exit_attempts"])


def test_le_retry_apres_rupture_de_carnet_ne_fusionne_pas_les_epochs():
    metaorder = executable.cluster_metaorders([_event()])[0][0]
    books = _books(
        first_capacity=1_000.0,
        second_capacity=1_000.0,
        second_epoch=1,
        first_epoch=1,
        fallback_epoch=1,
    )

    adjusted, reason = frozen._apply_risk_exit(
        _manual_open_trade(), metaorder, books, stop_loss_bps=40.0, take_profit_bps=1_000.0,
        horizon_ms=900_000, copy_delay_ms=60_000, max_reference_lag_ms=30_000,
    )

    assert reason == "RECONSTRUCTION_REFUSED_FALLBACK"
    assert adjusted["risk_exit_pending_at_fallback"] is True
    assert adjusted["risk_exit_attempts"][0]["reason"] == "L2_GAP_EPOCH_CROSSED"
    assert all(attempt["reason"] != "LIQUIDATABLE_NET" for attempt in adjusted["risk_exit_attempts"])
