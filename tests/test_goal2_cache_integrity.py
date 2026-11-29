"""Le cache historique Goal2 reste local/exploratoire et doit refuser les artefacts non prouvés."""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT / "src", ROOT / "tools"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import goal2_commun as G  # noqa: E402
import goal2_vaults_matrice as M  # noqa: E402


def _write_index(root: Path, shards: list[dict] | None = None) -> Path:
    index = root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"shards": shards or []}), encoding="utf-8")
    return index


def _write_valid_table_receipt(root: Path, cache_dir: Path, table: str) -> None:
    path = cache_dir / f"{table}.parquet"
    manifest = {**G.cache_manifest_header(root), "tables": {
        table: G.cache_table_entry(path, source_shards=[], parameters={})}}
    G.write_cache_manifest(cache_dir, manifest)


def test_chargeur_goal2_refuse_un_parquet_sans_recu_integrite(tmp_path, monkeypatch):
    pd.DataFrame({"coin": ["BTC"], "t_ms": [G.SEGMENTS["execution"][0]], "c": [100.0]}).to_parquet(
        tmp_path / "candles_1h.parquet"
    )
    monkeypatch.setattr(G, "CACHE", tmp_path)
    monkeypatch.setattr(G, "RACINE", tmp_path)

    with pytest.raises(ValueError, match="MANIFESTE|manifest|cache"):
        G.charger("candles_1h", "execution")


def test_chargeur_goal2_refuse_un_parquet_altere_apres_son_recu(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    parquet = cache / "candles_1h.parquet"
    pd.DataFrame({"coin": ["BTC"], "t_ms": [G.SEGMENTS["execution"][0]], "c": [100.0]}).to_parquet(
        parquet
    )
    _write_index(tmp_path)
    _write_valid_table_receipt(tmp_path, cache, "candles_1h")
    with parquet.open("ab") as stream:
        stream.write(b"tamper")
    monkeypatch.setattr(G, "CACHE", cache)
    monkeypatch.setattr(G, "RACINE", tmp_path)

    with pytest.raises(ValueError, match="empreinte|MANIFESTE"):
        G.charger("candles_1h", "execution")


def test_chargeur_goal2_invalide_si_local_index_change(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    pd.DataFrame({"coin": ["BTC"], "t_ms": [G.SEGMENTS["execution"][0]], "c": [100.0]}).to_parquet(
        cache / "candles_1h.parquet"
    )
    index = _write_index(tmp_path)
    _write_valid_table_receipt(tmp_path, cache, "candles_1h")
    index.write_text(json.dumps({"shards": [{"shard": "new"}]}), encoding="utf-8")
    monkeypatch.setattr(G, "CACHE", cache)
    monkeypatch.setattr(G, "RACINE", tmp_path)

    with pytest.raises(ValueError, match="identité|MANIFESTE"):
        G.charger("candles_1h", "execution")


def test_chargeur_goal2_refuse_une_source_absente_de_local_index(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    parquet = cache / "candles_1h.parquet"
    pd.DataFrame({"coin": ["BTC"], "t_ms": [G.SEGMENTS["execution"][0]], "c": [100.0]}).to_parquet(
        parquet
    )
    _write_index(tmp_path)
    manifest = {**G.cache_manifest_header(tmp_path), "tables": {
        "candles_1h": G.cache_table_entry(
            parquet, source_shards=[{"shard": "missing.jsonl.gz", "sha256": "a" * 64}],
            parameters={},
        )}}
    G.write_cache_manifest(cache, manifest)
    monkeypatch.setattr(G, "CACHE", cache)
    monkeypatch.setattr(G, "RACINE", tmp_path)

    with pytest.raises(ValueError, match="LOCAL_INDEX"):
        G.charger("candles_1h", "execution")


def test_chargeur_goal2_accepte_un_parquet_avec_recu_valide(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    start = G.SEGMENTS["execution"][0]
    pd.DataFrame({"coin": ["BTC"], "t_ms": [start], "c": [100.0]}).to_parquet(
        cache / "candles_1h.parquet"
    )
    _write_index(tmp_path)
    _write_valid_table_receipt(tmp_path, cache, "candles_1h")
    monkeypatch.setattr(G, "CACHE", cache)
    monkeypatch.setattr(G, "RACINE", tmp_path)

    result = G.charger("candles_1h", "execution")

    assert result["coin"].tolist() == ["BTC"]


def test_convertir_ne_scane_que_les_shards_hashes_dans_local_index(tmp_path):
    from goal2_construire_cache import SCHEMA_BOUGIES, _ligne_bougie

    shard = tmp_path / "runtime" / "coffre_certifie" / "local" / "shards" / "candle"
    shard.mkdir(parents=True)
    payload = json.dumps({"coin": "BTC", "t_ms": 1, "c": 100.0}) + "\n"
    path = shard / "candles_1h.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        stream.write(payload)
    relative = path.relative_to(tmp_path).as_posix()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    _write_index(tmp_path, [{"famille": "candle", "shard": relative, "sha256": digest}])

    result = __import__("goal2_construire_cache").convertir(
        tmp_path, "candle", "candles_1h", tmp_path / "out.parquet", SCHEMA_BOUGIES,
        _ligne_bougie,
    )

    assert result["shards"] == 1
    assert result["source_shards"] == [{"shard": relative, "sha256": digest}]


def test_convertir_refuse_un_shard_dont_le_sha_ne_correspond_pas_a_local_index(tmp_path):
    from goal2_construire_cache import SCHEMA_BOUGIES, _ligne_bougie

    shard = tmp_path / "runtime" / "coffre_certifie" / "local" / "shards" / "candle"
    shard.mkdir(parents=True)
    path = shard / "candles_1h.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        stream.write(json.dumps({"coin": "BTC", "t_ms": 1, "c": 100.0}) + "\n")
    relative = path.relative_to(tmp_path).as_posix()
    _write_index(tmp_path, [{"famille": "candle", "shard": relative, "sha256": "0" * 64}])

    with pytest.raises(ValueError, match="exclus|aucun shard"):
        __import__("goal2_construire_cache").convertir(
            tmp_path, "candle", "candles_1h", tmp_path / "out.parquet", SCHEMA_BOUGIES,
            _ligne_bougie,
        )


def test_dedoublonnage_en_echec_preserve_le_parquet_precedent(tmp_path, monkeypatch):
    from goal2_construire_cache import dedoublonner

    parquet = tmp_path / "candles.parquet"
    pd.DataFrame({"coin": ["BTC", "BTC"], "t_ms": [1, 1], "c": [100.0, 100.0]}).to_parquet(parquet)
    before = hashlib.sha256(parquet.read_bytes()).hexdigest()

    def fail_write(*_args, **_kwargs):
        raise OSError("disque temporaire plein")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", fail_write)
    with pytest.raises(OSError, match="plein"):
        dedoublonner(parquet, ["coin", "t_ms"], ["coin", "t_ms"])
    assert hashlib.sha256(parquet.read_bytes()).hexdigest() == before


def test_reconstruction_partielle_sans_manifeste_est_refusee(tmp_path):
    from goal2_construire_cache import main

    _write_index(tmp_path)
    with pytest.raises(ValueError, match="manifeste Goal2 absent"):
        main(["--racine", str(tmp_path), "--seulement", "candles_1h"])


def test_reconstruction_refuse_les_noms_de_table_inconnus(tmp_path):
    from goal2_construire_cache import main

    with pytest.raises(ValueError, match="tables Goal2 inconnues"):
        main(["--racine", str(tmp_path), "--seulement", "not-a-table"])


def test_matrice_goal2_reconstruit_un_cache_sans_recu(tmp_path, monkeypatch):
    cache = tmp_path / "vaults_28j.npz"
    np.savez_compressed(cache, borne_ms=np.int64(M.BORNE_MS), vaults=np.array(["forged-cache"]))
    monkeypatch.setattr(M, "CACHE", cache)
    monkeypatch.setattr(G, "RACINE", tmp_path)
    (tmp_path / "runtime" / "coffre_certifie").mkdir(parents=True)
    (tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").write_text(
        json.dumps({"shards": []}), encoding="utf-8"
    )
    debut = (M.BORNE_MS // M.SEMAINE_MS) - 2
    courbes = {"vault-test": [(debut * M.SEMAINE_MS, 100.0, 0.0),
                              ((debut + 1) * M.SEMAINE_MS, 110.0, 10.0),
                              ((debut + 2) * M.SEMAINE_MS, 120.0, 20.0)]}
    appels = []

    def charger(_racine):
        appels.append(True)
        return courbes, {"shards": 1, "source_shards": [], "source_index_sha256": G._sha256_file(
            tmp_path / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json"
        )}

    monkeypatch.setattr(M, "charger_courbes", charger)

    matrice = M.matrice()

    assert appels == [True]
    assert matrice["vaults"].tolist() == ["vault-test"]
    assert M._cache_manifest_path().is_file()

    appels.clear()
    assert M.matrice()["vaults"].tolist() == ["vault-test"]
    assert appels == []

    with cache.open("ab") as stream:
        stream.write(b"tamper")
    assert M.matrice()["vaults"].tolist() == ["vault-test"]
    assert appels == [True]
