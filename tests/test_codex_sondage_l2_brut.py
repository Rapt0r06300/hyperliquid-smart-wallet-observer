from tools.codex_etude_reconstitution_l2 import _reference, indexer
from tools.codex_sondage_l2_brut import ajouter, utile


def test_fenetres_inclusives_sans_reference_future():
    assert utile(5_000, [10_000])
    assert not utile(4_999, [10_000])
    assert utile(10_000, [10_000])
    assert not utile(10_001, [10_000])


def test_copies_exactes_deduplication_sans_effacer_les_versions():
    lignes = {}
    brut = {"coin": "ETH", "received_at_ms": 10_000, "connection_id": "native", "bid": 99}
    assert ajouter(lignes, brut, 10_000, "shard-a:1")
    assert not ajouter(lignes, dict(reversed(list(brut.items()))), 10_000, "shard-b:2")
    assert _reference(indexer(list(lignes.values())), 10_001, 5_000)["source_line"] == "shard-a:1"
    assert ajouter(lignes, {**brut, "bid": 98}, 10_000, "shard-c:3")
    assert _reference(indexer(list(lignes.values())), 10_001, 5_000) is None
import hashlib
import json

import pytest

from tools import codex_sondage_l2_brut as sondage


@pytest.fixture
def coffre_local(tmp_path, monkeypatch):
    tranche = tmp_path / "tranche"
    tranche.mkdir()
    (tranche / "metaordres.jsonl").write_text(json.dumps({
        "coin": "ETH", "signal_ts_ms": 30_000, "direction": 1,
        "causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT",
        "signal_source": "LIVE_WS",
    }) + "\n", encoding="utf-8")
    (tranche / "carnets.jsonl").write_text('{"coin":"ETH","carnets":[]}\n', encoding="utf-8")
    lignes = [{"coin": "ETH", "exchange_ts_ms": t - 1, "received_at_ms": t,
               "causal_observation": True, "data_origin": "REAL_OBSERVED",
               "source": "HYPERLIQUID_L2_WS", "connection_id": "native", "l2_gap_epoch": 1,
               "bids5": [[99, 10]], "asks5": [[101, 10]]} for t in (20_000, 30_000)]
    shard = tmp_path / "book.jsonl"
    shard.write_text("".join(json.dumps(ligne) + "\n" for ligne in lignes), encoding="utf-8")
    index = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({"tier": "LOCAL", "shards": [{
        "famille": "book_l2", "shard": "book.jsonl", "coins": ["ETH"],
        "ts_min_ms": 19_999, "ts_max_ms": 29_999, "octets": shard.stat().st_size,
        "sha256": hashlib.sha256(shard.read_bytes()).hexdigest(),
    }]}), encoding="utf-8")
    monkeypatch.setattr(sondage, "verifier_tranche_preparee", lambda _: {"fixture": True})
    return tmp_path, tranche, shard


def test_sondage_local_lit_les_references_brutes_verifiees(coffre_local):
    racine, tranche, _ = coffre_local
    resultat = sondage.sonder(racine, tranche, budget_octets=100_000)
    assert resultat["preuve_economique"] is False
    assert resultat["classifications"] == [{"prepare": "HISTORIQUE_INSUFFISANT", "brut": "AUTRE", "n": 1}]


def test_sondage_refuse_budget_et_shard_altere(coffre_local):
    racine, tranche, shard = coffre_local
    with pytest.raises(ValueError, match="budget"):
        sondage.sonder(racine, tranche, budget_octets=1)
    shard.write_bytes(shard.read_bytes() + b" ")
    with pytest.raises(ValueError, match="empreinte"):
        sondage.sonder(racine, tranche, budget_octets=100_000)


def test_sondage_refuse_absence_locale_sans_recuperation(coffre_local):
    racine, tranche, shard = coffre_local
    shard.unlink()
    with pytest.raises(ValueError, match="absent"):
        sondage.sonder(racine, tranche, budget_octets=100_000)
