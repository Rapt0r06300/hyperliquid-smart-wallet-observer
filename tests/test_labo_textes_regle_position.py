"""« Aucun écran ne doit bug » (10/12/2026, 18:50) : l'écran du labo dit quand ses chiffres viennent d'un corpus construit
AVANT la correction de la fuite de position (13 % de faux renforcements). Sans cette ligne, « Meilleure stratégie :
+0,12 $ par jour » se lit comme un chiffre à jour alors qu'il est à refaire sur le corpus neuf.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "tools", RACINE / "src"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import labo_autonome_textes as textes  # noqa: E402

MOT = "avant la correction du 10/12"


def _corpus(tmp_path: Path, *, regle: str | None) -> Path:
    tranche = tmp_path / "phase1" / "t001_1_2"
    tranche.mkdir(parents=True)
    manifeste = {"format_version": 1, "identite": "t001_1_2"}
    if regle:
        manifeste["regle_position_avant"] = regle
    (tranche / "MANIFESTE.json").write_text(json.dumps(manifeste) + "\n", encoding="utf-8")
    return tmp_path / "phase1"


def _ecran(corpus: Path | None) -> str:
    expl = {"du": "19/11", "au": "04/12", "lots": 6, "essais": 384, "comptes": 362, "positifs": 2, "ouverte": False,
            "corpus": str(corpus) if corpus else None,
            "meilleur": {"numero": 1, "usd_par_jour": 0.12, "estimation_prudente": -3.5, "trades": 42, "jours": 8,
                         "duree_ms": 300_000, "mise_usd": 70.0}}
    contexte = {"jours_neufs": 0.0, "memoire_libre_go": 6.0, "memoire_requise_go": 3.2}
    return textes.bilan_en_clair({"exploration": expl, "historique": [], "juges": {}}, {"action": "EXPLORER", "pourquoi": "x"},
                                 heure="18:50", contexte=contexte, candidats=[])


def test_un_corpus_d_avant_la_correction_est_signale(tmp_path: Path) -> None:
    assert MOT in _ecran(_corpus(tmp_path, regle=None))


def test_un_corpus_de_la_regle_d_aujourd_hui_ne_l_est_pas(tmp_path: Path) -> None:
    from hl_observer.backtesting.copy_vault_coffre_vers_labo import REGLE_POSITION_AVANT
    assert MOT not in _ecran(_corpus(tmp_path, regle=REGLE_POSITION_AVANT))


def test_un_corpus_illisible_ne_fait_pas_planter_l_ecran(tmp_path: Path) -> None:
    assert MOT not in _ecran(tmp_path / "absent")
    assert MOT not in _ecran(None)
