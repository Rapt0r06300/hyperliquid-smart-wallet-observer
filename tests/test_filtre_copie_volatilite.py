"""Filtre de la copie par la volatilité : rang de la veille, comparaison par jour."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import filtre_copie_volatilite as V  # noqa: E402


def test_les_centiles_ne_classent_que_les_coins_de_l_univers():
    score = np.tile(np.arange(12, dtype=float), (2, 1))
    eligible = np.ones((2, 12), dtype=bool)
    eligible[0, 11] = False
    eligible[1, :5] = False                                   # moins de 10 coins ce jour-là : aucun rang
    c = V.centiles(score, eligible)
    np.testing.assert_allclose(c[0, :11], np.arange(11) / 10)
    assert np.isnan(c[0, 11]) and np.isnan(c[1]).all()


def test_la_comparaison_pese_chaque_jour_une_fois_et_retrouve_un_ecart_plante():
    rng = np.random.default_rng(5)
    n_jours, par_jour = 40, 60
    jours = np.repeat(np.arange(n_jours), par_jour)
    aligne = rng.random(jours.size) < 0.5
    net = rng.normal(0.0, 30.0, jours.size) + np.where(aligne, 20.0, 0.0)
    s = V.comparer(net, aligne, np.ones(jours.size, dtype=bool), jours)
    assert s["jours"] == n_jours and 12 < s["ecart_bps"] < 28 and s["t_ecart"] > 5
    nul = V.comparer(rng.normal(0.0, 30.0, jours.size), aligne, np.ones(jours.size, dtype=bool), jours)
    assert abs(nul["t_ecart"]) < 3
    peu = V.comparer(net[:200], aligne[:200], np.ones(200, dtype=bool), jours[:200])
    assert peu["jours"] < 10 and "t_ecart" not in peu           # trop peu de jours : aucun chiffre
