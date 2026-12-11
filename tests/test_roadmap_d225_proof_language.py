from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import labo_cerveau_textes as textes  # noqa: E402


def _entry(best: float | None, *, trials: int = 3, measured: int | None = None) -> str:
    bilan = {
        "heure": "11/12/2026",
        "lot": 1,
        "corpus": "fixture",
        "avant": {"essais": 0, "mediane_pb": None, "meilleur_pb": None},
        "essais_du_lot": trials,
        "notes_du_lot": measured,
        "par_source": {},
        "mediane_pb_du_lot": None,
        "meilleur_pb_du_lot": best,
        "meilleur_pb": best,
    }
    return textes.entree_du_carnet(bilan, {}, [])


@pytest.mark.parametrize(
    ("best", "expected"),
    [
        (None, "pas de résultat mesurable"),
        (0.0, "résultat mesuré nul"),
        (1.25, "train uniquement"),
    ],
)
def test_d225_ne_confond_pas_absence_zero_et_gain_train(best: float | None, expected: str) -> None:
    result = _entry(best)
    assert expected in result.lower()
    assert "oos/forward" in result.lower()
    if best is None or best == 0:
        assert "tous les essais perdent encore" not in result.lower()


def test_d225_un_meilleur_score_negatif_n_accuse_pas_les_essais_non_mesures() -> None:
    result = _entry(-5.0, trials=3, measured=1)
    assert "1/3 essais mesurés" in result.lower()
    assert "2 essais non mesurés" in result.lower()
    assert "tous les essais perdent encore" not in result.lower()


def test_d225_resume_memoire_classe_explicitement_le_resultat_train() -> None:
    lines = textes.lignes_pour_le_bilan(
        {
            "campagnes": {
                "fixture": {
                    "lots": [
                        {
                            "lot": 1,
                            "conclu_le": "2026-12-11T00:00:00+0100",
                            "essais_du_lot": 2,
                            "notes_du_lot": 2,
                            "mediane_pb_du_lot": 0.0,
                            "meilleur_pb": 0.0,
                            "par_source": {},
                        }
                    ]
                }
            }
        }
    )
    assert any("résultat mesuré nul" in line.lower() for line in lines)
    assert any("oos/forward" in line.lower() for line in lines)
