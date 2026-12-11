from __future__ import annotations

import math

import pytest

from hl_observer.risk.proportional_paper_sizer import (
    ProportionalSizingConfig,
    size_proportional_paper_notional,
)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("leader_size", float("nan")),
        ("leader_price", float("inf")),
        ("equity_usdt", float("-inf")),
    ],
)
def test_sizer_refuse_les_entrees_non_finies_sans_exposer_un_montant_inconnu(field, value) -> None:
    args = {"leader_size": 1.0, "leader_price": 100.0, "equity_usdt": 100.0}
    args[field] = value

    decision = size_proportional_paper_notional(**args)

    assert decision.accepted is False
    assert decision.reason == "SIZING_INPUT_NONFINITE"
    assert decision.paper_notional_usdt == 0.0  # aucune allocation paper n'a été admise
    assert decision.leader_notional_usdt is None
    assert decision.copy_ratio is None
    assert math.isfinite(decision.paper_notional_usdt)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("leader_size", None),
        ("leader_price", True),
        ("leader_price", 0.0),
        ("equity_usdt", -1.0),
    ],
)
def test_sizer_refuse_les_entrees_absentes_mal_typees_ou_non_positives(field, value) -> None:
    args = {"leader_size": 1.0, "leader_price": 100.0, "equity_usdt": 100.0}
    args[field] = value

    decision = size_proportional_paper_notional(**args)

    assert decision.accepted is False
    assert decision.reason == "SIZING_INPUT_INVALID"
    assert decision.paper_notional_usdt == 0.0
    assert decision.leader_notional_usdt is None


@pytest.mark.parametrize(
    "config",
    [
        ProportionalSizingConfig(copy_ratio=float("nan")),
        ProportionalSizingConfig(max_mirror_notional_usdt=float("inf")),
        ProportionalSizingConfig(max_equity_pct=100.01),
        ProportionalSizingConfig(min_notional_usdt=-1.0),
    ],
)
def test_sizer_refuse_une_configuration_non_finie_ou_hors_limites(config) -> None:
    decision = size_proportional_paper_notional(
        leader_size=100.0,
        leader_price=100.0,
        equity_usdt=100.0,
        config=config,
    )

    assert decision.accepted is False
    assert decision.reason == "SIZING_CONFIG_INVALID"
    assert decision.paper_notional_usdt == 0.0
    assert decision.leader_notional_usdt == 10_000.0


def test_sizer_affiche_le_seuil_equite_minimal_sans_augmenter_le_montant() -> None:
    config = ProportionalSizingConfig()
    a_100 = size_proportional_paper_notional(
        leader_size=10_000.0, leader_price=1.0, equity_usdt=100.0, config=config
    )
    a_199 = size_proportional_paper_notional(
        leader_size=10_000.0, leader_price=1.0, equity_usdt=199.0, config=config
    )
    a_200 = size_proportional_paper_notional(
        leader_size=10_000.0, leader_price=1.0, equity_usdt=200.0, config=config
    )

    assert a_100.accepted is False and a_100.paper_notional_usdt == 5.0
    assert a_100.minimum_order_possible_before_costs is True
    assert a_100.minimum_equity_required_before_costs_usdt == 200.0
    assert a_199.accepted is False and a_199.paper_notional_usdt == 9.95
    # 200 USD n'est qu'une frontière mathématique de fixture; aucune exécution n'est créée.
    assert a_200.accepted is True and a_200.paper_notional_usdt == 10.0


def test_sizer_indique_si_le_leader_ou_le_plafond_rend_le_minimum_impossible() -> None:
    trop_petit = size_proportional_paper_notional(
        leader_size=1.0, leader_price=100.0, equity_usdt=100.0
    )
    plafond_trop_bas = size_proportional_paper_notional(
        leader_size=100.0,
        leader_price=100.0,
        equity_usdt=100.0,
        config=ProportionalSizingConfig(max_mirror_notional_usdt=5.0),
    )
    desactive = size_proportional_paper_notional(
        leader_size=100.0,
        leader_price=100.0,
        equity_usdt=100.0,
        config=ProportionalSizingConfig(copy_ratio=0.0),
    )

    assert trop_petit.minimum_order_possible_before_costs is False
    assert trop_petit.minimum_equity_required_before_costs_usdt is None
    assert plafond_trop_bas.minimum_order_possible_before_costs is False
    assert plafond_trop_bas.minimum_equity_required_before_costs_usdt is None
    assert desactive.reason == "MIRROR_DISABLED_BY_CONFIG"
    assert desactive.minimum_order_possible_before_costs is False
