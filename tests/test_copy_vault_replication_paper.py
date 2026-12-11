"""Réplication PAPER sous contraintes réelles (capital du CONTRAT, ordre minimal, frais, écart, funding).

Le capital n'est JAMAIS recopié en dur ici : il est lu dans ``PAPER_EQUITY_USD``, source unique du
contrat. Ce fichier épinglait ``350.0`` à quatre endroits ; le contrat est passé à 100 USD et des
tests ont rougi alors que le code de production, lui, était JUSTE (il lisait bien la constante).
Une grandeur, une seule valeur — sinon le test accuse le code à tort au prochain changement.
"""
from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from hl_observer.backtesting import copy_vault_replication_paper as R
from hl_observer.backtesting.copy_vault_copiability_entrees import PricePanel
from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.fees.hyperliquid_fees import MIN_ORDER_VALUE_USD, TAKER_PERP_BPS

HEURE = 3_600_000
JOUR = 24 * HEURE
T0 = 1_780_000_000_000 // JOUR * JOUR


def _panel(prix_par_coin: dict[str, list[float]], *, pas_ms: int = 60_000, stale_ms: int = 120_000) -> PricePanel:
    longueur = len(next(iter(prix_par_coin.values())))
    ts = T0 + np.arange(longueur, dtype=np.int64) * pas_ms
    return PricePanel(ts=ts, px=np.column_stack([np.array(v, dtype=float) for v in prix_par_coin.values()]),
                      coins=tuple(prix_par_coin), provenance="test", stale_ms=stale_ms)


def _funding_mesure_nul(panel: PricePanel) -> dict[str, np.ndarray]:
    """Fixture explicite : zéro est ici une observation de taux, pas une valeur par défaut."""
    return {coin: np.zeros(len(panel.ts), dtype=np.float64) for coin in panel.coins}


def _minutes(heures: int) -> int:
    return heures * 60 + 1


def test_scalar_price_lookup_matches_causal_vector_lookup_at_boundaries():
    panel = _panel({"BTC": [100.0, 101.0, 102.0]}, pas_ms=1_000, stale_ms=1_500)
    for instant in (T0 - 1, T0, T0 + 999, T0 + 1_000, T0 + 2_500, T0 + 2_501):
        vector = float(panel.at(np.asarray([instant], dtype=np.int64), 0)[0])
        scalar = panel.at_one(instant, 0)
        assert scalar == vector or (np.isnan(scalar) and np.isnan(vector))


def _portefeuille(tailles: dict[str, float], nav: float, heures: int, *, pas_ms: int = 300_000):
    return [(T0 + k * pas_ms, nav, dict(tailles)) for k in range(heures * HEURE // pas_ms + 1)]


CONFIG = R.ReplicationConfig()
ECARTS = {"BTC": 1.0, "ETH": 2.0}


def _replay(*args, **kwargs):
    """Les tests de marché synthétique déclarent explicitement une précision de quantité."""
    panel = args[1]
    kwargs.setdefault("sz_decimals_by_coin", {coin: 6 for coin in panel.coins})
    return R.run_replication(*args, **kwargs)


def _decomposer(*args, **kwargs):
    panel = args[1]
    kwargs.setdefault("sz_decimals_by_coin", {coin: 6 for coin in panel.coins})
    return R.decomposer_les_pertes(*args, **kwargs)


def test_prix_immobiles_la_valeur_ne_baisse_que_des_couts_payes():
    """Invariant comptable : sans mouvement de prix, variation du compte = -(frais + écart), au centime."""
    panel = _panel({"BTC": [100.0] * _minutes(60)})
    resultat = _replay(_portefeuille({"BTC": 10.0}, 1_000.0, 60), panel, ECARTS, CONFIG,
                                 funding_rates=_funding_mesure_nul(panel))
    assert resultat["status"] == "OK" and resultat["orders"] == 1                 # une entrée, puis plus rien à faire
    notional_admissible = PAPER_EQUITY_USD / (1.0 + (TAKER_PERP_BPS + 1.0) / 1e4)
    cout = PAPER_EQUITY_USD - notional_admissible
    assert resultat["fees_usd"] == pytest.approx(notional_admissible * TAKER_PERP_BPS / 1e4)
    assert resultat["spread_cost_usd"] == pytest.approx(notional_admissible / 1e4)
    assert resultat["net_total_usd"] == pytest.approx(-cout, abs=2e-8)
    assert resultat["mean_gross_exposure"] == pytest.approx(1.0, abs=0.02)          # jamais de levier
    assert resultat["max_gross_exposure_usd"] <= PAPER_EQUITY_USD
    assert resultat["max_gross_exposure_ratio"] <= 1.0
    # la première journée commence après le délai de réaction : elle est incomplète, donc non comptée
    assert resultat["complete_days"] == 1 and resultat["daily_net_usd"][-1] == pytest.approx(0.0, abs=1e-9)


def test_le_gain_suit_le_leader_moins_les_couts_et_les_frictions_ne_rapportent_jamais():
    hausse = [100.0 * (1.0 + 0.0001 * i) for i in range(_minutes(50))]             # +0,6 % par heure
    panel = _panel({"BTC": hausse})
    portefeuille = _portefeuille({"BTC": 5.0}, 1_000.0, 50)                        # leader exposé à 50 % de son compte
    rates = _funding_mesure_nul(panel)
    decomposition = _decomposer(portefeuille, panel, ECARTS, CONFIG, funding_rates=rates)
    nets = decomposition["net_usd_per_day"]
    assert nets["sans_friction"] > 0
    ordre = ["sans_friction", "avec_delai", "avec_frais_et_ecart", "avec_funding", "complet_ordre_minimal_et_bande"]
    assert all(nets[a] >= nets[b] - 1e-9 for a, b in zip(ordre, ordre[1:], strict=False))        # chaque friction coûte ou ne change rien
    assert decomposition["cost_usd_per_day"]["avec_frais_et_ecart"] > 0
    assert decomposition["full"]["mean_gross_exposure"] < 0.6                       # même levier que le leader, pas plus
    # doubler les frais ne peut jamais augmenter le résultat
    cher = _replay(portefeuille, panel, ECARTS,
                             replace(CONFIG, taker_fee_bps=2 * TAKER_PERP_BPS), funding_rates=rates)
    assert cher["net_total_usd"] < decomposition["full"]["net_total_usd"]


def test_un_portefeuille_trop_morcele_ne_peut_pas_etre_copie_avec_le_capital_du_contrat():
    """50 lignes de 2 % = 7 USD chacune : sous l'ordre minimal de la plateforme. Aucune position, aucun gain inventé."""
    coins = {f"C{i}": [10.0 * (1.0 + 0.0002 * k) for k in range(_minutes(30))] for i in range(50)}
    panel = _panel(coins)
    portefeuille = _portefeuille({c: 2.0 for c in coins}, 1_000.0, 30)             # 50 x 20 USD sur 1 000
    rates = _funding_mesure_nul(panel)
    resultat = _replay(portefeuille, panel, {c: 1.0 for c in coins}, CONFIG, funding_rates=rates)
    assert MIN_ORDER_VALUE_USD == 10.0 and resultat["orders"] == 0
    assert resultat["orders_refused_by_venue_minimum"] > 0 and resultat["net_total_usd"] == 0.0
    # Sans minimum d'ordre, la simulation tente la copie, mais la hausse de marché finit par
    # dépasser le plafond absolu de 100 USD. Ce résultat ne peut pas être publié comme PnL.
    sans = _replay(portefeuille, panel, {c: 1.0 for c in coins},
                             replace(CONFIG, min_order_usd=0.0, band_fraction=0.0), funding_rates=rates)
    assert sans["orders"] >= 50 and sans["mean_gross_exposure"] > 0.8
    assert sans["status"] == "UNMEASURABLE_EXPOSURE_CAP"
    assert sans["net_total_usd"] is None
    assert sans["observed_gross_at_first_exposure_cap_breach_usd"] > PAPER_EQUITY_USD
    assert sans["exposure_cap_first_observed_at_ms"] is not None
    assert sans["max_post_rebalance_gross_exposure_usd"] <= PAPER_EQUITY_USD + 1e-9
    assert sans["max_marked_gross_exposure_before_rebalance_usd"] > PAPER_EQUITY_USD


def test_ecart_inconnu_ou_prix_absent_pas_d_ordre():
    panel = _panel({"BTC": [100.0] * _minutes(30), "ETH": [50.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 5.0, "ETH": 10.0, "SOL": 3.0}, 1_000.0, 30)
    resultat = _replay(portefeuille, panel, {"BTC": 1.0}, CONFIG,
                                 funding_rates=_funding_mesure_nul(panel))  # ETH sans écart mesuré, SOL sans prix
    assert resultat["untradable_coins"] == {"ETH": "ECART_INCONNU", "SOL": "PRIX_INCONNU"}
    # BTC pese 500 sur 1 000 chez le leader : la jambe copiee vaut la MOITIE du capital.
    notionnel_btc = PAPER_EQUITY_USD / 2
    assert resultat["orders"] == 1 and resultat["spread_cost_usd"] == pytest.approx(notionnel_btc * 1.0 / 1e4)


def test_portefeuille_perime_cible_inconnue_on_ne_touche_a_rien():
    panel = _panel({"BTC": [100.0] * _minutes(40)})
    court = _portefeuille({"BTC": 10.0}, 1_000.0, 2)                                # le leader n'est plus observé après 2 h
    rates = _funding_mesure_nul(panel)
    resultat = _replay(court, panel, ECARTS, CONFIG, funding_rates=rates)
    assert resultat["orders"] == 1 and resultat["steps"] <= 3                      # la simulation s'arrête avec la preuve
    # réapparaît à plat 28 h plus tard, puis reste observé : la fermeture suit le délai de réaction
    trou = court + [(T0 + 30 * HEURE - 300_000 + k * 300_000, 1_000.0, {}) for k in range(30)]
    resultat = _replay(trou, panel, ECARTS, CONFIG, funding_rates=rates)
    assert resultat["steps_target_unknown"] >= 25 and resultat["orders"] == 2      # entrée, attente, puis fermeture
    assert resultat["mean_gross_exposure"] > 0.8                                   # la position est TENUE pendant le trou
    # une journée passée à tenir un portefeuille périmé ne mesure pas la stratégie : elle n'est pas comptée
    long_trou = court + [(T0 + 60 * HEURE + k * 300_000, 1_000.0, {}) for k in range(30)]
    panel_long = _panel({"BTC": [100.0] * _minutes(64)})
    rates_long = _funding_mesure_nul(panel_long)
    aveugle = _replay(long_trou, panel_long, ECARTS, CONFIG, funding_rates=rates_long)
    assert aveugle["complete_days"] == 0 and aveugle["days_excluded_leader_unobserved"] >= 1
    assert _replay(long_trou, panel_long, ECARTS,
                             replace(CONFIG, min_target_known_fraction=0.0),
                             funding_rates=rates_long)["complete_days"] >= 1


def test_la_cible_n_utilise_jamais_un_portefeuille_posterieur():
    """Métamorphique : changer le portefeuille du leader après la fin de la fenêtre de prix ne change rien."""
    panel = _panel({"BTC": [100.0 + 0.01 * i for i in range(_minutes(26))]})
    passe = _portefeuille({"BTC": 5.0}, 1_000.0, 26)
    futur = passe + [(T0 + 26 * HEURE + 1, 1_000.0, {"BTC": -50.0})]               # retournement APRÈS la fenêtre
    rates = _funding_mesure_nul(panel)
    assert _replay(passe, panel, ECARTS, CONFIG, funding_rates=rates) == _replay(
        futur, panel, ECARTS, CONFIG, funding_rates=rates)
    # délai de réaction : le leader sort 5 min avant l'heure ; un copieur qui réagit en 10 min ne voit
    # encore que l'ancien portefeuille à l'heure pile et ne sort qu'une heure plus tard
    change = [(T0 + k * 300_000, 1_000.0, {"BTC": 5.0}) for k in range(35)]         # long jusqu'à 2 h 50
    change += [(T0 + k * 300_000, 1_000.0, {}) for k in range(35, 150)]              # à plat à partir de 2 h 55
    communs = {"debut_grille_ms": T0 + HEURE, "funding_rates": _funding_mesure_nul(panel)}
    lent = _replay(change, panel, ECARTS, replace(CONFIG, reaction_ms=600_000), **communs)
    vif = _replay(change, panel, ECARTS, replace(CONFIG, reaction_ms=0), **communs)
    assert lent["steps"] == vif["steps"] and lent["mean_gross_exposure"] > vif["mean_gross_exposure"]


def test_funding_paye_quand_il_est_connu_jamais_suppose_nul_sinon():
    panel = _panel({"BTC": [100.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 5.0}, 1_000.0, 30)  # 50 USD exposés, réserve suffisante pour le funding
    taux = {"BTC": np.full(len(panel.ts), 0.0001)}                                 # 1 bp par heure, payé par le long
    connu = _replay(portefeuille, panel, ECARTS, CONFIG, funding_rates=taux)
    assert connu["funding_coverage"] == pytest.approx(1.0) and connu["funding_usd"] > 0
    assert connu["funding_usd"] == pytest.approx((PAPER_EQUITY_USD / 2) * 0.0001 * (connu["steps"] - 1), rel=0.02)
    inconnu = _replay(portefeuille, panel, ECARTS, CONFIG)
    assert inconnu["funding_usd"] == 0.0 and inconnu["funding_coverage"] == 0.0    # inconnu, signalé, pas compté comme nul
    assert inconnu["status"] == "UNMEASURABLE_FUNDING"
    assert inconnu["net_total_usd"] is None and inconnu["final_equity_usd"] is None
    assert inconnu["net_usd_per_day"] is None
    assert inconnu["daily_net_usd"] == [None] * len(inconnu["days_utc"])
    assert inconnu["partial_net_excluding_unmeasured_funding_usd"] is not None
    assert connu["net_total_usd"] < inconnu["partial_net_excluding_unmeasured_funding_usd"]


@pytest.mark.parametrize("rates", [
    lambda panel: {"BTC": np.full(len(panel.ts), np.inf)},
    lambda panel: {"BTC": np.zeros(1)},
])
def test_funding_non_fini_ou_tronque_invalide_le_pnl_net(rates):
    panel = _panel({"BTC": [100.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 10.0}, 1_000.0, 30)

    resultat = _replay(portefeuille, panel, ECARTS, CONFIG, funding_rates=rates(panel))

    assert resultat["status"] == "UNMEASURABLE_FUNDING"
    assert "FUNDING_UNKNOWN" in resultat["reason_codes"]
    assert resultat["funding_coverage"] < 1.0
    assert resultat["net_total_usd"] is None
    assert resultat["final_equity_usd"] is None


def test_prix_perime_la_journee_n_est_pas_comptee_et_rien_n_est_traite():
    prix = [100.0] * _minutes(74)
    panel = _panel({"BTC": prix})
    ts = panel.ts[(panel.ts < T0 + 30 * HEURE) | (panel.ts > T0 + 33 * HEURE)]      # trou de prix de 3 h le 2e jour
    troue = PricePanel(ts=ts, px=np.full((len(ts), 1), 100.0), coins=("BTC",), provenance="test", stale_ms=120_000)
    portefeuille = _portefeuille({"BTC": 10.0}, 1_000.0, 74)
    resultat = _replay(portefeuille, troue, ECARTS, CONFIG,
                                 funding_rates=_funding_mesure_nul(troue))
    assert resultat["steps_valuation_unknown"] >= 2
    # 2e journée : valorisation inconnue pendant le trou, donc écartée ; seule la 3e (complète) est comptée
    assert resultat["complete_days"] == 1
    assert _replay(portefeuille, panel, ECARTS, CONFIG,
                             funding_rates=_funding_mesure_nul(panel))["complete_days"] == 2


def test_entrees_vides_non_mesurable_et_deterministe():
    panel = _panel({"BTC": [100.0] * _minutes(30)})
    assert R.run_replication([], panel, ECARTS)["status"] == "UNMEASURABLE"
    portefeuille = _portefeuille({"BTC": 10.0}, 1_000.0, 30)
    assert _replay(portefeuille, panel, ECARTS) == _replay(portefeuille, panel, ECARTS)
    assert R.ReplicationConfig().capital_usd == PAPER_EQUITY_USD and R.ReplicationConfig().taker_fee_bps == TAKER_PERP_BPS


def test_replication_refuse_frais_negatifs_et_levier_superieur_au_contrat():
    panel = _panel({"BTC": [100.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 10.0}, 1_000.0, 30)
    frais_invalides = _replay(
        portefeuille, panel, ECARTS, replace(CONFIG, taker_fee_bps=-0.01),
        funding_rates=_funding_mesure_nul(panel),
    )
    levier_interdit = _replay(
        portefeuille, panel, ECARTS, replace(CONFIG, leverage_cap=1.01),
        funding_rates=_funding_mesure_nul(panel),
    )
    assert frais_invalides["status"] == "UNMEASURABLE"
    assert "frais invalide" in frais_invalides["reason"]
    assert levier_interdit["status"] == "UNMEASURABLE"
    assert "levier hors contrat x1" in levier_interdit["reason"]


def test_replication_refuse_un_pnl_si_la_precision_de_taille_est_inconnue():
    panel = _panel({"BTC": [30.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 5.0}, 1_000.0, 30)

    resultat = R.run_replication(
        portefeuille, panel, {"BTC": 0.0},
        replace(CONFIG, min_order_usd=0.0, band_fraction=0.0, taker_fee_bps=0.0,
                apply_spread=False),
        funding_rates=_funding_mesure_nul(panel),
    )

    assert resultat["status"] == "UNMEASURABLE_ORDER_SIZE"
    assert "ORDER_SIZE_PRECISION_UNKNOWN" in resultat["reason_codes"]
    assert resultat["orders"] == 0
    assert resultat["net_usd_per_day"] is None
    assert resultat["net_total_usd"] is None
    assert resultat["daily_net_usd"] == [None] * len(resultat["days_utc"])


@pytest.mark.parametrize("sz_decimals", [True, -1, 7, 1.5, "2"])
def test_replication_refuse_les_metadonnees_de_precision_invalides(sz_decimals):
    panel = _panel({"BTC": [100.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 10.0}, 1_000.0, 30)

    resultat = R.run_replication(
        portefeuille, panel, ECARTS, CONFIG,
        funding_rates=_funding_mesure_nul(panel), sz_decimals_by_coin={"BTC": sz_decimals},
    )

    assert resultat["status"] == "UNMEASURABLE_ORDER_SIZE"
    assert resultat["orders_with_unknown_size_precision"] > 0
    assert resultat["net_total_usd"] is None


def test_replication_arrondit_la_quantite_vers_le_bas_avant_comptabiliser():
    panel = _panel({"BTC": [30.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 5.0}, 300.0, 30)  # cible brute 50 USD, soit 1,666... BTC

    resultat = _replay(
        portefeuille, panel, {"BTC": 0.0},
        replace(CONFIG, min_order_usd=0.0, band_fraction=0.0, taker_fee_bps=0.0,
                apply_spread=False),
        funding_rates=_funding_mesure_nul(panel), sz_decimals_by_coin={"BTC": 1},
    )

    assert resultat["status"] == "OK"
    assert resultat["orders"] == 1
    assert resultat["volume_usd_par_coin"]["BTC"] == pytest.approx(48.0)
    assert resultat["max_post_rebalance_gross_exposure_usd"] == pytest.approx(48.0)


def test_replication_refuse_ordre_dont_la_taille_devient_nulle_apres_arrondi():
    panel = _panel({"BTC": [100.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 10.0}, 10_000.0, 30)  # taille cible 0,1 BTC

    resultat = _replay(
        portefeuille, panel, {"BTC": 0.0},
        replace(CONFIG, min_order_usd=0.0, band_fraction=0.0, taker_fee_bps=0.0,
                apply_spread=False),
        funding_rates=_funding_mesure_nul(panel), sz_decimals_by_coin={"BTC": 0},
    )

    assert resultat["status"] == "OK"
    assert resultat["orders"] == 0
    assert resultat["orders_refused_by_size_precision"] >= 1
    assert resultat["orders_refused_by_size_precision_usd"] >= 10.0


def test_synthese_ignore_une_replique_dont_le_funding_est_inconnu():
    panel = _panel({"BTC": [100.0] * _minutes(30)})
    portefeuille = _portefeuille({"BTC": 10.0}, 1_000.0, 30)
    full = _replay(portefeuille, panel, ECARTS, CONFIG)

    synthese = R.synthese_replication(
        {"leader": {"full": full, "cost_usd_per_day": {}}}, CONFIG, min_days=1,
    )

    assert full["status"] == "UNMEASURABLE_FUNDING"
    assert synthese["status"] == "MORE_DATA"
    assert synthese["leaders_measured"] == 0
    assert synthese["net_usd_per_day"] is None


def test_une_derive_de_prix_au_dessus_du_cap_x1_invalide_la_mesure():
    panel = _panel({"BTC": [100.0, 102.0]}, pas_ms=60_000, stale_ms=60_000)
    portefeuille = [
        (T0, 1_000.0, {"BTC": 10.0}),
        (T0 + 60_000, 1_020.0, {"BTC": 10.0}),
    ]
    config = replace(
        CONFIG, rebalance_ms=60_000, reaction_ms=0, max_snapshot_age_ms=60_000,
        min_order_usd=0.0, band_fraction=0.0, taker_fee_bps=0.0,
        apply_spread=False, apply_funding=False,
    )

    resultat = _replay(portefeuille, panel, ECARTS, config)

    assert resultat["max_marked_gross_exposure_before_rebalance_usd"] == pytest.approx(102.0)
    assert resultat["max_post_rebalance_gross_exposure_usd"] <= PAPER_EQUITY_USD
    assert resultat["status"] == "UNMEASURABLE_EXPOSURE_CAP"
    assert "GROSS_EXPOSURE_CAP_BREACH" in resultat["reason_codes"]
    assert resultat["observed_gross_at_first_exposure_cap_breach_usd"] == pytest.approx(102.0)
    assert resultat["exposure_cap_first_observed_at_ms"] == T0 + 60_000
    assert resultat["net_total_usd"] is None
    assert resultat["net_usd_per_day"] is None


def test_un_depassement_entre_reequilibrages_est_detecte_meme_si_le_prix_revient():
    panel = _panel({"BTC": [100.0, 105.0, 100.0]}, pas_ms=60_000, stale_ms=120_000)
    portefeuille = [
        (T0, 1_000.0, {"BTC": 10.0}),
        (T0 + 120_000, 1_000.0, {"BTC": 10.0}),
    ]
    config = replace(
        CONFIG, rebalance_ms=120_000, reaction_ms=0, max_snapshot_age_ms=120_000,
        min_order_usd=0.0, band_fraction=0.0, taker_fee_bps=0.0,
        apply_spread=False, apply_funding=False,
    )

    resultat = _replay(portefeuille, panel, ECARTS, config)

    assert resultat["max_marked_gross_exposure_before_rebalance_usd"] == pytest.approx(105.0)
    assert resultat["max_post_rebalance_gross_exposure_usd"] == pytest.approx(100.0)
    assert resultat["status"] == "UNMEASURABLE_EXPOSURE_CAP"
    assert "GROSS_EXPOSURE_CAP_BREACH" in resultat["reason_codes"]
    assert resultat["exposure_cap_first_observed_at_ms"] == T0 + 60_000
    assert resultat["observed_equity_at_first_exposure_cap_breach_usd"] == pytest.approx(105.0)
    assert resultat["net_total_usd"] is None


def test_equity_nulle_ne_produit_pas_de_ratio_infini_non_json():
    panel = _panel({"BTC": [100.0, 200.0]}, pas_ms=60_000, stale_ms=60_000)
    portefeuille = [
        (T0, 1_000.0, {"BTC": -10.0}),
        (T0 + 60_000, 1_000.0, {"BTC": -10.0}),
    ]
    config = replace(
        CONFIG, rebalance_ms=60_000, reaction_ms=0, max_snapshot_age_ms=60_000,
        min_order_usd=0.0, band_fraction=0.0, taker_fee_bps=0.0,
        apply_spread=False, apply_funding=False,
    )

    resultat = _replay(portefeuille, panel, ECARTS, config)

    assert resultat["status"] == "UNMEASURABLE_EXPOSURE_CAP"
    assert "EQUITY_NON_POSITIVE" in resultat["reason_codes"]
    assert resultat["max_gross_exposure_ratio"] is None
    assert resultat["net_total_usd"] is None
    json.dumps(resultat, allow_nan=False)


def test_les_frais_du_dernier_ordre_sont_inclus_dans_equity_finale():
    panel = _panel({"BTC": [100.0, 100.0, 100.0]}, pas_ms=60_000, stale_ms=60_000)
    portefeuille = [
        (T0, 1_000.0, {}),
        (T0 + 120_000, 1_000.0, {"BTC": 5.0}),
    ]
    config = replace(
        CONFIG, rebalance_ms=60_000, reaction_ms=0, max_snapshot_age_ms=60_000,
        min_order_usd=0.0, band_fraction=0.0, apply_spread=False, apply_funding=False,
    )

    resultat = _replay(portefeuille, panel, ECARTS, config)

    assert resultat["orders"] == 1
    assert resultat["fees_usd"] > 0.0
    assert resultat["final_equity_usd"] == pytest.approx(PAPER_EQUITY_USD - resultat["fees_usd"])


# ------------------------------------------------------------------ portefeuille entier : un état par dex

def _snap(compte, t, positions, nav, dex=None):
    ligne = {"vault": compte, "ts_ms": int(t), "nav_usd": nav,
             "positions": [{"coin": c, "szi": s} for c, s in positions.items()]}
    if dex:
        ligne["dex"] = dex
    return ligne


def test_le_portefeuille_entier_reunit_le_dex_principal_et_les_dex_hip3():
    minute = 60_000
    snaps = [
        _snap("0xA", T0, {"BTC": 1.0}, 1_000.0),                              # avant tout suivi du dex xyz
        _snap("0xA", T0 + 5 * minute, {"BTC": 1.0}, 1_000.0),
        _snap("0xA", T0 + 6 * minute, {"xyz:XYZ100": -3.0}, 400.0, dex="xyz"),
        _snap("0xA", T0 + 10 * minute, {"BTC": 2.0}, 1_100.0),
        _snap("0xA", T0 + 11 * minute, {"xyz:XYZ100": -3.0}, 410.0, dex="xyz"),
        _snap("0xA", T0 + 40 * minute, {"BTC": 2.0}, 1_100.0),                # le dex xyz est muet depuis 29 min
        _snap("0xB", T0, {"ETH": 5.0}, 500.0),                                # compte suivi sur le seul dex principal
        _snap("0xC", T0, {"xyz:NVDA": 1.0}, 50.0, dex="xyz"),                 # dex principal jamais observé
        {"vault": "0xA", "ts_ms": T0 + 12 * minute, "positions": [{"coin": "BTC", "szi": "abc"}]},
    ]
    portefeuilles, rejets = R.portefeuilles_depuis_instantanes(snaps)
    assert set(portefeuilles) == {"0xa", "0xb"}
    a = {t - T0: (nav, tailles) for t, nav, tailles in portefeuilles["0xa"]}
    assert a[0] == (1_000.0, {"BTC": 1.0}) and a[5 * minute] == (1_000.0, {"BTC": 1.0})        # ancien régime
    assert a[6 * minute] == (1_400.0, {"BTC": 1.0, "xyz:XYZ100": -3.0})                       # réunion, valeurs sommées
    assert a[10 * minute] == (1_500.0, {"BTC": 2.0, "xyz:XYZ100": -3.0})
    assert a[11 * minute] == (1_510.0, {"BTC": 2.0, "xyz:XYZ100": -3.0})
    assert 40 * minute not in a                                  # incomplet : jamais complété par un état périmé
    assert rejets == {"position_illisible": 1, "portefeuille_incomplet_dex_muet": 1, "compte_sans_dex_principal": 1}
    assert portefeuilles["0xb"] == [(T0, 500.0, {"ETH": 5.0})]
    # l'ordre d'arrivée des instantanés ne change rien
    assert R.portefeuilles_depuis_instantanes(list(reversed(snaps)))[0] == portefeuilles


def test_un_dex_qui_entre_dans_le_suivi_ne_fabrique_aucune_ouverture():
    """Les positions HIP-3 révélées au premier relevé du dex existaient déjà : aucun événement n'en sort."""
    from hl_observer.backtesting import copy_vault_copiability as cop

    minute = 60_000
    snaps = [
        _snap("0xA", T0, {"BTC": 1.0}, 1_000.0),
        _snap("0xA", T0 + 5 * minute, {"BTC": 2.0}, 1_000.0),                     # vraie décision : +1 BTC
        _snap("0xA", T0 + 6 * minute, {"xyz:XYZ100": -3.0}, 400.0, dex="xyz"),    # le dex xyz entre dans le suivi
        _snap("0xA", T0 + 10 * minute, {"BTC": 2.0}, 1_000.0),
        _snap("0xA", T0 + 11 * minute, {"xyz:XYZ100": -5.0}, 400.0, dex="xyz"),   # vraie décision : -2 XYZ100
    ]
    complets, _ = R.instantanes_complets(snaps)
    assert [(x["ts_ms"] - T0) // minute for x in complets] == [0, 5, 6, 10, 11]
    assert [x["perimetre_change"] for x in complets] == [False, False, True, False, False]
    evenements, _vus, rejets = cop.position_events_from_snapshots(complets)
    decisions = [(row.coin, int((row.time - T0) // minute), row.start_pos, row.after) for row in evenements.itertuples()]
    assert decisions == [("BTC", 0, 0.0, 1.0), ("BTC", 5, 1.0, 2.0), ("xyz:XYZ100", 11, -3.0, -5.0)]
    assert rejets["perimetre_change_sans_evenement"] == 1
    # sans la marque (ancien comportement), la position révélée aurait été prise pour une ouverture
    naifs = [{**x, "perimetre_change": False} for x in complets]
    assert len(cop.position_events_from_snapshots(naifs)[0]) == 4
    # un compte suivi sur le seul dex principal n'a aucun changement de périmètre
    seuls, _ = R.instantanes_complets([_snap("0xB", T0, {"ETH": 1.0}, 10.0), _snap("0xB", T0 + minute, {}, 10.0)])
    assert [x["perimetre_change"] for x in seuls] == [False, False]


def test_la_fusion_des_portefeuilles_lit_le_flux_sans_le_garder_en_memoire():
    """9/12/2026 : un lot récent du coffre porte plus de 100 000 instantanés ; garder le flux en liste avant de le lire
    doublait la mémoire de l'étude. Chaque instantané lu doit être libéré dès qu'il a été converti."""
    import weakref

    class Instantane(dict):                     # un dict ordinaire n'accepte pas de référence faible
        pass

    minute = 60_000
    lus: list[weakref.ref] = []
    encore_vivants: list[int] = []

    def releves(k):
        yield _snap("0xA", T0 + k * minute, {"BTC": float(k)}, 1_000.0)
        if k in (20, 30):                       # le dex xyz entre dans le suivi à la minute 20, reste frais ensuite
            yield _snap("0xA", T0 + k * minute, {"xyz:XYZ100": 1.0}, 50.0, dex="xyz")

    def flux():
        for k in range(40):
            for brut in releves(k):
                snap = Instantane(brut)
                lus.append(weakref.ref(snap))
                yield snap
                del snap
                # l'instantané en cours peut encore être tenu par la boucle qui le lit ; aucun des précédents ne doit l'être
                encore_vivants.append(sum(1 for ref in lus[:-1] if ref() is not None))

    complets, _ = R.instantanes_complets(flux())
    assert len(complets) == 40 and [x["perimetre_change"] for x in complets].count(True) == 1
    assert max(encore_vivants) == 0


def _leader_synthetique(statut: str, net_par_jour: float | None, jours: int = 25) -> dict:
    """Un résultat de leader réduit à ce que lit ``synthese_replication``."""
    jours_utc = list(range(20_000, 20_000 + jours)) if statut == "OK" else []
    return {"full": {"status": statut, "complete_days": len(jours_utc), "days_utc": jours_utc,
                     "daily_net_usd": [net_par_jour] * len(jours_utc), "funding_coverage": 1.0},
            "cost_usd_per_day": {}}


def test_un_intervalle_nul_n_est_pas_entierement_negatif():
    """10/12/2026 : 178 leaders, 0 ordre ; les 2 seuls « mesurés » n'avaient rien à copier (net 0 chaque jour).
    L'intervalle [0 ; 0] avait rendu REJECTED (« négatif sur toute la plage ») : la règle écrite dit « entièrement
    négatif », et le plan traduit REJECTED par « abandonner ». Zéro n'est pas une perte."""
    synthese = R.synthese_replication({"a": _leader_synthetique("OK", 0.0), "b": _leader_synthetique("OK", 0.0)}, CONFIG)

    assert synthese["interval_95"] == (0.0, 0.0)
    assert synthese["status"] != "REJECTED"


def test_des_leaders_sans_precision_de_taille_certifiee_rendent_la_synthese_non_mesurable():
    """10/12/2026 : sans ``szDecimals`` certifiés, chaque ordre est refusé (prudence voulue du simulateur) et seuls
    restent « mesurés » les leaders qui n'ont jamais rien échangé : un échantillon biaisé ne rend aucun verdict."""
    par_leader = {"perdant": _leader_synthetique("OK", -1.0),
                  **{f"x{k}": _leader_synthetique("UNMEASURABLE_ORDER_SIZE", None) for k in range(3)}}

    synthese = R.synthese_replication(par_leader, CONFIG)

    assert synthese["status"] == "UNMEASURABLE"
    assert "szDecimals" in synthese["reason"] and "3" in synthese["reason"]
    assert synthese["leaders_par_statut"] == {"OK": 1, "UNMEASURABLE_ORDER_SIZE": 3}


def test_un_leader_perdant_chaque_jour_reste_rejete():
    synthese = R.synthese_replication({"perdant": _leader_synthetique("OK", -1.0)}, CONFIG)

    assert synthese["status"] == "REJECTED"
    assert synthese["leaders_par_statut"] == {"OK": 1}


@pytest.mark.parametrize("ecarte", ["UNMEASURABLE_EXPOSURE_CAP", "UNMEASURABLE_EQUITY_NON_POSITIVE"])
def test_un_leader_ecarte_selon_sa_trajectoire_rend_la_synthese_non_mesurable(ecarte):
    """10/12/2026 (règle fixée AVANT de voir le résultat complet) : un leader écarté parce que SA trajectoire a franchi
    le plafond x1 entre deux réalignements, ou ruiné le compte, est écarté selon son résultat. Le retirer en silence
    laisse un échantillon de survivants (vérification réelle : les 2 leaders les plus actifs sur 5 étaient écartés) :
    aucun verdict, ni PROMISING ni REJECTED, ne sort d'un tel échantillon."""
    par_leader = {"gagnant": _leader_synthetique("OK", 2.0), "perdant": _leader_synthetique("OK", -1.0),
                  **{f"x{k}": _leader_synthetique(ecarte, None) for k in range(2)}}

    synthese = R.synthese_replication(par_leader, CONFIG)

    assert synthese["status"] == "UNMEASURABLE"
    assert "survivant" in synthese["reason"] and "2" in synthese["reason"]
    assert synthese["leaders_par_statut"] == {"OK": 2, ecarte: 2}


@pytest.mark.parametrize("trou", ["UNMEASURABLE_EXPOSURE_MARK", "UNMEASURABLE_FUNDING"])
def test_un_trou_de_donnees_independant_du_resultat_ne_bloque_pas_le_verdict(trou):
    """Un prix ou un funding inconnu est un trou de DONNÉES, pas une conséquence du résultat : la règle d'avant reste."""
    par_leader = {"perdant": _leader_synthetique("OK", -1.0), "x": _leader_synthetique(trou, None)}

    assert R.synthese_replication(par_leader, CONFIG)["status"] == "REJECTED"
