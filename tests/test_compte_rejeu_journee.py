"""« Survie » 42 et 44 pour le compte PAPER unique : la journée du 30/11/2026 (entrées figées dans
``tests/donnees_rejeu_compte``) est rejouée à chaque changement de code et doit redonner le même résultat ; l'état se
reconstruit à l'identique après la perte de ses fichiers (aucun état caché, seulement le gel, les suivis et le journal)."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import compte_paper_unique as CU  # noqa: E402

DONNEES = RACINE / "tests" / "donnees_rejeu_compte"
INSTANT = 1_796_044_000.0                                                # 30/11/2026, après le gel V2


def _racine(tmp_path: Path) -> Path:
    base = tmp_path / CU.BASE
    shutil.copytree(DONNEES, base)
    return tmp_path


def test_la_journee_du_30_11_se_rejoue_a_l_identique(tmp_path):
    e = CU.mettre_a_jour(_racine(tmp_path), now=INSTANT)
    # résultat de référence du 30/11 : portage HYPE + ZEC seulement, HLP pas encore mesuré, aucune alerte d'exécution
    assert e["capital_usdc"] == 100.0 and e["portage_coins"] == ["HYPE", "ZEC"]
    # 13/12/2026 : contrat du 11/12 — une piste non mesurée ne vaut plus zéro ; le total reste inconnu (None) et seul le
    # sous-total des pistes mesurées (-0,0447, le chiffre de référence du 30/11) est donné.
    assert e["pistes"]["portage_couvert"]["rendement_pct"] == -0.1118 and e["pnl_partiel_usdc"] == -0.0447
    assert e["pnl_usdc"] is None and e["etat"] == "PARTIEL"
    assert e["pistes_non_mesurees"] == ["hlp"]
    assert not any("NON EXECUTABLE" in a for a in e["alertes"])
    # même contrat : sans total, les règles de survie disent « non mesurable » au lieu d'un stress calculé sur un zéro supposé
    assert e["survie"]["etat"] == "UNMEASURABLE" and e["survie"]["motif"] == "pnl_total_incomplet"


def test_l_etat_se_reconstruit_apres_la_perte_de_ses_fichiers(tmp_path):
    racine = _racine(tmp_path)
    a = CU.mettre_a_jour(racine, now=INSTANT)
    (racine / CU.ETAT).unlink()                                         # coupure : l'état du jour est perdu
    b = CU.mettre_a_jour(racine, now=INSTANT)
    for k in ("pnl_usdc", "pistes", "pistes_non_mesurees", "portage_coins"):
        assert a[k] == b[k]
