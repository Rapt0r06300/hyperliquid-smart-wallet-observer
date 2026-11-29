"""Troisième lot : rien de postérieur à la décision ne la trie ; les positions se suivent de l'ouverture à la fermeture."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import pistes_copie_table_3 as P3  # noqa: E402

H = 3_600_000


def test_l_activite_precedente_ne_compte_que_les_lignes_strictement_anterieures_du_meme_groupe():
    t = np.array([0, 10, 20, 20, H + 5, H + 15, 30])
    groupes = np.array(["A", "A", "A", "A", "A", "A", "B"])
    unites = np.array(["x", "y", "x", "z", "y", "y", "x"])
    valeurs = np.array([100.0, -50.0, 30.0, 10.0, 5.0, 1.0, 7.0])
    distincts, somme, absolu = P3.activite_precedente(t, groupes, unites, valeurs)
    assert distincts.tolist() == [0, 1, 2, 2, 3, 3, 0]              # les deux lignes de l'instant 20 ne se voient pas l'une l'autre
    assert somme.tolist() == [0.0, 100.0, 50.0, 50.0, -10.0, 45.0, 0.0]      # à H+5 la ligne de l'instant 0 est sortie de la fenêtre, à H+15 celle de l'instant 10 aussi
    assert absolu.tolist() == [0.0, 100.0, 150.0, 150.0, 90.0, 45.0, 0.0]
    # mélanger l'ordre des lignes ne change rien : seul le temps compte
    p = np.random.default_rng(3).permutation(t.size)
    d2, s2, a2 = P3.activite_precedente(t[p], groupes[p], unites[p], valeurs[p])
    assert d2.tolist() == distincts[p].tolist() and s2.tolist() == somme[p].tolist() and a2.tolist() == absolu[p].tolist()


def test_les_episodes_relient_chaque_ligne_a_son_ouverture_et_reperent_le_retournement():
    #            0       1      2         3        4       5        6
    actions = np.array(["OPEN", "ADD", "REDUCE", "CLOSE", "OPEN", "ADD", "REDUCE"])
    signes = np.array([1.0, 1.0, -1.0, -1.0, -1.0, 1.0, -1.0])
    unites = np.array(["u", "u", "u", "u", "u", "v", "v"])
    coins = np.array(["BTC"] * 7)
    t0 = np.array([0, 10, 20, 30, 40, 50, 60])
    e = P3.episodes(t0, unites, coins, actions, signes)
    assert e["ouverture"].tolist() == [0, 0, 0, 0, 4, -1, -1]      # le leader v n'a pas d'ouverture dans la table : inconnu
    assert e["sens_position"].tolist() == [1.0, 1.0, 1.0, 1.0, -1.0, 0.0, 0.0]
    assert e["fermeture"].tolist() == [3, -1, -1, -1, -1, -1, -1]
    assert (e["close_precedent"][4], e["sens_precedent"][4]) == (3, 1.0)       # réouverture vendeuse après une position acheteuse
    assert e["close_precedent"][0] == -1


def test_la_note_recente_ignore_le_jour_meme_et_attend_assez_de_jours():
    jours = np.repeat(np.arange(15), 2)
    unites = np.array(["u"] * 30)
    valeurs = np.where(jours < 14, 10.0, 1000.0)                    # le dernier jour est exceptionnel
    note = P3.note_recente(valeurs, unites, jours, minimum=10)
    assert np.isnan(note[jours < 10]).all() and np.allclose(note[jours >= 10], 10.0)   # le jour 14 ne voit pas son propre 1000
