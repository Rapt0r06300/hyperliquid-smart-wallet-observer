"""Réplication lente CONFORME x1 : marge sous le plafond + garde entre deux réalignements (10/12/2026, pré-enregistrée).

Mesuré le 10/12/2026 : la réplication visait EXACTEMENT 100 % du plafond x1 ; tout mouvement favorable entre deux
réalignements le franchissait (89 leaders sur 178 non mesurables). Règles fixées avant toute mesure
(docs/audit/AVANCEMENT_OBJECTIF.md, 10/12 11:22) : cible = (1 - marge) du plafond ; entre deux réalignements, dès que
l'exposition brute dépasse ``seuil_garde`` de l'exposition permise à un instant de prix observé, chaque ligne est
réduite proportionnellement vers la cible (preneur, taille arrondie vers le bas ; une réduction sous l'ordre minimal
ferme la ligne). Durci le 10/12 à 11:39, AVANT toute mesure de la version conforme : l'ordre est servi à l'instant observé
SUIVANT, jamais au prix qui l'a déclenché (vendre au sommet d'une minute, sans délai, serait un gain artificiel).
Le contrôle x1 n'est PAS affaibli : un saut au-delà du plafond reste compté."""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tests"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import test_replication_examen_en_bloc as MONDES  # noqa: E402

from hl_observer.backtesting import copy_vault_replication_paper as R  # noqa: E402
from hl_observer.backtesting.copy_vault_copiability_entrees import PricePanel  # noqa: E402

H = 3_600_000
DEBUT = 1_794_000_000_000 - 1_794_000_000_000 % H + H        # une heure pleine
GARDE = R.ReplicationConfig(marge_plafond=0.10, seuil_garde=0.95)


def _btc(trajectoire: list[tuple[int, float]], heures: int = 3) -> PricePanel:
    """BTC coté chaque minute ; ``trajectoire`` : (minute à partir de laquelle, prix)."""
    ts = DEBUT + np.arange(0, heures * 60 + 1, dtype=np.int64) * 60_000
    px = np.empty(len(ts))
    for i in range(len(ts)):
        px[i] = [p for minute, p in trajectoire if minute <= i][-1]
    return PricePanel(ts=ts, px=px.reshape(-1, 1), coins=("BTC",), provenance="TEST", stale_ms=120_000)


def _leader_tout_btc(heures: int = 3) -> list:
    """Un leader qui tient 1 BTC pour 100 USD de valeur, observé chaque minute."""
    return [(DEBUT - 120_000 + i * 60_000, 100.0, {"BTC": 1.0}) for i in range(heures * 60 + 3)]


def _rejouer(panel: PricePanel, config: R.ReplicationConfig) -> dict:
    return R.run_replication(_leader_tout_btc(), panel, {"BTC": 1.0}, config, funding_rates={"BTC": np.zeros(len(panel.ts))},
                             sz_decimals_by_coin={"BTC": 4})


def test_par_defaut_ni_marge_ni_garde():
    config = R.ReplicationConfig()
    assert config.marge_plafond == 0.0 and config.seuil_garde is None


def test_la_cible_laisse_la_marge_sous_le_plafond():
    resultat = _rejouer(_btc([(0, 100.0)]), GARDE)
    assert resultat["max_post_rebalance_gross_exposure_usd"] <= 0.90 * 100.0 + 1e-9
    assert resultat["max_post_rebalance_gross_exposure_usd"] > 0.85 * 100.0


def test_une_hausse_qui_approche_le_plafond_declenche_la_garde():
    # 90 USD de BTC à 100 ; à la minute 70 le prix passe à 106 : 95,4 USD > 95 % de 100 USD permis -> réduction ;
    # la réduction vers 90 USD (≈ 5,4 USD) est sous l'ordre minimal (10 USD) : la ligne est fermée entière.
    panel = _btc([(0, 100.0), (70, 106.0)])
    sans = _rejouer(panel, R.ReplicationConfig(marge_plafond=0.10))
    avec = _rejouer(panel, GARDE)
    assert sans["orders_guard"] == 0 and avec["orders_guard"] == 1
    assert avec["volume_usd_par_coin"]["BTC"] > sans["volume_usd_par_coin"]["BTC"] + 90.0   # 95,4 USD vendus
    assert "GROSS_EXPOSURE_CAP_BREACH" not in avec["reason_codes"]


def test_un_saut_au_dela_du_plafond_reste_un_depassement():
    # de 100 à 112 d'un coup : 100,8 USD > 100 USD permis AVANT toute réaction possible -> le contrôle x1 le compte
    avec = _rejouer(_btc([(0, 100.0), (70, 112.0)]), GARDE)
    assert "GROSS_EXPOSURE_CAP_BREACH" in avec["reason_codes"]
    assert avec["orders_guard"] == 1


def test_la_garde_retire_les_depassements_des_mondes_tires_au_hasard():
    avant = apres = garde = 0
    for graine in range(16):
        panel, portefeuille, spreads, funding, precision = MONDES._monde(graine)
        for config, compte in ((R.ReplicationConfig(), "avant"), (GARDE, "apres")):
            resultat = R.run_replication(portefeuille, panel, spreads, config, funding_rates=funding,
                                         sz_decimals_by_coin=precision)
            depasse = "GROSS_EXPOSURE_CAP_BREACH" in resultat["reason_codes"]
            if compte == "avant":
                avant += depasse
            else:
                apres += depasse
                garde += resultat["orders_guard"]
                assert resultat["max_post_rebalance_gross_exposure_usd"] <= 0.90 * config.capital_usd + 1e-9
    assert avant >= 4 and apres < avant / 2 and garde > 0


def test_reglages_de_garde_invalides_refuses():
    panel = _btc([(0, 100.0)])
    for config in (replace(GARDE, marge_plafond=1.0), replace(GARDE, marge_plafond=-0.1),
                   replace(GARDE, seuil_garde=0.0), replace(GARDE, seuil_garde=1.5)):
        assert _rejouer(panel, config)["status"] == "UNMEASURABLE"


def test_la_garde_est_servie_a_l_instant_suivant_pas_au_sommet_qui_la_declenche():
    # Pic d'UNE minute : 106 à la minute 70, retour à 100 à la minute 71. Vendre au prix qui déclenche (106) serait
    # vendre au sommet sans délai ; la garde est servie à l'instant observé SUIVANT (100), comme un vrai ordre.
    resultat = _rejouer(_btc([(0, 100.0), (70, 106.0), (71, 100.0)]), GARDE)
    assert resultat["orders_guard"] == 1
    # vendu à 106 : le compte finirait vers 105,3 USD (gain du pic) ; servi à 100 : rien gagné, les frais en moins
    assert 99.5 < resultat["final_equity_usd"] < 100.0


def test_un_ordre_de_garde_en_attente_est_abandonne_au_realignement():
    # Déclenchée à la dernière minute avant le réalignement : pas d'instant observé avant lui, le réalignement décide.
    resultat = _rejouer(_btc([(0, 100.0), (119, 106.0), (120, 100.0)]), GARDE)
    assert resultat["orders_guard"] == 0
