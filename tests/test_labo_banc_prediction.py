"""Banc de prédiction du cerveau du labo (4/12/2026, n° 328) : qui classe le mieux les essais AVANT qu'ils soient joués ?

Rejeu chronologique : blocs dans l'ordre de la suite ; chaque méthode n'apprend que sur les essais d'avant le bloc.
Jugé sur la note à MISE ÉGALE (l'objectif du cerveau) : sur 704 vrais essais, penchants additifs +0,13, substitut appris
à mise égale +0,24 (7 blocs sur 8). Une première version, jugée sur la note brute, avait surestimé l'écart.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import labo_banc_prediction as B  # noqa: E402

DOMAINES = {"a": list(range(10)), "b": list(range(10)), "muet": ["x", "y", "z"]}


def _essais(n: int) -> list[dict]:
    rng = random.Random(11)
    sortie = []
    for i in range(n):
        r = {"a": rng.randrange(10), "b": rng.randrange(10), "muet": rng.choice("xyz")}
        sortie.append({"sequence_index": i, "parameters": r, "note": 10.0 - 3.0 * abs(r["a"] - r["b"]) + rng.gauss(0, 1.0)})
    return sortie


def test_le_banc_rejoue_l_histoire_bloc_par_bloc_et_classe_les_methodes() -> None:
    rapport = B.evaluer(_essais(320), DOMAINES, bloc=40, blocs_d_apprentissage=3)
    assert rapport["blocs"] == 5
    assert rapport["methodes"]["substitut"]["rang_moyen"] > 0.7
    assert abs(rapport["methodes"]["hasard"]["rang_moyen"]) < 0.2
    assert rapport["methodes"]["substitut"]["rang_moyen"] > rapport["methodes"]["penchants"]["rang_moyen"]
    assert rapport["meilleure"] == "substitut"


def test_sans_assez_d_histoire_le_banc_ne_conclut_rien() -> None:
    rapport = B.evaluer(_essais(60), DOMAINES, bloc=40, blocs_d_apprentissage=3)
    assert rapport["blocs"] == 0 and rapport["meilleure"] is None
