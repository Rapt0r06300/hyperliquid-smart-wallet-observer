"""An old campaign cannot be resumed after its prepared corpus changes."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import labo_autonome  # noqa: E402

from hl_observer.backtesting.copy_vault_labo_deux_phases import (  # noqa: E402
    manifeste_de_provenance_locale,
    preparer_tranche,
)


def _replay(root: Path, *, metaorder_id: str = "m1") -> tuple[Path, dict]:
    replay = root / "runtime" / "labo_deux_phases_test"
    replay.mkdir(parents=True, exist_ok=True)
    (replay / "plan_tranches.json").write_text(json.dumps({
        "tranches": [{"debut_ms": 1, "fin_ms": 2}], "couverture": {"dernier_ms": 2},
    }), encoding="utf-8")
    corpus = replay / "phase1"
    preparer_tranche(
        metaordres=[{"signal_ts_ms": 1, "coin": "BTC", "metaorder_id": metaorder_id}],
        carnets={}, sortie=corpus / "t001_1_2", tranche=(1, 2), identite="t001_1_2",
    )
    manifest = manifeste_de_provenance_locale(
        root, corpus=corpus, sortie=replay / "SAFE_INPUT_MANIFEST.json",
    )
    (replay / "RESULTATS_PHASE2.jsonl").write_text(json.dumps({
        "schema": "hypersmart.labo_deux_phases.resultat.v1",
        "selection_digest": manifest["selection_digest"], "resultat": {"status": "MORE_DATA"},
    }) + "\n", encoding="utf-8")
    return corpus, manifest


def test_identical_corpus_reuses_its_bound_results(tmp_path: Path) -> None:
    corpus, _ = _replay(tmp_path)
    assert labo_autonome.trouver_l_espace(tmp_path, corpus) == corpus.parent


def test_recreated_corpus_at_same_path_does_not_read_old_results(tmp_path: Path) -> None:
    corpus, old = _replay(tmp_path)
    preparer_tranche(
        metaordres=[{"signal_ts_ms": 1, "coin": "BTC", "metaorder_id": "m2"}],
        carnets={}, sortie=corpus / "t001_1_2", tranche=(1, 2), identite="t001_1_2",
    )
    fresh = labo_autonome.trouver_l_espace(tmp_path, corpus)
    assert fresh != corpus.parent and not (fresh / "RESULTATS_PHASE2.jsonl").exists()
    assert (corpus.parent / "RESULTATS_PHASE2.jsonl").is_file()
    assert json.loads((corpus.parent / "SAFE_INPUT_MANIFEST.json").read_text(encoding="utf-8"))["selection_digest"] == old["selection_digest"]


def test_pilot_bootstrap_does_not_feed_old_campaign_to_memory(tmp_path: Path) -> None:
    corpus, _ = _replay(tmp_path)
    preparer_tranche(
        metaordres=[{"signal_ts_ms": 1, "coin": "BTC", "metaorder_id": "new-generation"}],
        carnets={}, sortie=corpus / "t001_1_2", tranche=(1, 2), identite="t001_1_2",
    )
    read_spaces: list[Path] = []
    pilot = labo_autonome.Pilote(
        tmp_path, lire_les_essais=lambda space: read_spaces.append(space) or None,
        lire_le_jugement=lambda space: None,
    )
    state = pilot._etat_initial()
    assert state["exploration"] is not None
    assert read_spaces == [Path(state["exploration"]["espace"])]
    assert read_spaces[0] != corpus.parent


def test_same_corpus_moved_with_its_receipts_remains_reusable(tmp_path: Path) -> None:
    origin, destination = tmp_path / "origin", tmp_path / "destination"
    corpus, _ = _replay(origin)
    target = destination / "runtime" / corpus.parent.name
    target.parent.mkdir(parents=True)
    shutil.move(str(corpus.parent), str(target))
    assert labo_autonome.trouver_l_espace(destination, target / "phase1") == target


def test_newer_foreign_journal_and_retouched_result_cannot_win(tmp_path: Path) -> None:
    corpus, _ = _replay(tmp_path)
    foreign = tmp_path / "runtime" / "labo_adapte_foreign"
    foreign.mkdir()
    shutil.copyfile(corpus.parent / "SAFE_INPUT_MANIFEST.json", foreign / "SAFE_INPUT_MANIFEST.json")
    (foreign / "RESULTATS_PHASE2.jsonl").write_text(json.dumps({
        "schema": "hypersmart.labo_deux_phases.resultat.v1", "selection_digest": "0" * 64,
    }) + "\n", encoding="utf-8")
    os.utime(foreign / "RESULTATS_PHASE2.jsonl", (4_000_000_000, 4_000_000_000))
    assert labo_autonome.trouver_l_espace(tmp_path, corpus) == corpus.parent

    (corpus.parent / "RESULTATS_PHASE2.jsonl").write_text("{broken\n", encoding="utf-8")
    fresh = labo_autonome.trouver_l_espace(tmp_path, corpus)
    assert fresh not in (corpus.parent, foreign)
    assert not (fresh / "RESULTATS_PHASE2.jsonl").exists()
