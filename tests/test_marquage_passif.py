"""Marquage passif : le vendeur passif gagne si le prix baisse ensuite, l'acheteur passif s'il monte ; pondéré en dollars."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import marquage_passif as P  # noqa: E402


def test_le_marquage_d_une_minute_pese_chaque_cote_par_ses_dollars():
    # minute 0 : des acheteurs agressifs paient 100,10 (1 001 USD) ; des vendeurs agressifs reçoivent 99,90 (2 997 USD)
    achat_usd, achat_qte = np.array([1001.0, 500.0, 0.0]), np.array([10.0, 5.0, 0.0])
    vente_usd, vente_qte = np.array([2997.0, 0.0, 0.0]), np.array([30.0, 0.0, 0.0])
    apres = np.array([100.0, 101.0, 100.0])
    m, poids = P.marquage_minute(achat_usd, achat_qte, vente_usd, vente_qte, apres)
    vendeur, acheteur = (100.1 / 100.0 - 1) * 1e4, (100.0 / 99.9 - 1) * 1e4       # les deux côtés passifs gagnent le demi-écart
    np.testing.assert_allclose(m[0], (vendeur * 1001.0 + acheteur * 2997.0) / 3998.0)
    np.testing.assert_allclose(m[1], (100.0 / 101.0 - 1) * 1e4)                    # vendu 100, le prix monte à 101 : le passif PERD
    assert poids.tolist() == [3998.0, 500.0, 0.0] and np.isnan(m[2])               # minute sans transaction : inconnue


def test_la_moyenne_par_jour_retire_le_frais_passif():
    rng = np.random.default_rng(5)
    jours = np.repeat(np.arange(12), 20)
    valeurs = 4.0 + rng.normal(0, 0.5, jours.size)
    r = P.moyenne_ponderee_par_jour(valeurs, np.ones(jours.size), jours)
    assert r["jours"] == 12 and abs(r["marquage_bps"] - 4.0) < 0.3
    np.testing.assert_allclose(r["net_du_frais_passif_bps"], r["marquage_bps"] - 1.5, atol=0.011)
    assert r["t_du_net"] > 3
    assert P.moyenne_ponderee_par_jour(valeurs[:50], np.ones(50), jours[:50]) == {"minutes": 50}
