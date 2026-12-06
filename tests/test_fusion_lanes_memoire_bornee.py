"""La fusion des lanes cloud ne garde en mémoire que les identités des ARTEFACTS (5/12/2026).

Mesure du 5/12 : `telecharger_lanes_certifiees_github.py` chargeait l'identité de CHAQUE ligne du ruban local
(14,4 Go pour les transactions) dans un ensemble : 12,8 Go de mémoire, 1,2 Go libres pour les collecteurs. Les
lignes à ajouter ne peuvent venir que des artefacts (3 runs) : on retient leurs identités, puis on lit le ruban
local en flux en ne gardant que les identités qui leur correspondent. Même résultat, ligne pour ligne.
"""
from __future__ import annotations

import json
import sys
import tracemalloc
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
sys.path.insert(0, str(RACINE / "tools"))

import telecharger_lanes_certifiees_github as T  # noqa: E402

NOW = 1_800_000_000_000


def _trade(tid: int, *, price: float = 100.0) -> dict:
    return {"schema_version": "hypersmart.copy_vault_trades.v1", "coin": "BTC", "exchange_ts_ms": NOW - 9_000_000 + tid,
            "received_at_ms": NOW - 8_000_000 + tid, "price": price, "size": 1.5, "aggressor_side": "BUY",
            "hash": f"0x{tid:064x}", "tid": tid, "source": "HYPERLIQUID_TRADES_WS", "data_origin": "REAL_OBSERVED"}


def _ecrire(path: Path, lignes: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lignes), encoding="utf-8")


def test_la_fusion_ne_garde_pas_le_ruban_local_en_memoire(tmp_path: Path) -> None:
    local = tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl"
    _ecrire(local, [_trade(i) for i in range(60_000)])
    artefacts = tmp_path / "artefacts"
    _ecrire(artefacts / "run-1" / "market-shard-0" / "copy_vault_trades_lane.jsonl",
            [_trade(5), _trade(70_000), _trade(70_001), _trade(70_000)])
    tracemalloc.start()
    try:
        bilan = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)
        _courant, pic = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert bilan["ajoutees"] == 2 and bilan["doublons"] == 2 and bilan["lues"] == 4
    lignes = local.read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["tid"] for x in lignes[-2:]] == [70_000, 70_001]
    assert pic < 3 * 1024 * 1024, f"pic {pic / 1e6:.1f} Mo : le ruban local ne doit pas être tenu en mémoire"


def test_l_ordre_et_le_choix_des_lignes_ajoutees_sont_ceux_d_avant(tmp_path: Path) -> None:
    """Première occurrence de chaque identité absente du local, dans l'ordre des artefacts, octets d'origine."""
    local = tmp_path / "runtime" / "data" / "copy_vault_trades_lane.jsonl"
    _ecrire(local, [_trade(1), _trade(2, price=0.0), "pas du json"])   # tid 2 local INVALIDE : ne compte pas
    artefacts = tmp_path / "artefacts"
    b3 = json.dumps(_trade(3), separators=(",", ":"))
    _ecrire(artefacts / "run-2" / "s1" / "copy_vault_trades_lane.jsonl", [_trade(2), b3, _trade(1)])
    _ecrire(artefacts / "run-1" / "s0" / "copy_vault_trades_lane.jsonl", [b3, _trade(4), _trade(9, price=0.0)])
    bilan = T.fusionner_ruban(tmp_path, artefacts, "copy_vault_trades_lane.jsonl", now_ms=NOW)
    nouvelles = local.read_text(encoding="utf-8").splitlines()[3:]
    # fichiers d'artefacts lus dans l'ordre trié : run-1 puis run-2
    assert nouvelles == [b3, json.dumps(_trade(4)), json.dumps(_trade(2))]
    assert bilan["ajoutees"] == 3 and bilan["doublons"] == 2 and bilan["rejetees"] == 1
    assert bilan["raisons_rejet"]["doublon"] == 2
