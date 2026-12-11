"""Un corpus en cours ne mélange jamais deux règles de position (10/12/2026, 18:45).

Le 10/12, ``position_avant`` est passé au passé STRICT (une observation à la même milliseconde qu'un fill n'est pas connue
avant lui : 13 % de faux ADD mesurés). Le corpus neuf commencé le 9/12 avait 23 tranches sur 79, construites avec
l'ancienne règle ; la phase 1 reprend les tranches déjà faites. Sans garde, la suite aurait été construite avec la
nouvelle règle et le début avec l'ancienne : un corpus dont personne ne connaît la composition.

La garde : chaque tranche porte la règle qui l'a construite (``regle_position_avant`` dans son manifeste) ; la phase 1 ne
reprend une tranche que si c'est la règle d'aujourd'hui, sinon elle la reconstruit. La phase 2, elle, relit toujours les
anciens corpus tels quels (historique, juges) : seule la REPRISE est concernée.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _chemin in (RACINE / "src", RACINE):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

from hl_observer.backtesting import copy_vault_coffre_vers_labo as C  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import (  # noqa: E402
    MANIFESTE,
    TranchePreparéeInvalide,
    _ecrire_jsonl,
    preparer_tranche,
    verifier_tranche_preparee,
)
from hl_observer.backtesting.copy_vault_labo_serialisation import _lire_jsonl  # noqa: E402

_spec = importlib.util.spec_from_file_location("outil_labo_deux_phases_regle", RACINE / "tools" / "labo_deux_phases.py")
outil = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outil)

TRANCHE = (1_795_046_400_000, 1_795_057_199_999)


def _tranche(tmp_path: Path, *, ancienne_regle: bool) -> Path:
    dossier = tmp_path / "t001"
    preparer_tranche(metaordres=[], carnets={}, sortie=dossier, tranche=TRANCHE, identite="t001")
    if ancienne_regle:                       # un manifeste écrit avant le 10/12 : pas de règle de position
        manifeste = _lire_jsonl(dossier / MANIFESTE)[0]
        manifeste.pop("regle_position_avant", None)
        _ecrire_jsonl(dossier / MANIFESTE, [manifeste])
    return dossier


def test_la_regle_d_aujourd_hui_est_le_passe_strict() -> None:
    assert C.REGLE_POSITION_AVANT == "PASSE_STRICT_20261210"


def test_une_tranche_porte_la_regle_qui_l_a_construite(tmp_path: Path) -> None:
    manifeste = verifier_tranche_preparee(_tranche(tmp_path, ancienne_regle=False))
    assert manifeste["regle_position_avant"] == C.REGLE_POSITION_AVANT


def test_une_tranche_de_l_ancienne_regle_est_refusee_a_la_reprise(tmp_path: Path) -> None:
    dossier = _tranche(tmp_path, ancienne_regle=True)
    with pytest.raises(TranchePreparéeInvalide, match="règle de position"):
        verifier_tranche_preparee(dossier, attendue=TRANCHE, identite="t001", regle_position=C.REGLE_POSITION_AVANT)


def test_la_phase_2_relit_toujours_les_anciens_corpus(tmp_path: Path) -> None:
    dossier = _tranche(tmp_path, ancienne_regle=True)
    assert verifier_tranche_preparee(dossier, attendue=TRANCHE, identite="t001")["identite"] == "t001"


def test_la_phase_1_reconstruit_une_tranche_de_l_ancienne_regle(tmp_path: Path) -> None:
    assert outil.tranche_reprenable(_tranche(tmp_path / "a", ancienne_regle=False), TRANCHE, "t001") is True
    assert outil.tranche_reprenable(_tranche(tmp_path / "b", ancienne_regle=True), TRANCHE, "t001") is False
    assert outil.tranche_reprenable(tmp_path / "rien", TRANCHE, "t001") is False


def test_une_tranche_de_l_ancienne_regle_est_gardee_de_cote_jamais_ecrasee(tmp_path: Path) -> None:
    """« Ne rien supprimer » : la vieille tranche sort de ``phase1`` (la phase 2 lit tous ses sous-dossiers) et reste
    intacte à côté, dans ``tranches_regle_anterieure``."""
    phase1 = tmp_path / "rejeu" / "phase1"
    vieille = _tranche(phase1, ancienne_regle=True)
    empreinte = (vieille / MANIFESTE).read_bytes()
    assert outil.tranche_reprenable(vieille, TRANCHE, "t001") is False
    assert not vieille.exists(), "la tranche de l'ancienne règle ne doit plus être lue par la phase 2"
    gardee = tmp_path / "rejeu" / "tranches_regle_anterieure" / "t001"
    assert (gardee / MANIFESTE).read_bytes() == empreinte
    # une seconde mise de côté du même nom n'écrase pas la première
    autre = _tranche(phase1, ancienne_regle=True)
    assert outil.tranche_reprenable(autre, TRANCHE, "t001") is False
    assert (gardee / MANIFESTE).read_bytes() == empreinte
    assert len(list((tmp_path / "rejeu" / "tranches_regle_anterieure").iterdir())) == 2


def test_une_tranche_abimee_de_la_regle_d_aujourd_hui_n_est_pas_deplacee(tmp_path: Path) -> None:
    dossier = _tranche(tmp_path / "rejeu" / "phase1", ancienne_regle=False)
    (dossier / "carnets.jsonl").write_text("abime\n", encoding="utf-8")
    assert outil.tranche_reprenable(dossier, TRANCHE, "t001") is False
    assert dossier.exists() and not (tmp_path / "rejeu" / "tranches_regle_anterieure").exists()
