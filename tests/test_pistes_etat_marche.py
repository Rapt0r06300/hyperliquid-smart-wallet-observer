"""Prime extrême : on traite vers l'oracle aux prix exécutables ; un épisode ne compte qu'une fois ; rien du futur."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_etat_marche as E  # noqa: E402


def test_le_retour_vers_l_oracle_se_paie_aux_prix_executables_et_un_episode_ne_compte_qu_une_fois():
    n = 80
    prime = np.zeros((n, 2))
    prime[20:25, 0] = -60.0                                          # cinq relevés d'affilée : UN épisode, prime négative -> achat
    prime[50, 1] = 30.0                                              # prime positive -> vente
    bid = np.column_stack([np.linspace(100.0, 108.0, n), np.full(n, 50.0)])
    ask = bid * 1.001                                                # 10 bps d'écart entre les deux prix d'impact
    funding = np.full((n, 2), 0.0001)                                # 1 bp par heure
    ev = E.retours_vers_l_oracle(prime, bid, ask, funding, 20.0, tenue=12)
    assert [(c, p, s) for c, p, s in zip(ev["coin"], ev["periode"], ev["sens"])] == [(0, 20, 1.0), (1, 50, -1.0)]
    brut = (bid[32, 0] / ask[20, 0] - 1.0) * 1e4                     # acheté au prix vendeur, revendu au prix acheteur
    np.testing.assert_allclose(ev["brut"][0], brut)
    np.testing.assert_allclose(ev["net"][0], brut - 9.0 - 1.0)       # frais, et l'acheteur PAIE 1 bp de funding sur une heure
    np.testing.assert_allclose(ev["brut"][1], -(ask[62, 1] / bid[50, 1] - 1.0) * 1e4)   # vendeur : il paie l'écart au rachat
    np.testing.assert_allclose(ev["net"][1], ev["brut"][1] - 9.0 + 1.0)                 # ... et ENCAISSE le funding positif
    assert E.retours_vers_l_oracle(prime, bid, ask, funding, 100.0, tenue=12)["net"].size == 0
    placebo = E.retours_vers_l_oracle(prime, bid, ask, funding, 20.0, tenue=12, decalage=-10)
    assert placebo["periode"].tolist() == [10, 40] and placebo["sens"].tolist() == [1.0, -1.0]


def test_la_variation_passee_est_inconnue_hors_bornes_ou_pour_un_coin_absent():
    serie = np.array([[10.0, 1.0], [11.0, np.nan], [12.1, 3.0]])
    v = E.variation_passee(serie, np.array([2, 1, 0, 2, 5, 2]), np.array([0, 0, 0, 1, 0, -1]), 1)
    np.testing.assert_allclose(v[:2], [0.1, 0.1])
    assert np.isnan(v[2:]).all()                                     # pas de passé, valeur manquante, hors grille, coin absent
