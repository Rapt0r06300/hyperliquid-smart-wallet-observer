"""Pistes de copie sur la table du moteur : aucune note, aucun écart, aucune prévision ne lit le futur."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_copie_table as P  # noqa: E402


def test_l_ecart_de_taille_ne_lit_que_le_passe_du_meme_leader():
    rng = np.random.default_rng(1)
    n = 400
    groupes = np.array(["a"] * 200 + ["b"] * 200)
    temps = np.concatenate([np.arange(200), np.arange(200)])
    v = rng.normal(0, 1, n)
    z = P.z_expansif(v, groupes, temps, minimum=30)
    assert np.isnan(z[:30]).all() and np.isfinite(z[30:200]).all()
    np.testing.assert_allclose(z[50], (v[50] - v[:50].mean()) / v[:50].std(ddof=1))
    futur = v.copy()
    futur[120:200] += 50.0                                        # on change le futur du leader « a »
    np.testing.assert_allclose(P.z_expansif(futur, groupes, temps, minimum=30)[:120], z[:120])
    autre = v.copy()
    autre[200:] += 50.0                                           # on change l'autre leader : « a » ne bouge pas
    np.testing.assert_allclose(P.z_expansif(autre, groupes, temps, minimum=30)[:200], z[:200], equal_nan=True)


def test_la_note_d_un_leader_ne_lit_que_les_jours_anterieurs():
    rng = np.random.default_rng(2)
    jours = np.repeat(np.arange(30), 20)
    groupes = np.full(jours.size, "x")
    v = rng.normal(-5.0, 10.0, jours.size)                        # un perdant régulier
    t = P.t_des_jours_passes(v, groupes, jours, minimum=100)
    assert np.isnan(t[jours < 5]).all() and np.isfinite(t[jours >= 5]).all()
    assert (t[jours >= 10] < -2).all()
    meme_jour = t[jours == 12]
    assert np.ptp(meme_jour) == 0.0                               # toutes les décisions d'un jour partagent la note de la veille
    futur = v.copy()
    futur[jours >= 12] += 100.0
    np.testing.assert_allclose(P.t_des_jours_passes(futur, groupes, jours, minimum=100)[jours <= 12], t[jours <= 12], equal_nan=True)


def test_la_prevision_du_jour_ne_depend_pas_des_jours_qui_suivent():
    rng = np.random.default_rng(3)
    jours = np.repeat(np.arange(60), 100)
    x = rng.normal(0, 1, (jours.size, 4))
    y = 3.0 * x[:, 0] + rng.normal(0, 1, jours.size)
    prevu = P.ridge_marche_avant(x, y, jours, penalite=1.0)
    assert np.isnan(prevu[jours < 20]).all() and np.isfinite(prevu[jours >= 20]).all()
    assert np.corrcoef(prevu[jours >= 20], y[jours >= 20])[0, 1] > 0.9            # il apprend bien le lien planté
    futur = y.copy()
    futur[jours >= 40] = rng.normal(0, 50, (jours >= 40).sum())
    autre = P.ridge_marche_avant(x, futur, jours, penalite=1.0)
    np.testing.assert_allclose(autre[(jours >= 20) & (jours <= 41)], prevu[(jours >= 20) & (jours <= 41)])
