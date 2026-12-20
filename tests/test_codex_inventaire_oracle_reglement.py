import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import codex_inventaire_oracle_reglement as inventaire  # noqa: E402


def test_inventaire_ne_confond_pas_metadonnees_et_preuve(tmp_path):
    (tmp_path / "present.jsonl").write_text("{}", encoding="utf-8")
    base = {"famille": "asset_ctx", "coins": ["UMA"], "ts_min_ms": 90, "ts_max_ms": 110,
            "quality_status": "SAFE", "asset_verified": True,
            "replay_compatible": True, "validation_allowed": True}
    rows = [
        {**base, "shard": "present.jsonl", "sha256": "a" * 64},
        {**base, "shard": "../dehors", "quality_status": "LOCAL_CERTIFIED"},
        {**base, "shard": "sans_bornes", "ts_min_ms": None},
        {**base, "shard": "autre", "coins": ["BTC"]},
    ]
    resultat = inventaire.inventorier({"shards": rows}, tmp_path, "UMA", 100)
    assert resultat["candidats_meta_safe"] == 1
    assert resultat["sans_bornes"] == 1
    assert resultat["candidats"][0]["fichier_local"] is False
    assert resultat["candidats"][1]["fichier_local"] is True
    assert all(not c["sha256_physique_verifie"] for c in resultat["candidats"])
    assert resultat["prix_oracle_au_reglement_prouve"] is False
    assert resultat["preuve_economique"] is False


@pytest.mark.parametrize("instant", [True, 0, -1, "100"])
def test_instant_invalide_refuse(tmp_path, instant):
    with pytest.raises(ValueError):
        inventaire.inventorier({"shards": [{}]}, tmp_path, "UMA", instant)


def test_index_absent_refuse(tmp_path):
    with pytest.raises(ValueError):
        inventaire.inventorier({}, tmp_path, "UMA", 100)
