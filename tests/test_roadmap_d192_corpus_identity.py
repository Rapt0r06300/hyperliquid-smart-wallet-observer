"""The autonomous lab admits the exact prepared corpus, not merely its directory count."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import labo_autonome  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import (  # noqa: E402
    FICHIER_CARNETS,
    preparer_tranche,
)


def _corpus(root: Path, name: str, plan_bounds: list[tuple[int, int]],
            actual_bounds: list[tuple[int, int]]) -> Path:
    replay = root / "runtime" / f"labo_deux_phases_{name}"
    corpus = replay / "phase1"
    corpus.mkdir(parents=True)
    (replay / "plan_tranches.json").write_text(json.dumps({
        "tranches": [{"debut_ms": start, "fin_ms": end} for start, end in plan_bounds],
        "couverture": {"dernier_ms": plan_bounds[-1][1]},
    }), encoding="utf-8")
    for rank, (start, end) in enumerate(actual_bounds, start=1):
        identity = f"t{rank:03d}_{start}_{end}"
        preparer_tranche(metaordres=[], carnets={}, sortie=corpus / identity,
                         tranche=(start, end), identite=identity)
    return corpus


def test_same_number_of_foreign_slices_is_not_a_complete_corpus(tmp_path: Path) -> None:
    _corpus(tmp_path, "foreign", [(1, 2), (3, 4)], [(998, 999), (1000, 1001)])
    assert labo_autonome.trouver_le_corpus(tmp_path) is None


def test_corrupt_slice_is_not_admitted_and_older_valid_corpus_survives(tmp_path: Path) -> None:
    valid = _corpus(tmp_path, "valid", [(1, 2)], [(1, 2)])
    recent = _corpus(tmp_path, "recent", [(1, 2), (3, 4)], [(1, 2), (3, 4)])
    (recent / "t002_3_4" / FICHIER_CARNETS).write_bytes(b"corrupt")
    found = labo_autonome.trouver_le_corpus(tmp_path)
    assert found is not None and found[0] == valid


def test_exact_complete_corpus_is_admitted(tmp_path: Path) -> None:
    corpus = _corpus(tmp_path, "exact", [(1, 2), (3, 4)], [(1, 2), (3, 4)])
    found = labo_autonome.trouver_le_corpus(tmp_path)
    assert found is not None and found[0] == corpus
