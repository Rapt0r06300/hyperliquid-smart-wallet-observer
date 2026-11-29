"""Un épisode qui dure ne compte qu'une fois, par coin."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_liquidations as L  # noqa: E402


def test_seul_le_premier_instant_d_un_episode_est_garde_par_coin():
    t = np.array([0, 1_000, 200_000, 499_999, 900_000, 500, 1_300_000])
    coins = np.array(["A", "A", "A", "A", "A", "B", "A"])
    garde = L.premiers_d_episode(t, coins, 300_000)
    #  A : 0 gardé ; 1 000, 200 000 et 499 999 prolongent l'épisode (chacun à moins de 5 min du précédent) ; 900 000 et 1 300 000 repartent
    assert garde.tolist() == [True, False, False, False, True, True, True]
    p = np.random.default_rng(1).permutation(t.size)
    assert L.premiers_d_episode(t[p], coins[p], 300_000).tolist() == garde[p].tolist()


def test_le_fade_aux_prix_reels_paie_l_ecart_du_carnet_deux_fois_et_les_frais():
    secondes = np.arange(0, 200)
    bid = np.where(secondes < 50, 99.0, 100.0)                       # le prix remonte de 1 % à la seconde 50
    ask = bid + 0.2                                                  # 20 bps d'écart entre acheteur et vendeur
    r = L.fade_aux_prix_reels(np.array([1.0, -1.0, 1.0]), np.array([40, 40, 199]), secondes, bid, ask, tenue_s=30, latence_s=2)
    np.testing.assert_allclose(r["net"][0], (100.0 / 99.2 - 1.0) * 1e4 - 9.0)       # acheté au vendeur (99,2), revendu à l'acheteur (100)
    np.testing.assert_allclose(r["net"][1], (99.0 / 100.2 - 1.0) * 1e4 - 9.0)       # vendu à l'acheteur (99), racheté au vendeur (100,2)
    assert r["milieu"][0] > r["net"][0] + 9.0                                       # le milieu flatte : il ignore l'écart du carnet
    assert np.isnan(r["net"][2])                                                    # dernière cotation vieille de 32 s à la sortie : inconnue
