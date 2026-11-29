"""La règle de sélection des vaults : un an d'historique, pire chute sous 30 %, six derniers mois positifs."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import regle_selection_vaults as R  # noqa: E402


def test_la_regle_exige_un_an_une_chute_limitee_et_six_mois_positifs():
    bon = np.full(14, 0.02)
    assert R.passe_la_regle(bon)
    assert not R.passe_la_regle(bon[:11])                                  # moins d'un an
    troue = bon.copy()
    troue[[3, 5]] = np.nan
    assert not R.passe_la_regle(troue)                                     # deux mois inconnus sur les treize derniers
    chute = bon.copy()
    chute[4] = -0.35
    assert not R.passe_la_regle(chute)                                     # pire chute d'au moins 30 %
    fatigue = bon.copy()
    fatigue[-6:] = -0.01
    assert not R.passe_la_regle(fatigue)                                   # six derniers mois perdants
    limite = bon.copy()
    limite[4] = -0.25
    assert R.passe_la_regle(limite)                                        # chute de 25 % : toléré


def test_la_part_du_leader_ne_se_preleve_que_sur_les_gains():
    np.testing.assert_allclose(R.net_de_part(np.array([0.10, -0.10, 0.0])), [0.09, -0.10, 0.0])


def test_le_suivi_mesure_le_gain_depuis_le_gel_et_ignore_les_depots():
    jour = 86_400_000
    courbe = [(1 * jour, 1000.0, 0.0), (9 * jour, 1100.0, 100.0), (20 * jour, 2200.0, 155.0)]   # +1 045 de depot entre 9 et 20
    m = R.rendement_depuis(courbe, depuis_ms=10 * jour)
    assert m["du_ms"] == 9 * jour and m["au_ms"] == 20 * jour
    np.testing.assert_allclose(m["ret"], 55.0 / (1100.0 + 0.5 * 1045.0))
    assert R.rendement_depuis(courbe, depuis_ms=25 * jour) is None         # aucun point apres le gel
    assert R.rendement_depuis(courbe, depuis_ms=0) is None                 # aucun point connu au gel
