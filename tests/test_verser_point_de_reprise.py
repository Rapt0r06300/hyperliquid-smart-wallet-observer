"""9/12/2026 — 24 757 exécutions RÉELLES (récupérées auprès d'Hyperliquid, 3 vaults, 14 → 27/10) n'existaient plus que
dans le point de reprise d'un ancien constructeur d'épisodes (``copy_vault_episode_stream_checkpoint.json.sqlite3``,
30/10) : aucune ligne du coffre ne portait leur numéro de transaction. « On invente pas on rattrape ! » : l'outil verse
les SEULES absentes, une fois, annotées, dans un ruban de transit que le Certificateur scelle ; la base n'est jamais
modifiée.

Verrouille :
- seules les exécutions dont l'identité manque au coffre sont versées, avec leur provenance ;
- le ruban est reconnu ``fills_backfill`` par le Certificateur ;
- ``--plan`` n'écrit rien ; un second passage avant le scellement ne verse rien en double ;
- la base est notée « source versée » au recensement.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import prouver_scellement as P  # noqa: E402
import verser_point_de_reprise as V  # noqa: E402

from hl_observer.datasets import coffre_certifie as C  # noqa: E402

NOW = 1_795_000_000_000


def _fill(i: int) -> dict:
    return {"coin": "HYPE", "dir": "Open Long", "dir_raw": "Open Long", "hash": f"0x{i:064x}", "oid": 1000 + i,
            "px": 80.0 + i, "side_raw": "B", "fill_side": "BUY", "signe": 1, "source": "REST_BACKFILL",
            "start_position": 10.0, "start_position_raw": "10.0", "sz": 1.5, "tid": 5000 + i, "ts_ms": NOW - 100_000 + i,
            "vault": "0x654016a8c9fcf0c4cb7ed6078aba21f7f399f7b7"}


def _base(root: Path, fills: list[dict]) -> None:
    p = root / V.BASE
    p.parent.mkdir(parents=True, exist_ok=True)
    cx = sqlite3.connect(p)
    cx.execute("CREATE TABLE fill_rows (seq INTEGER PRIMARY KEY, vault TEXT NOT NULL, coin TEXT NOT NULL, "
               "ts_ms INTEGER NOT NULL, identity TEXT NOT NULL, payload TEXT NOT NULL)")
    cx.executemany("INSERT INTO fill_rows VALUES (?,?,?,?,?,?)",
                   [(i, f["vault"], f["coin"], f["ts_ms"], "x", json.dumps(f)) for i, f in enumerate(fills)])
    cx.commit()
    cx.close()


def _coffre(root: Path, fills: list[dict], direct: list[dict] | None = None) -> None:
    """Coffre de test : ``fills`` dans fills_backfill, ``direct`` dans fills_forward."""
    lots = []
    for famille, source, lignes in (("fills_backfill", "REST_BACKFILL", fills),
                                    ("fills_forward", "LIVE_WS", direct or [])):
        rel = f"runtime/coffre_certifie/local/shards/{famille}/lot__vault_fills.jsonl.gz"  # zstd-ok: coffre de test
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(p, "wt", encoding="utf-8") as g:  # zstd-ok: fragment de test
            for f in lignes:
                norm, _decision, _raison = C.certifier_record(f, famille=famille, source=source, now_ms=NOW)
                g.write(json.dumps(norm) + "\n")
        lots.append({"famille": famille, "shard": rel, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                     "deposes": len(lignes), "ts_min_ms": NOW - 200_000, "ts_max_ms": NOW, "coins": ["HYPE"]})
    (root / P.INDEX).write_text(json.dumps({"shards": lots}), encoding="utf-8")


def _rubans(root: Path) -> list[Path]:
    return sorted(c for prefixe in V.PREFIXES.values() for c in (root / P.HISTOIRE).glob(prefixe + "*"))


def test_seules_les_executions_absentes_du_coffre_sont_versees_une_fois(tmp_path: Path) -> None:
    fills = [_fill(i) for i in range(10)]
    assert all(C.certifier_record(f, famille="fills_backfill", source="REST_BACKFILL", now_ms=NOW)[1] != C.QUARANTAINE
               for f in fills)
    _base(tmp_path, fills)
    _coffre(tmp_path, fills[:6])
    assert V.main(["--racine", str(tmp_path), "--now-ms", str(NOW), "--plan"]) == 0
    assert not _rubans(tmp_path), "--plan n'écrit rien"
    assert V.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    (ruban,) = _rubans(tmp_path)
    assert C.detecter_famille(ruban.name)[0] == "fills_backfill"
    with gzip.open(ruban, "rt", encoding="utf-8") as g:  # zstd-ok: ruban de transit écrit en gzip par l'outil
        versees = [json.loads(x) for x in g]
    assert sorted(x["tid"] for x in versees) == [5006, 5007, 5008, 5009]
    assert all(x.get(V.MARQUE, {}).get("outil") == "tools/verser_point_de_reprise.py" for x in versees)
    assert V.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert len(_rubans(tmp_path)) == 1, "en attente du Certificateur : rien n'est versé en double"


def test_une_execution_deja_dans_l_autre_famille_n_est_pas_versee_et_le_direct_va_dans_le_direct(
        tmp_path: Path) -> None:
    """9/12/2026 : le point de reprise garde aussi 637 exécutions du DIRECT (``LIVE_WS``). L'identité d'un fill est la
    même dans les deux familles : comparer à fills_backfill seul les versait en double de fills_forward."""
    rest = [_fill(i) for i in range(4)]
    direct = [{**_fill(10 + i), "source": "LIVE_WS", "received_at_ms": NOW - 50_000 + i} for i in range(3)]
    _base(tmp_path, rest + direct)
    # rest[1] déjà au coffre, mais dans fills_forward (avec son heure de réception, comme toute ligne du direct)
    _coffre(tmp_path, rest[:1], direct=[{**rest[1], "received_at_ms": NOW - 60_000}, direct[0]])
    assert V.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    versees: dict[str, list[int]] = {}
    for ruban in _rubans(tmp_path):
        with gzip.open(ruban, "rt", encoding="utf-8") as g:  # zstd-ok: ruban de transit écrit en gzip par l'outil
            versees[C.detecter_famille(ruban.name)[0]] = sorted(json.loads(x)["tid"] for x in g)
    assert versees == {"fills_backfill": [5002, 5003], "fills_forward": [5011, 5012]}
    assert V.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert len(_rubans(tmp_path)) == 2, "en attente du Certificateur : rien n'est versé en double"


def test_la_base_n_est_jamais_modifiee(tmp_path: Path) -> None:
    _base(tmp_path, [_fill(i) for i in range(3)])
    _coffre(tmp_path, [])
    avant = (tmp_path / V.BASE).read_bytes()
    assert V.main(["--racine", str(tmp_path), "--now-ms", str(NOW)]) == 0
    assert (tmp_path / V.BASE).read_bytes() == avant


def test_la_base_est_notee_source_versee_au_recensement() -> None:
    motif = C.motif_non_certifie("copy_vault_episode_stream_checkpoint.json.sqlite3")
    assert motif is not None and motif[0] == "SOURCE_VERSEE" and "verser_point_de_reprise" in motif[1]
