"""Registre des essais : plus on essaie, plus le seuil monte ; seules les mesures comptent comme essais."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import registre_des_essais as R  # noqa: E402


def test_le_seuil_global_monte_avec_le_nombre_d_essais():
    assert abs(R.seuil_global(1) - 1.96) < 0.01
    assert 3.4 < R.seuil_global(100) < 3.6 and R.seuil_global(1000) > R.seuil_global(100)


def test_le_bilan_compte_les_mesures_pas_les_gels_ni_les_regards():
    lignes = [{"evenement": "DECLARATION_A", "ts": 86_400.0}, {"evenement": "DECLARATION_B", "ts": 86_400.0 * 2, "tests": 10},
              {"evenement": "CONTROLE_A", "ts": 86_400.0 * 2}, {"evenement": "GEL_X", "ts": 86_400.0 * 2}, {"evenement": "REGARD_OOS"},
              {"sans": "evenement"}]
    b = R.bilan(lignes)
    assert b["essais_declares_au_moins"] == 1 + 10 + 1 and b["lignes"] == 6
    assert b["par_nature"] == {"DECLARATION": 2, "CONTROLE": 1, "GEL": 1, "REGARD": 1, "INCONNU": 1}
    assert b["lignes_par_jour"] == {"1970-01-02": 1, "1970-01-03": 3}
    assert b["seuil_global_t"] > 2.8 and abs(b["faux_positifs_attendus_au_seuil_de_travail"] - 0.03) < 0.01
