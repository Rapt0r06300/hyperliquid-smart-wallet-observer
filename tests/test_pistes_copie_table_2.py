"""Second lot : avantage par leader comparé au hasard, double fenêtre sans lecture du futur."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_copie_table_2 as P2  # noqa: E402


def test_des_leaders_sans_avantage_ne_depassent_pas_le_hasard_et_un_vrai_gagnant_ressort():
    rng = np.random.default_rng(8)
    n_leaders, n_jours, par_jour = 200, 40, 5
    leaders = np.repeat(np.array([f"L{i:03d}" for i in range(n_leaders)]), n_jours * par_jour)
    jours = np.tile(np.repeat(np.arange(n_jours), par_jour), n_leaders)
    v = rng.normal(0.0, 30.0, leaders.size)
    nul = P2.avantage_par_leader(v, leaders, jours)
    assert nul["leaders_notes"] == n_leaders and nul["gagnants_t>=2"] <= 12          # ~4,6 attendus par hasard
    v[leaders == "L007"] += 25.0
    avec = P2.avantage_par_leader(v, leaders, jours)
    assert avec["meilleur_t"] > 4 and avec["gagnants_t>=2"] >= 1
    assert P2.avantage_par_leader(v[:50], leaders[:50], jours[:50]) == {"leaders_notes": 0}   # trop peu de jours


def test_la_double_fenetre_ne_lit_que_les_jours_anterieurs():
    jours = np.repeat(np.arange(100), 3)
    leaders = np.full(jours.size, "a")
    v = np.full(jours.size, 5.0)                                          # toujours gagnant
    bon = P2.double_fenetre(v, leaders, jours, minimum=85)                # 85 décisions = 29 jours pleins par fenêtre
    assert not bon[jours < 59].any() and bon[jours >= 60].all()          # il faut deux fenêtres presque pleines de passé
    futur = v.copy()
    futur[jours >= 80] = -100.0                                           # le futur change : le passé ne bouge pas
    np.testing.assert_array_equal(P2.double_fenetre(futur, leaders, jours, minimum=85)[jours <= 80], bon[jours <= 80])
    perdant = v.copy()
    perdant[(jours >= 30) & (jours < 60)] = -5.0                          # une des deux fenêtres est perdante
    assert not P2.double_fenetre(perdant, leaders, jours, minimum=85)[jours == 75].any()
