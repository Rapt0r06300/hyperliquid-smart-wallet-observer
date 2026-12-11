"""A broken PAPER diagnostic input must not become a positive edge claim."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import diagnostic_paper_direct as diagnostic  # noqa: E402


def test_invalid_grid_cannot_hide_behind_one_finite_value(tmp_path: Path) -> None:
    data = tmp_path / diagnostic.DATA
    data.mkdir(parents=True)
    (data / "raw_shadow_variantes.json").write_text(
        json.dumps({"grille": [None, {"net_bps_moyen": float("nan")},
                              {"net_bps_moyen": 10**1000}, {"net_bps_moyen": -1.0}]}),
        encoding="utf-8",
    )

    report = diagnostic.diagnostiquer(tmp_path, now=2_000_000_000)
    grid = report["grille_de_controle_du_moteur"]
    assert grid == {"cases": 1, "cases_positives": 0, "meilleure_case_bps": -1.0,
                    "pire_case_bps": -1.0, "cases_illisibles": 3, "grille_complete": False}
    assert any("grille de controle incomplete" in cause for cause in report["pourquoi_aucun_trade"])
    assert not any("negative partout" in cause for cause in report["pourquoi_aucun_trade"])


def test_corrupt_grid_and_status_are_reported_without_crashing(tmp_path: Path) -> None:
    data = tmp_path / diagnostic.DATA
    data.mkdir(parents=True)
    (data / "raw_shadow_variantes.json").write_text("{broken", encoding="utf-8")
    (data / "raw_probe_status.json").write_text('[{"ts_ms": 1}]', encoding="utf-8")
    (data / "raw_probe_ledger.jsonl").write_text(
        '[1, 2]\n{"evt":"NO_TRADE","reason_codes":["NO_EDGE"]}\n', encoding="utf-8"
    )

    report = diagnostic.diagnostiquer(tmp_path, now=2_000_000_000)
    assert report["grille_de_controle_du_moteur"]["grille_complete"] is False
    assert report["cohortes"]["RAW_PROBE"]["etat_illisible"] is True
    assert report["cohortes"]["RAW_PROBE"]["motifs"] == {"NO_EDGE": 1}
    assert report["cohortes"]["RAW_PROBE"]["lignes_illisibles"] == 1
