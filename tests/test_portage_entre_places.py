"""Portage entre deux places : on ne choisit que sur la semaine passée, chaque entrée et sortie se paie ; levier borné."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import portage_entre_places as P  # noqa: E402


def test_la_marche_avant_choisit_sur_le_passe_encaisse_l_ecart_et_paie_chaque_changement():
    diff = np.zeros((40, 3))
    diff[:10, 0], diff[10:20, 0], diff[20:, 0] = 2.0, 2.0, -2.0      # coin 0 : écart positif, puis il s'inverse
    diff[:, 1] = 0.01                                                # coin 1 : écart trop faible, jamais choisi
    diff[10:30, 2] = -3.0                                            # coin 2 : apparaît au 2e bloc, puis disparaît
    b = P.marche_avant(diff, bloc=10, k=2, seuil=1.0, cout=5.0)
    assert [x["heure"] for x in b] == [10, 20, 30]
    np.testing.assert_allclose(b[0]["brut_bps"], (2.0 * 10) / 2)     # choisi sur le bloc 0 : coin 0, sens +, il encaisse 2 par heure
    np.testing.assert_allclose(b[0]["frais_bps"], 1 * 5.0 / 2)       # une entrée
    np.testing.assert_allclose(b[1]["brut_bps"], (-2.0 * 10 + 3.0 * 10) / 2)     # coin 0 s'inverse (perte), coin 2 vendu... gagne 3
    np.testing.assert_allclose(b[1]["frais_bps"], 1 * 5.0 / 2)       # le coin 2 entre
    assert b[2]["positions"] == 2 and b[2]["frais_bps"] == 2 * 5.0 / 2          # le coin 0 change de sens : sortie + entrée
    assert all(x["net_bps"] == x["brut_bps"] - x["frais_bps"] for x in b)


def test_le_levier_sur_garde_la_liquidation_loin_du_pire_bond_et_ne_descend_jamais_sous_un():
    assert abs(P.levier_sur(0.20) - 1.0 / (1.5 * 0.20 + 0.05)) < 1e-12           # pire bond de 20 % : levier 2,86
    assert P.levier_sur(0.90) == 1.0                                 # bond énorme : pas de levier du tout
    assert P.levier_sur(0.01) == 5.0                                 # plafonné, même pour un coin très calme
    assert abs(P.par_an(P.SEUIL_BPS_H) - 10.0) < 1e-9
