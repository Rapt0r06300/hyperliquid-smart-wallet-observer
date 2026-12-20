"""Replay technique rapide, en lecture seule. Sans raccordement au moteur actif."""
from __future__ import annotations

import argparse
from decimal import Decimal
import math
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from hl_observer.backtesting.copy_vault_book_index import figer_carnets, oublier_les_index
from hl_observer.backtesting.copy_vault_executable import execute_metaorder
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee

DELAI_MS, HORIZON_MS = 60_000, 120_000
MAX_BYTES = 64 * 1024**2

def select_slice(root: Path, label: str) -> Path:
    if re.fullmatch(r"t[0-9]+_[0-9]+_[0-9]+", label) is None:
        raise ValueError("Identifiant de tranche invalide")
    root = root.resolve(strict=True)
    path = (root / label).resolve(strict=True)
    if path.parent != root or not path.is_dir():
        raise ValueError("Tranche hors du corpus")
    return path

def checked_rows(path: Path, root: Path, expected: str) -> list:
    if path.resolve(strict=True).parent != root:
        raise ValueError("Fichier hors tranche")
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Tranche hors budget ; utiliser le lecteur normal")
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Empreinte des octets lus differente du manifeste")
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Tranche vide ou mal formee")
    return rows

def route(orders, books, *, index):
    oublier_les_index()
    start = time.perf_counter()
    try:
        by_market = {coin: figer_carnets(rows) for coin, rows in books.items()} if index else books
        decisions = [
            execute_metaorder(order, by_market.get(order["coin"], []), horizon_ms=HORIZON_MS,
                              copy_delay_ms=DELAI_MS, require_causal_books=True)
            for order in orders
        ]
        return decisions, time.perf_counter() - start
    finally:
        oublier_les_index()

def compare(orders, books):
    normal, normal_s = route(orders, books, index=False)
    fast, fast_s = route(orders, books, index=True)
    if decision_digest(fast) != decision_digest(normal):
        raise ValueError("Divergence ; aucun rapport rapide ne peut etre publie")
    return {"identical": True, "decisions": fast, "normal_s": normal_s, "indexed_s": fast_s}

def _typed(value):
    kind = type(value)
    if value is None:
        return ["none"]
    if kind is bool:
        return ["bool", value]
    if kind is int:
        return ["int", str(value)]
    if kind is str:
        return ["str", value]
    if kind is float and math.isfinite(value):
        return ["float", value.hex()]
    if kind is Decimal and value.is_finite():
        return ["decimal", str(value)]
    if kind in (list, tuple):
        return [kind.__name__, [_typed(x) for x in value]]
    if kind is dict and all(type(k) is str for k in value):
        return ["dict", [[k, _typed(value[k])] for k in sorted(value)]]
    raise ValueError(f"Champ de resultat non pris en charge : {kind.__name__}")

def decision_digest(decisions):
    payload = json.dumps(_typed(decisions), ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()

def guarded(orders, books, expected):
    if expected is None:
        return compare(orders, books)
    decisions, elapsed = route(orders, books, index=True)
    if decision_digest(decisions) != expected:
        # Keep the canonical output on a regression, but never silently overwrite its proof.
        normal, safe_s = route(orders, books, index=False)
        if decision_digest(normal) != expected:
            raise ValueError("Les deux voies divergent de la reference ; nouvelle parite necessaire")
        return {"identical": False, "decisions": normal, "normal_s": safe_s,
                "indexed_s": elapsed, "repli": "SORTIE_INDEXEE_DIVERGENTE"}
    return {"identical": True, "decisions": decisions, "indexed_s": elapsed, "preuve_reutilisee": True}

def proof_key(manifest):
    source_dir = ROOT / "src/hl_observer"
    paths = [Path(__file__), *sorted((source_dir / "backtesting").glob("*.py"))]
    for folder in ("config","economics","normalization"):
        paths.extend(sorted((source_dir / folder).glob("*.py")))
    payload = {
        "sources": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        "inputs": manifest,
        "params": [DELAI_MS, HORIZON_MS, True],
        "python": sys.version,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

def count_closed(decisions):
    return sum(
        reason == "LIQUIDATABLE_NET" and isinstance(trade, dict)
        and trade.get("liquidatable_net") is True
        and trade.get("paper_read_only") is True
        and trade.get("real_execution") is False
        for trade, reason in decisions
    )


def verify_shadow(d, manifest):
    path = d / "RECU_SHADOW.json"
    if path.resolve(strict=True).parent != d or path.stat().st_size>1024*1024:
        raise ValueError("Recu de reconstruction hors budget ou hors tranche")
    raw=path.read_bytes()
    receipt=json.loads(raw)
    if (hashlib.sha256(raw).hexdigest()!=manifest.get("sha256_recu_shadow")
            or manifest.get("shadow_only") is not True or manifest.get("pnl_proof") is not False
            or receipt.get("schema")!="alina.shadow_l2_receipt.v1" or receipt.get("shadow_only") is not True
            or receipt.get("pnl_proof") is not False or not receipt.get("raw_sha256")
            or any(not isinstance(sha,str) or not re.fullmatch(r"[a-f0-9]{64}",sha) for sha in receipt["raw_sha256"])
            or receipt.get("shadow_book_sha256")!=manifest.get("sha256_carnets")
            or receipt.get("metaorders_sha256")!=manifest.get("sha256_metaordres")):
        raise ValueError("Recu de reconstruction absent ou divergent")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tranche")
    parser.add_argument("--mode", choices=("auto","verifier","normal"), default="auto")
    parser.add_argument("--reconstruit", action="store_true", help="Tranche scellee isolee ; technique uniquement")
    a = parser.parse_args()
    base = "runtime/diagnostics/replay-tranches-dot" if a.reconstruit else "runtime/labo_phase1"
    d = select_slice(ROOT / base, a.tranche)
    for name in ("MANIFESTE.json","metaordres.jsonl","carnets.jsonl"):
        path = d / name
        if path.resolve(strict=True).parent != d or path.stat().st_size > MAX_BYTES:
            raise ValueError("Fichier hors tranche ou hors budget")
    manifest = verifier_tranche_preparee(d)
    if not all(manifest.get(k) for k in ("sha256_carnets","sha256_metaordres")):
        raise ValueError("Manifeste incomplet")
    receipt = verify_shadow(d, manifest) if a.reconstruit else None
    orders = checked_rows(d / "metaordres.jsonl", d, manifest["sha256_metaordres"])
    books = {}
    for block in checked_rows(d / "carnets.jsonl", d, manifest["sha256_carnets"]):
        coin, rows = block["coin"], block["carnets"]
        if coin in books or not isinstance(rows, list) or any(row.get("coin") != coin for row in rows):
            raise ValueError("Identite carnet incoherente")
        books[coin] = rows
    key = proof_key(manifest) if a.mode == "auto" else None
    target = ROOT / "runtime/diagnostics" / f"labo-rapide-preuve-{key}.json" if key else None
    cache_exists = target is not None and target.exists()
    if a.mode == "auto":
        expected = None
        if cache_exists:
            if target.is_symlink() or target.stat().st_size>1024:
                raise ValueError("Recu de parite invalide")
            saved = json.loads(target.read_bytes())
            expected = saved.get("decisions_sha256")
            if saved.get("key") != key or not isinstance(expected,str) or not re.fullmatch(r"[a-f0-9]{64}",expected):
                raise ValueError("Recu de parite invalide")
        record = guarded(orders, books, expected)
        decisions = record.pop("decisions")
    elif a.mode == "verifier":
        record = compare(orders, books)
        decisions = record.pop("decisions")
    else:
        decisions, elapsed = route(orders, books, index=False)
        record = {"identical": None, "normal_s": elapsed}
    if verifier_tranche_preparee(d) != manifest:
        raise ValueError("Source modifiee pendant la lecture")
    proof = decision_digest(decisions)
    if receipt and (verify_shadow(d,manifest)!=receipt or proof!=receipt["decisions_sha256"]):
        raise ValueError("La tranche reconstruite ne reproduit plus sa preuve")
    if key and proof_key(manifest) != key:
        raise ValueError("Moteur modifie pendant la comparaison")
    if target and not cache_exists and record.get("identical") is True:
        try:
            with target.open("x", encoding="utf-8") as f:
                json.dump({"key":key, "decisions_sha256":proof},f)
        except FileExistsError:
            pass
    record.update(tranche=d.name, mode=a.mode, source_sha256={k:manifest[k] for k in ("sha256_carnets","sha256_metaordres")},
                  decisions_sha256=proof, signaux=len(decisions), marches=len(books),
                  motifs=dict(Counter(reason or "EXECUTION" for _,reason in decisions)),
                  closed=count_closed(decisions),
                  production_active=False, pnl_proven=False, shadow_only=a.reconstruit)
    print(json.dumps(record, sort_keys=True, ensure_ascii=True))

if __name__ == "__main__":
    main()
