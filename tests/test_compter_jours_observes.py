"""Le compte léger des journées observées en direct : même définition que l'étude, un fichier à la fois."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import compter_jours_observes as C  # noqa: E402

J = C.JOUR_MS


def _cadre(lignes):
    return pd.DataFrame(lignes, columns=["time", "obs", "dir", "crossed"])


def test_un_jour_compte_seulement_pour_une_ouverture_agressive_vue_a_temps():
    a = _cadre([
        (100 * J + 1_000, 100 * J + 61_000, "Open Long", 1.0),        # vue 1 min après : compte
        (100 * J + 2_000, 100 * J + 2_000 + 6 * 60_000, "Open Long", 1.0),   # vue 6 min après : trop tard
        (101 * J + 1_000, 101 * J + 2_000, "Close Long", 1.0),        # une clôture n'est pas une ouverture
        (102 * J + 1_000, 102 * J + 2_000, "Open Short", 0.0),        # ordre passif : pas agressif
        (103 * J + 1_000, -1, "Open Short", 1.0),                     # instant d'observation inconnu
        (104 * J + 5_000, 104 * J + 4_000, "Open Long", 1.0),         # observé AVANT d'exister : refusé
    ])
    b = _cadre([(105 * J + 1_000, 105 * J + 1_500, "Open Short", 1.0),
                (100 * J + 9_000, 100 * J + 9_500, "Open Short", 1.0)])
    comptes = C.compter([a, b, _cadre([])])
    assert comptes["ouvertures"] == {100: 2, 105: 1}                  # deux fichiers, un seul compte par jour
    assert sorted(comptes["fills"]) == [100, 101, 102, 105]           # fills vus en direct, toutes natures
