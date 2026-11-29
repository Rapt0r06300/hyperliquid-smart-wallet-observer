"""TWAP annoncés : dérive pendant, retour après, et ce que gagne celui qui leur fait face."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import twap_annonces as W  # noqa: E402

PAS = W.D.PAS_MS


def test_un_twap_acheteur_qui_pousse_le_prix_puis_le_laisse_revenir():
    clot = np.arange(1, 201, dtype=np.int64) * PAS
    prix = np.full(200, 100.0)
    prix[20:32] = np.linspace(100.0, 101.0, 12)             # le prix monte de 1 % pendant le TWAP (barres 20 à 31)
    prix[32:44] = np.linspace(101.0, 100.2, 12)             # puis revient en une heure
    prix[44:] = 100.2
    debut, fin = np.array([21 * PAS], dtype=np.int64), np.array([32 * PAS], dtype=np.int64)
    m = W.mesurer_twap(clot, prix, debut, fin, np.array([1.0]))
    assert abs(m["avant_15"][0]) < 1.0                                       # rien avant
    assert 80 < m["pendant"][0] < 101                                        # dérive dans son sens
    assert m["apres_60"][0] < -60                                            # retour après la fin
    assert m["faire_face_60"][0] > 20                                        # vendu au prix moyen, racheté plus bas
    v = W.mesurer_twap(clot, prix, debut, fin, np.array([-1.0]))             # même chemin, TWAP vendeur : tout s'inverse
    np.testing.assert_allclose(v["pendant"], -m["pendant"])
    hors = W.mesurer_twap(clot, prix, np.array([500 * PAS], dtype=np.int64), np.array([520 * PAS], dtype=np.int64), np.array([1.0]))
    assert np.isnan(hors["pendant"][0])                                      # hors bougies : inconnu, jamais inventé


def test_une_adresse_tres_active_ne_pese_pas_plus_qu_une_autre():
    valeurs = np.concatenate([np.full(900, 10.0), np.full(30, -10.0)])
    adresses = np.array(["bavard"] * 900 + ["discret"] * 30)
    jours = np.concatenate([np.repeat(np.arange(30), 30), np.arange(30)])
    s = W.par_adresse_et_jour(valeurs, adresses, jours)
    assert s["adresses"] == 2 and s["jours"] == 30 and s["moyenne_bps"] == 0.0   # moyenne par adresse d'abord
    assert W.par_adresse_et_jour(valeurs[:10], adresses[:10], jours[:10]) == {"twap": 10}
