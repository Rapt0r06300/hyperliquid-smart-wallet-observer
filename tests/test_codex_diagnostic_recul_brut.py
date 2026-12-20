from __future__ import annotations

import hashlib
import json

import pytest

from tools.codex_diagnostic_recul_brut import (
    ajouter_reference,
    choisir_shards,
    etat_reference,
    lire_shard_local,
)


def test_selection_shards_inclut_la_marge_et_refuse_les_bornes_inconnues():
    shards = [{"famille": "book_l2", "ts_min_ms": 100, "ts_max_ms": 200, "coins": ["BTC"]},
              {"famille": "book_l2", "ts_min_ms": 300, "ts_max_ms": 400, "coins": ["ETH"]}]
    assert choisir_shards(shards, {"BTC": [210]}, marge=10) == shards[:1]
    assert choisir_shards(shards, {"BTC": [211]}, marge=10) == []
    with pytest.raises(ValueError, match="bornes"):
        choisir_shards([{"famille": "book_l2"}], {"BTC": [100]}, marge=10)


def test_lecture_locale_verifie_octets_et_sha(tmp_path):
    path = tmp_path / "rows.jsonl"
    content = (json.dumps({"coin": "BTC"}) + "\n").encode()
    path.write_bytes(content)
    shard = {"shard": path.name, "sha256": hashlib.sha256(content).hexdigest(), "octets": len(content)}
    assert list(lire_shard_local(tmp_path, shard)) == [{"coin": "BTC"}]
    with pytest.raises(ValueError, match="différent"):
        list(lire_shard_local(tmp_path, dict(shard, sha256="0" * 64)))
    with pytest.raises(FileNotFoundError):
        list(lire_shard_local(tmp_path, dict(shard, shard="absent.jsonl")))


def test_reference_ne_regarde_pas_le_futur_et_refuse_les_egalites_ambigues():
    refs = {}
    ajouter_reference(refs, "BTC", 10_000, {"received_at_ms": 10_001})
    assert not refs
    ajouter_reference(refs, "BTC", 10_000, {"received_at_ms": 9_000, "id": "a"})
    ajouter_reference(refs, "BTC", 10_000, {"received_at_ms": 9_000, "id": "b"})
    assert refs[("BTC", 10_000)] == (9_000, None)
    ajouter_reference(refs, "BTC", 10_000, {"received_at_ms": 9_500, "id": "c"})
    assert refs[("BTC", 10_000)][1]["id"] == "c"
    assert etat_reference(None) == "ABSENTE"
    assert etat_reference((9_000, None)) == "AMBIGUE"
    assert etat_reference(refs[("BTC", 10_000)]) == "IDENTIFIEE"
