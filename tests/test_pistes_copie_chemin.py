"""Règles de chemin : pas de chemin recollé par-dessus un trou, sortie à la PREMIÈRE clôture qui franchit le seuil."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_copie_chemin as C  # noqa: E402

PAS = 300_000


def test_un_chemin_s_arrete_au_premier_trou_de_bougies():
    clot = np.concatenate([np.arange(1, 21), np.arange(25, 60)]) * PAS            # il manque les bougies 21 à 24
    px = np.arange(clot.size, dtype=float) + 100.0
    ch = C.chemins(clot, px, np.array([1 * PAS - 10, 17 * PAS, 30 * PAS + 1, 58 * PAS, 15 * PAS]), barres=5)
    assert ch[0].tolist() == [100.0, 101.0, 102.0, 103.0, 104.0, 105.0]
    assert np.isnan(ch[1]).all()                                                  # le chemin traverserait le trou
    assert ch[2][0] == px[np.searchsorted(clot, 31 * PAS)] and np.isfinite(ch[2]).all()
    assert np.isnan(ch[3]).all()                                                  # pas assez de bougies après
    assert ch[4].tolist() == [114.0, 115.0, 116.0, 117.0, 118.0, 119.0]           # s'arrête juste avant le trou : complet


def test_la_sortie_se_fait_a_la_premiere_cloture_qui_franchit_le_seuil():
    r = np.array([[0.0, 20.0, 60.0, 10.0, 80.0], [0.0, -5.0, 10.0, 30.0, 40.0], [0.0, -120.0, 90.0, 60.0, 70.0]])
    assert C.sortie_au_seuil(r, 50, au_dessus=True).tolist() == [60.0, 40.0, 90.0]
    assert C.sortie_au_seuil(r, -100, au_dessus=False).tolist() == [80.0, 40.0, -120.0]


def test_l_ordre_passif_n_est_servi_que_si_le_prix_revient_et_il_est_tenu_depuis_son_prix():
    # leader acheteur parti de 100 ; quand on l'apprend le prix est à 101
    revient = np.array([101.0, 100.5, 99.8, 99.0, 98.0, 97.0])      # servi à la 2e barre, puis le prix continue de baisser
    file = np.array([101.0, 101.5, 102.0, 103.0, 104.0, 105.0])     # jamais servi : le prix s'envole
    servi, brut = C.ordre_au_prix_du_leader(np.array([100.0, 100.0]), np.vstack([revient, file]), np.array([1.0, 1.0]), validite=2, tenue=3)
    assert servi.tolist() == [True, False]
    np.testing.assert_allclose(brut[0], (97.0 / 100.0 - 1.0) * 1e4)   # servi à 100, sorti 3 barres plus tard à 97 : la perte du revenu
    assert np.isnan(brut[1])
