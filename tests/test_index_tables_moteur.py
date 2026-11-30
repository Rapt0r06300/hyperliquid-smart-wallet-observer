"""Index des tables du moteur : metadonnees seulement, la plus recente lisible, une table cassee signalee."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import index_tables_moteur as I  # noqa: E402


def test_l_index_decrit_sans_lire_et_designe_la_plus_recente_lisible(tmp_path):
    d = tmp_path / I.CACHE
    d.mkdir(parents=True)
    pd.DataFrame({"jour": [20400, 20410, 20405], "x": [1.0, 2.0, 3.0]}).to_parquet(d / "table_a.parquet", index=False)
    (d / "table_a.json").write_text(json.dumps({"extra": {"sources": "sources-v5"}}), encoding="utf-8")
    pd.DataFrame({"jour": [20420], "x": [1.0]}).to_parquet(d / "table_b.parquet", index=False)
    (d / "table_c.parquet").write_bytes(b"pas un parquet")
    os.utime(d / "table_a.parquet", (1, 1_000))
    os.utime(d / "table_b.parquet", (1, 2_000))
    os.utime(d / "table_c.parquet", (1, 3_000))                       # la plus recente est cassee
    index = I.indexer(tmp_path)
    par_nom = {t["fichier"]: t for t in index["tables"]}
    assert par_nom["table_a.parquet"]["lignes"] == 3
    assert (par_nom["table_a.parquet"]["jour_min"], par_nom["table_a.parquet"]["jour_max"]) == (20400, 20410)
    assert par_nom["table_a.parquet"]["sources"] == "sources-v5" and par_nom["table_b.parquet"]["recu"] is False
    assert "illisible" in par_nom["table_c.parquet"]                  # signalee, pas ignoree
    assert index["courante"] == "table_b.parquet"                     # la plus recente LISIBLE
    assert I.table_courante(tmp_path) == d / "table_b.parquet"
    assert json.loads((d / I.INDEX).read_text(encoding="utf-8"))["courante"] == "table_b.parquet"
