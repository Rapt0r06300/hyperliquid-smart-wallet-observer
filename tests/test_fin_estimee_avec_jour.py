"""X (16/12/2026) : la fin estimée de la phase 1 doit dire le JOUR quand ce n'est pas aujourd'hui.

Florent : « fin estimée le 19/12 vers 19:31 ». Avant, la ligne disait seulement « vers 19:37 » alors que
la fin était trois jours plus tard : on lisait une heure d'aujourd'hui. Affichage seul, aucun calcul changé.
"""
from __future__ import annotations

import importlib.util
import sys
import time
from pathlib import Path

from hl_observer.ops import en_direct

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("outil_labo_deux_phases_x", RACINE / "tools" / "labo_deux_phases.py")
outil = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = outil
_spec.loader.exec_module(outil)

MAINTENANT = time.mktime((2026, 12, 16, 4, 20, 0, 0, 0, -1))
FIN_19 = time.mktime((2026, 12, 19, 19, 31, 0, 0, 0, -1))
FIN_AUJOURD_HUI = time.mktime((2026, 12, 16, 23, 5, 0, 0, 0, -1))


def test_moment_de_fin_dit_le_jour_seulement_s_il_change():
    assert en_direct.moment_de_fin(FIN_19, maintenant=MAINTENANT) == "le 19/12 vers 19:31"
    assert en_direct.moment_de_fin(FIN_AUJOURD_HUI, maintenant=MAINTENANT) == "vers 23:05"


def test_la_fenetre_du_pilote_dit_le_jour_de_fin():
    etat = {"quoi": "Préparation du corpus", "tranche": 81, "tranches": 264, "maj": MAINTENANT,
            "debut_tranche": MAINTENANT, "duree_tranche_s": 1710, "fin_estimee": FIN_19}
    texte = en_direct.ligne(etat, maintenant=MAINTENANT)
    assert "fin estimée le 19/12 vers 19:31" in texte


def test_le_journal_de_la_phase_1_dit_le_jour_de_fin():
    etat = {"duree_tranche_s": 1710, "fin_estimee": FIN_19}
    texte = outil._texte_debut_tranche(81, 264, "t081_x", etat, maintenant=MAINTENANT)
    assert "fin estimée le 19/12 vers 19:31" in texte
    assert texte.startswith("   [81/264] t081_x — reconstruction (04:20:00")
    sans = outil._texte_debut_tranche(81, 264, "t081_x", {}, maintenant=MAINTENANT)
    assert sans == "   [81/264] t081_x — reconstruction (04:20:00)"
