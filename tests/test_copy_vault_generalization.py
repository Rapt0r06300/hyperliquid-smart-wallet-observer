from __future__ import annotations

from decimal import Decimal

import pytest

from hl_observer.backtesting.copy_vault_generalization import (
    compare_long_short_net_edge,
    derive_heldout_vault_generalization,
)


def _trade(
    vault: str, ts: int, net: float, suffix: str, *, coin: str = "BTC", direction: int = 1
) -> dict:
    return {
        "vault": vault,
        "signal_ts_ms": ts,
        "net_pnl_usd": net,
        "notional_usd": 100.0,
        "trade_id": suffix * 64,
        "liquidatable_net": True,
        "coin": coin,
        "direction": direction,
    }


def test_generalisation_exclut_tout_vault_deja_vu_avant_oos() -> None:
    trades = [
        _trade("A", 100, 1.0, "a"),
        _trade("A", 300, 3.0, "b"),
        _trade("B", 300, 2.0, "c"),
    ]
    proof = derive_heldout_vault_generalization(trades, oos_start_ms=200)
    assert proof is not None
    assert proof["sample_count"] == 1
    assert proof["vaults_held_out"] == ["B"]
    assert proof["net_pnl_usd"] == 2.0
    assert proof["net_bps"] == 200.0
    assert proof["pre_oos_observed_identity_count"] == 1


def test_generalisation_exclut_un_vault_observe_avant_oos_meme_non_executable() -> None:
    prior_unexecutable = {
        "vault": "A",
        "signal_ts_ms": 100,
        "liquidatable_net": False,
        "coin": "BTC",
    }
    trades = [
        prior_unexecutable,
        _trade("A", 300, 3.0, "a"),
        _trade("B", 300, 2.0, "b"),
    ]

    proof = derive_heldout_vault_generalization(trades, oos_start_ms=200)

    assert proof is not None
    assert proof["sample_count"] == 1
    assert proof["vaults_held_out"] == ["B"]


def test_generalisation_reconcilie_alias_explicite_dans_les_observations_pre_oos() -> None:
    prior_alias = {
        "vault": "old-wallet-label",
        "wallet_aliases": ["0xabc"],
        "signal_ts_ms": 100,
        "liquidatable_net": False,
    }
    proof = derive_heldout_vault_generalization(
        [prior_alias, _trade("0xabc", 300, 3.0, "a"), _trade("0xdef", 300, 2.0, "b")],
        oos_start_ms=200,
    )

    assert proof is not None
    assert proof["sample_count"] == 1
    assert proof["vaults_held_out"] == ["0xdef"]
    assert proof["pre_oos_observed_identity_count"] == 2


def _direction_row(
    direction: str,
    ts: int,
    episode: str,
    gross: float,
    *,
    coin: str = "BTC",
    regime: str = "normal",
    outcome_available_at_ms: int | None = None,
    pair_id: str | None = None,
) -> dict:
    return {
        "direction": direction,
        "signal_ts_ms": ts,
        "outcome_available_at_ms": outcome_available_at_ms or ts + 1,
        "episode_id": episode,
        "signal_pair_id": pair_id or episode,
        "coin": coin,
        "regime": regime,
        "gross_edge_bps": gross,
        "fees_bps": 2.0,
        "spread_bps": 1.0,
        "slippage_bps": 1.0,
        "latency_bps": 0.5,
        "funding_bps": 0.5 if direction == "LONG" else -0.5,
    }


def test_long_short_edge_uses_same_measured_cost_model() -> None:
    train = [
        _direction_row("LONG", 100, "tr-l", 8.0, pair_id="train-1"),
        _direction_row("SHORT", 110, "tr-s", 7.0, pair_id="train-1"),
    ]
    oos = [
        _direction_row("LONG", 2_000, "oos-l-1", 8.0, pair_id="oos-1"),
        _direction_row("LONG", 2_010, "oos-l-2", 7.0, pair_id="oos-2"),
        _direction_row("LONG", 2_020, "oos-l-3", 9.0, pair_id="oos-3"),
        _direction_row("SHORT", 2_030, "oos-s-1", 7.0, pair_id="oos-1"),
        _direction_row("SHORT", 2_040, "oos-s-2", 6.0, pair_id="oos-2"),
        _direction_row("SHORT", 2_050, "oos-s-3", 8.0, pair_id="oos-3"),
    ]

    result = compare_long_short_net_edge(train, oos, cutoff_ms=1_000)

    assert result["status"] == "COMPARABLE"
    assert result["oos_by_direction"]["LONG"]["mean_net_edge_bps"] == 3.0
    assert result["oos_by_direction"]["SHORT"]["mean_net_edge_bps"] == 3.0
    assert result["funding_signed_and_measured"] is True
    assert result["promotion"] == "DISABLED_UNTIL_REVIEW"


def test_long_short_edge_rejects_missing_side_or_future_split() -> None:
    invalid = _direction_row("LONG", 2_000, "tr-future", 8.0)
    assert compare_long_short_net_edge(
        [invalid],
        [_direction_row("LONG", 3_000, "oos-l", 8.0)],
        cutoff_ms=1_000,
    )["status"] == "UNMEASURABLE"

    insufficient = compare_long_short_net_edge(
        [_direction_row("LONG", 100, "tr-l", 8.0)],
        [
            _direction_row("LONG", 2_000, "oos-l-1", 8.0),
            _direction_row("LONG", 2_010, "oos-l-2", 8.0),
            _direction_row("LONG", 2_020, "oos-l-3", 8.0),
        ],
        cutoff_ms=1_000,
    )
    assert insufficient["status"] == "UNMEASURABLE"
    assert insufficient["reason"] == "INSUFFICIENT_OOS_SIDE_SAMPLE"


def test_long_short_refuse_des_univers_de_marches_disjoints() -> None:
    train = [
        _direction_row("LONG", 100, "tl", 8.0, pair_id="train-1"),
        _direction_row("SHORT", 101, "ts", 8.0, pair_id="train-1"),
    ]
    oos = [
        *[_direction_row("LONG", 2_000 + i, f"lb{i}", 8.0, coin="BTC", pair_id=f"p{i}") for i in range(3)],
        *[_direction_row("SHORT", 2_100 + i, f"se{i}", 8.0, coin="ETH", pair_id=f"p{i}") for i in range(3)],
    ]

    result = compare_long_short_net_edge(train, oos, cutoff_ms=1_000)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "NO_COMMON_MARKET_REGIME_TIME_SUPPORT"


def test_long_short_refuse_meme_episode_dans_train_et_oos() -> None:
    train = [
        _direction_row("LONG", 100, "shared", 8.0, pair_id="train-1"),
        _direction_row("SHORT", 101, "ts", 8.0, pair_id="train-1"),
    ]
    oos = [
        _direction_row("LONG", 2_000, "shared", 8.0, pair_id="oos-1"),
        _direction_row("SHORT", 2_001, "os", 8.0, pair_id="oos-1"),
    ]

    result = compare_long_short_net_edge(train, oos, cutoff_ms=1_000, min_oos_trades_per_side=1)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "EPISODE_ID_CROSSES_SPLIT"
    assert result["cross_split_episode_ids_count"] == 1


def test_long_short_exclut_issue_train_dont_le_resultat_arrive_apres_cutoff() -> None:
    crossing = _direction_row(
        "LONG", 900, "long-open", 8.0, outcome_available_at_ms=1_001
    )
    crossing["signal_pair_id"] = "train-1"
    train = [crossing, _direction_row("SHORT", 901, "short-train", 8.0, pair_id="train-1")]
    oos = [
        _direction_row("LONG", 2_000, "long-oos", 8.0, pair_id="oos-1"),
        _direction_row("SHORT", 2_001, "short-oos", 8.0, pair_id="oos-1"),
    ]

    result = compare_long_short_net_edge(train, oos, cutoff_ms=1_000, min_oos_trades_per_side=1)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "OUTCOME_CROSSES_CUTOFF"


def test_long_short_dedoublonne_episode_identique_a_linterieur_du_split() -> None:
    long_train = _direction_row("LONG", 100, "tl", 8.0, pair_id="train-1")
    short_train = _direction_row("SHORT", 101, "ts", 8.0, pair_id="train-1")
    oos = [
        *[_direction_row("LONG", 2_000 + i, f"ol{i}", 8.0, pair_id=f"p{i}") for i in range(3)],
        *[_direction_row("SHORT", 2_100 + i, f"os{i}", 8.0, pair_id=f"p{i}") for i in range(3)],
    ]

    result = compare_long_short_net_edge(
        [long_train, dict(long_train), short_train, dict(short_train)],
        oos,
        cutoff_ms=1_000,
    )

    assert result["status"] == "COMPARABLE"
    assert result["train_rows"] == 2
    assert result["train_exact_duplicates"] == 2


def test_long_short_refuse_deux_episodes_directionnels_pour_le_meme_signal() -> None:
    train = [
        _direction_row("LONG", 100, "tl-1", 8.0, pair_id="train-1"),
        _direction_row("LONG", 100, "tl-2", 8.0, pair_id="train-1"),
        _direction_row("SHORT", 101, "ts", 8.0, pair_id="train-1"),
    ]
    oos = [
        _direction_row("LONG", 2_000, "ol", 8.0, pair_id="oos-1"),
        _direction_row("SHORT", 2_001, "os", 8.0, pair_id="oos-1"),
    ]

    result = compare_long_short_net_edge(train, oos, cutoff_ms=1_000, min_oos_trades_per_side=1)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "DUPLICATE_DIRECTION_FOR_SIGNAL_PAIR"


def test_long_short_refuse_la_periode_si_issue_non_horodatee() -> None:
    row = _direction_row("LONG", 100, "tl", 8.0)
    row.pop("outcome_available_at_ms")

    result = compare_long_short_net_edge(
        [row, _direction_row("SHORT", 101, "ts", 8.0, pair_id="train-1")],
        [_direction_row("LONG", 2_000, "ol", 8.0, pair_id="oos-1"), _direction_row("SHORT", 2_001, "os", 8.0, pair_id="oos-1")],
        cutoff_ms=1_000,
        min_oos_trades_per_side=1,
    )

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "INVALID_DIRECTION_SPLIT_OR_COST"


def test_generalisation_ne_fabrique_pas_de_preuve_sans_vault_inedit() -> None:
    trades = [_trade("A", 100, 1.0, "a"), _trade("A", 300, 2.0, "b")]
    proof = derive_heldout_vault_generalization(trades, oos_start_ms=200)
    assert proof is not None
    assert proof["sample_count"] == 0
    assert proof["net_bps"] is None
    assert proof["heldout_vault_count"] == 0
    assert proof["net_pnl_usd"] is None
    assert proof["notional_usd"] is None
    assert proof["max_drawdown_usd"] is None


def test_generalisation_agrege_economie_nette_par_vault_et_ids() -> None:
    trades = [
        _trade("B", 300, 1.0, "a"),
        _trade("B", 400, -0.25, "b"),
        _trade("C", 500, 0.5, "c"),
    ]
    proof = derive_heldout_vault_generalization(trades, oos_start_ms=200)
    assert proof is not None
    assert proof["sample_count"] == 3
    assert proof["heldout_vault_count"] == 2
    assert proof["heldout_profit_vault_count"] == 2
    assert proof["min_heldout_vault_net_pnl_usd"] == 0.5
    assert proof["trade_ids_count"] == 3
    assert len(proof["trade_ids_sha256"]) == 64


def test_generalisation_refuse_frontiere_oos_absente() -> None:
    assert derive_heldout_vault_generalization([], oos_start_ms=None) is None


def test_generalisation_refuse_frontiere_et_timestamps_non_entiers() -> None:
    valid = _trade("B", 300, 1.0, "a")
    assert derive_heldout_vault_generalization([valid], oos_start_ms=200.5) is None
    assert derive_heldout_vault_generalization([valid], oos_start_ms=True) is None

    for invalid_ts in (0, -1, 300.5, True, "300"):
        row = {**valid, "signal_ts_ms": invalid_ts}
        proof = derive_heldout_vault_generalization([row], oos_start_ms=200)
        assert proof is not None
        assert proof["sample_count"] == 0
        assert proof["net_pnl_usd"] is None


@pytest.mark.parametrize("invalid_direction", [True, False, 1.0, "1", 0, 2])
def test_strict_generalisation_rejette_direction_ambigue(invalid_direction) -> None:
    row = _strict_trade(net=1.0, gross=1.0, suffix="d")
    row["direction"] = invalid_direction

    proof = derive_heldout_vault_generalization([row], oos_start_ms=200)

    assert proof is not None
    assert proof["sample_count"] == 0
    assert proof["economic_claim_eligible"] is False


def test_generalisation_ne_confond_pas_les_symboles_native_case_sensitive():
    proof = derive_heldout_vault_generalization(
        [
            _trade("A", 300, 1.0, "a", coin="kPEPE", direction=1),
            _trade("B", 301, 1.0, "b", coin="KPEPE", direction=-1),
        ],
        oos_start_ms=200,
    )

    assert proof is not None
    assert proof["vault_conflict_pairs"] == 0


def _strict_trade(*, net: float, gross: float, suffix: str) -> dict:
    return {
        **_trade("B", 300, net, suffix),
        "gross_pnl_usd": gross,
        "fees_usd": 0.0,
        "spread_cost_usd": 0.0,
        "slippage_cost_usd": 0.0,
        "latency_cost_usd": 0.0,
        "entry_capacity_usd": 200.0,
        "exit_capacity_usd": 200.0,
        "causal_books_eligible": True,
        "causal_forward_eligible": True,
        "paper_read_only": True,
        "real_execution": False,
        "reference_lag_ms": 1.0,
        "entry_target_lag_ms": 1.0,
        "exit_target_lag_ms": 1.0,
        "observed_latency_ms": 1.0,
    }


def _strict_proof(rows: list[dict], *, oos_start_ms: int):
    return derive_heldout_vault_generalization(
        rows,
        oos_start_ms=oos_start_ms,
        observation_events=rows,
        observation_inventory_complete=True,
    )


def test_strict_generalization_uses_cumulative_l2_depth_when_top_is_smaller() -> None:
    row = _strict_trade(net=1.0, gross=1.0, suffix="m")
    row.update({
        "entry_capacity_usd": 20.0,
        "exit_capacity_usd": 20.0,
        "exact_l2_vwap_observed": True,
        "quantity": 0.5,
        "entry_executable_quote_depth_usd": 100.0,
        "entry_executable_quote_depth_exact_decimal": "100.0",
        "exit_executable_base_depth": 1.0,
        "exit_executable_base_depth_exact_decimal": "1.0",
    })

    proof = _strict_proof([row], oos_start_ms=200)

    assert proof is not None
    assert proof["sample_count"] == 1
    assert proof["economic_claim_eligible"] is True


def test_strict_generalization_rejects_insufficient_l2_exit_quantity() -> None:
    row = _strict_trade(net=1.0, gross=1.0, suffix="n")
    row.update({
        "entry_capacity_usd": 20.0,
        "exit_capacity_usd": 20.0,
        "exact_l2_vwap_observed": True,
        "quantity": 0.5,
        "entry_executable_quote_depth_usd": 100.0,
        "entry_executable_quote_depth_exact_decimal": "100.0",
        "exit_executable_base_depth": 0.49,
        "exit_executable_base_depth_exact_decimal": "0.49",
    })

    proof = _strict_proof([row], oos_start_ms=200)

    assert proof is not None
    assert proof["sample_count"] == 0
    assert proof["rejection_reasons"]["INSUFFICIENT_EXECUTABLE_CAPACITY"] == 1


def test_strict_generalisation_rejects_relative_tolerance_pnl_forgery() -> None:
    forged = _strict_trade(net=999_999_999.0, gross=1_000_000_000.0, suffix="d")

    proof = _strict_proof([forged], oos_start_ms=200)

    assert proof is not None
    assert proof["sample_count"] == 0
    assert proof["economic_claim_eligible"] is False
    assert proof["rejection_reasons"]["ECONOMIC_RECONCILIATION_FAILED"] == 1


def test_strict_generalisation_never_credits_reconciliation_tolerance() -> None:
    row = _strict_trade(net=1.000000005, gross=1.0, suffix="e")

    proof = _strict_proof([row], oos_start_ms=200)

    assert proof is not None
    assert proof["economic_claim_eligible"] is True
    assert proof["net_pnl_usd"] <= 1.0
    assert Decimal(proof["net_pnl_usd_exact_decimal"]) == Decimal("1.0")


def test_strict_generalisation_detects_share_just_above_half_without_float_rounding() -> None:
    values = ("0.50000000000000001", "0.49999999999999999")
    trades = []
    for index, net in enumerate(values):
        row = _strict_trade(net=0.5, gross=0.5, suffix=chr(ord("f") + index))
        row["net_pnl_usd"] = net
        row["gross_pnl_usd"] = net
        trades.append(row)

    proof = _strict_proof(trades, oos_start_ms=200)

    assert proof is not None
    assert proof["economic_claim_eligible"] is True
    assert proof["one_big_win_dependency"] is True
    assert proof["largest_positive_trade_share"] == 0.5
    assert Decimal(proof["largest_positive_trade_share_upper_bound_decimal"]) > Decimal("0.50")
    assert proof["one_big_win_share_threshold_exact_decimal"] == "0.50"


def test_strict_generalisation_refuse_claim_si_inventaire_evenements_manquant() -> None:
    row = _strict_trade(net=1.0, gross=1.0, suffix="g")

    proof = derive_heldout_vault_generalization([row], oos_start_ms=200)

    assert proof is not None
    assert proof["observation_inventory_complete"] is False
    assert proof["economic_claim_eligible"] is False
    assert proof["net_bps"] is None


def test_inventaire_evenements_exclut_wallet_non_executable_absent_des_trades() -> None:
    trades = [_trade("A", 300, 3.0, "h"), _trade("B", 300, 2.0, "i")]
    events = [
        {"vault": "A", "ts_ms": 100, "action": "OPEN"},
        {"vault": "A", "ts_ms": 300, "action": "OPEN"},
        {"vault": "B", "ts_ms": 300, "action": "OPEN"},
    ]

    proof = derive_heldout_vault_generalization(
        trades,
        oos_start_ms=200,
        observation_events=events,
        observation_inventory_complete=True,
    )

    assert proof is not None
    assert proof["vaults_held_out"] == ["B"]
    assert proof["pre_oos_observed_identity_count"] == 1
    assert proof["observation_inventory_covers_trades"] is True


def test_inventaire_incomplet_ne_peut_pas_rendre_un_resultat_economique_admissible() -> None:
    rows = [_strict_trade(net=1.0, gross=1.0, suffix="j")]
    proof = derive_heldout_vault_generalization(
        rows,
        oos_start_ms=200,
        observation_events=[],
        observation_inventory_complete=True,
    )

    assert proof is not None
    assert proof["observation_inventory_complete"] is False
    assert proof["observation_inventory_covers_trades"] is False
    assert proof["economic_claim_eligible"] is False


def test_inventaire_et_trades_ne_peuvent_pas_partager_un_iterateur_consomme() -> None:
    rows = iter([_strict_trade(net=1.0, gross=1.0, suffix="k")])
    proof = derive_heldout_vault_generalization(
        rows,
        oos_start_ms=200,
        observation_events=rows,
        observation_inventory_complete=True,
    )

    assert proof is not None
    assert proof["observation_inventory_complete"] is False
    assert proof["economic_claim_eligible"] is False


def test_inventaire_non_iterable_refuse_sans_exception():
    row = _strict_trade(net=1.0, gross=1.0, suffix="l")
    proof = derive_heldout_vault_generalization(
        [row],
        oos_start_ms=200,
        observation_events=object(),
        observation_inventory_complete=True,
    )

    assert proof is not None
    assert proof["observation_inventory_complete"] is False
    assert proof["observation_inventory_invalid_rows"] == 1
    assert proof["economic_claim_eligible"] is False
