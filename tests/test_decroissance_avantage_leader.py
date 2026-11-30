"""Décroissance de l'avantage du leader : entrée du copieur après l'instant connu, jamais avant."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import decroissance_avantage_leader as D  # noqa: E402


def test_le_copieur_entre_a_la_premiere_cloture_apres_l_instant_connu():
    pas = D.PAS_MS
    clotures = np.arange(1, 101, dtype=np.int64) * pas                    # clôtures à 5, 10, 15... minutes
    prix = 100.0 + np.arange(100, dtype=float)                            # +1 par bougie
    t_connu = np.array([3 * pas + 1, 3 * pas, 99 * pas + 1, 200 * pas], dtype=np.int64)
    # 30/11 : le 5e argument est l'INSTANT du dernier fill du leader (ici la 1re cloture, prix 100), plus un prix
    m = D.marquer(clotures, prix, t_connu, np.array([1.0, -1.0, 1.0, 1.0]), np.full(4, pas, dtype=np.int64))
    # décision connue juste après la 3e clôture : entrée à la 4e (prix 103), jamais à la 3e
    np.testing.assert_allclose(m["avant_entree"][0], (103.0 / 100.0 - 1.0) * 1e4)
    np.testing.assert_allclose(m["apres_5"][0], (104.0 / 103.0 - 1.0) * 1e4)
    np.testing.assert_allclose(m["apres_60"][0], (115.0 / 103.0 - 1.0) * 1e4)
    # connue pile à une clôture : cette clôture est utilisable ; sens vendeur : le signe s'inverse
    np.testing.assert_allclose(m["apres_15"][1], -(105.0 / 102.0 - 1.0) * 1e4)
    assert np.isfinite(m["avant_entree"][2]) and np.isnan(m["apres_5"][2])      # plus de bougie à l'horizon : inconnu
    assert np.isnan(m["avant_entree"][3]) and np.isnan(m["apres_240"][3])       # hors couverture


def test_un_trou_de_bougies_rend_la_decision_inconnue():
    pas = D.PAS_MS
    clotures = np.array([1, 2, 3, 10, 11, 12], dtype=np.int64) * pas      # trou entre la 3e et la 10e
    prix = np.array([100.0, 101.0, 102.0, 110.0, 111.0, 112.0])
    m = D.marquer(clotures, prix, np.array([3 * pas + 1], dtype=np.int64), np.array([1.0]), np.array([pas], dtype=np.int64))
    assert np.isnan(m["avant_entree"][0])                                 # la bougie suivante manque : pas de prix inventé


def test_la_statistique_se_fait_par_jour():
    valeurs = np.concatenate([np.full(1000, 10.0), np.full(10, -10.0), np.full(10, -10.0), np.full(10, -10.0)])
    jours = np.concatenate([np.full(1000, 1), np.full(10, 2), np.full(10, 3), np.full(10, 4)])
    s = D.par_jour(valeurs, jours)
    assert s["jours"] == 4 and s["moyenne_bps"] == -5.0                   # un jour très chargé ne pèse qu'un jour
