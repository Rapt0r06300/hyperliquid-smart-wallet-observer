from __future__ import annotations

import json
from pathlib import Path

from tools import pourquoi_zero_position as diagnostic


def _calibration() -> dict:
    return {
        "measured_at": "2026-07-11T20:53:30+00:00",
        "source": "TEST_FIXTURE",
        "horizon_ms": 30_000,
        "bands": [
            {
                "age_min_ms": 5_000,
                "age_max_ms": 15_000,
                "edge_bps": -2.0,
                "sample_size": 300,
            }
        ],
    }


def test_diagnostic_separe_flux_l2_bbo_et_exports_replay(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / "runtime" / "replay").mkdir(parents=True)
    (tmp_path / "runtime" / "data" / "copy_vault_l2_lane.jsonl").write_bytes(b"not re-read")
    (tmp_path / "runtime" / "data" / "copy_vault_bbo_lane.jsonl").write_bytes(b"bbo")
    (tmp_path / "runtime" / "replay" / "l2_book_1.jsonl").write_bytes(b"replay")
    index = tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    index.parent.mkdir(parents=True)
    index.write_text(
        json.dumps({"shards": [
            {"famille": "book_l2", "quality_status": "LOCAL_CERTIFIED", "octets": 123},
            {"famille": "bbo", "quality_status": "PARTIAL", "octets": 456},
        ]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(diagnostic, "ROOT", tmp_path)
    monkeypatch.setattr(diagnostic, "load_calibration", _calibration)

    assert diagnostic.main() == 0
    output = capsys.readouterr().out
    assert "Flux L2 collecteur : 1 fichier(s)" in output
    assert "Flux BBO collecteur : 1 fichier(s)" in output
    assert "LOCAL_INDEX book_l2 : 1 shard(s) references, 1 etiquetes LOCAL_CERTIFIED, 123 octets declares." in output
    assert "LOCAL_INDEX bbo : 1 shard(s) references, 0 etiquetes LOCAL_CERTIFIED, 456 octets declares." in output
    assert "Exports L2 au format replay : 1 fichier(s)" in output
    assert "contenu non relu" in output
    assert "Cout aller-retour modele" in output
    assert "Horizon mesure          : 30 s" in output
    assert "Lecture historique" in output
    assert "AUCUN pour l'instant" not in output


def test_diagnostic_sans_flux_ne_dit_pas_que_tout_le_coffre_est_vide(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / "runtime" / "replay").mkdir(parents=True)
    monkeypatch.setattr(diagnostic, "ROOT", tmp_path)
    monkeypatch.setattr(diagnostic, "load_calibration", _calibration)

    assert diagnostic.main() == 0
    output = capsys.readouterr().out
    assert "Flux L2 collecteur : aucun fichier dans les emplacements verifies." in output
    assert "LOCAL_INDEX du coffre : absent ou illisible" in output
    assert "LOCAL_CERTIFIED est distinct de SAFE" in output
    assert "Relance le bot" not in output
