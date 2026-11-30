"""Variantes de choix des leaders : chaque note choisit bien ce qu'elle dit, sans regarder l'avenir."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import leaders_variantes as L  # noqa: E402


def test_un_vrai_bon_leader_est_trouve_et_le_futur_n_influence_pas_le_choix():
    rng = np.random.default_rng(3)
    net = rng.normal(0, 0.01, (40, 300))
    net[7] += 0.004                                                     # un leader réellement bon, tout le temps
    s = L.marche_avant(net, "base")
    assert np.nanmean(s["meilleurs"]) > np.nanmean(s["tous"])
    futur_change = net.copy()
    futur_change[:, 200:] = rng.normal(0, 0.01, (40, 100))              # changer l'avenir ne change pas les choix passés
    a, b = L.marche_avant(net, "calmar"), L.marche_avant(futur_change, "calmar")
    assert np.allclose(a["meilleurs"][:180], b["meilleurs"][:180], equal_nan=True)


def test_regularite_style_et_decorrelation():
    passe = np.array([[0.01, 0.01, 0.01, -0.02], [0.05, -0.01, -0.01, -0.01]])
    assert L._regularite(passe, np.array([0, 1]), np.array([4, 4])).tolist() == [0.75, 0.25]
    jours = np.array([0, 10, 70, 80])
    actifs = [(jours, np.array([1, 2, 1, 2])), (jours, np.array([1, 2, 5, 6]))]
    rec = L.recouvrement_de_style(actifs, d0=90)
    assert rec[0] == 1.0 and rec[1] == 0.0                              # le second a changé de coins
    x = np.random.default_rng(1).normal(0, 1, (3, 50))
    passe = np.vstack([x[0], x[0] * 2 + 0.01, x[2]])                    # 0 et 1 sont le même leader
    assert L.decorreles(np.array([0, 1, 2]), passe, k=2) == [0, 2]


def test_a_note_egale_le_choix_suit_la_moyenne_brute_et_plus_l_ordre_du_fichier():
    import replication_quotidienne as R

    rng = np.random.default_rng(11)
    net = rng.normal(0, 0.02, (40, 200))                                 # aucune habileté : tau estimé nul, notes égales
    inverse = net[::-1].copy()                                           # mêmes leaders, ordre du fichier inversé
    for f in (lambda x: R.marche_avant(x)["meilleurs"], lambda x: L.marche_avant(x, "base")["meilleurs"]):
        assert np.allclose(f(net), f(inverse), equal_nan=True)          # le choix ne dépend plus de l'ordre du fichier
