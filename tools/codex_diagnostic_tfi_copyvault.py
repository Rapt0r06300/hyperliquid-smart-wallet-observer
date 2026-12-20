"""Diagnostic borné du trade-flow de marché autour d'ADD externes, strictement exploratoire."""
from __future__ import annotations

import argparse
import bisect
import gzip
import hashlib
import heapq
import json
import math
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting.copy_vault_carnet_validation import validate_complete_causal_l2  # noqa: E402
from hl_observer.backtesting.copy_vault_labo_deux_phases import verifier_tranche_preparee  # noqa: E402
from hl_observer.backtesting.lecteur_telechargements import LecteurTelechargements  # noqa: E402

FENETRES_MS = (30_000, 120_000)
HORIZONS_MS = (30_000, 120_000)
TOLERANCE_CARNET_MS = 15_000


def _sources() -> dict[str, str]:
    fichiers = (
        "src/hl_observer/backtesting/copy_vault_labo_deux_phases.py",
        "src/hl_observer/backtesting/copy_vault_carnet_validation.py",
        "src/hl_observer/backtesting/lecteur_telechargements.py",
        "tools/rattrapage_trous.py",
    )
    return {f: hashlib.sha256((RACINE / f).read_bytes()).hexdigest() for f in fichiers}


def _selectionner(tranche: Path, limite: int, signal_min_ms: int) -> list[dict]:
    if type(limite) is not int or not 1 <= limite <= 200 or type(signal_min_ms) is not int:
        raise ValueError("budget ou borne temporelle invalide")

    def candidats():
        with (tranche / "metaordres.jsonl").open(encoding="utf-8") as flux:
            for line in flux:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("action") != "ADD" or row.get("signal_source") != "TELECHARGE_RECU_EXTERNE":
                    continue
                if type(row.get("signal_ts_ms")) is not int or not row.get("metaorder_id"):
                    raise ValueError("identité ou horodatage du signal invalide")
                if row["signal_ts_ms"] >= signal_min_ms:
                    yield row

    rows = heapq.nsmallest(limite, candidats(), key=lambda r: (r["signal_ts_ms"], r["metaorder_id"]))
    if len({r["metaorder_id"] for r in rows}) != len(rows):
        raise ValueError("métaordre dupliqué")
    if len(rows) != limite:
        raise ValueError("pas assez de signaux après la borne préenregistrée")
    return rows


def _trades_marche(compact: Path, coins: set[str], debut_ms: int, fin_ms: int,
                   expected_sha: str) -> dict[str, list[tuple[int, int, int, Decimal]]]:
    lecteur = LecteurTelechargements(RACINE, vaults=[])
    flux = lecteur._ouvrir_compacte(compact)
    verified_sha = lecteur._compacts[compact][1]
    pf = pq.ParquetFile(flux)
    required = {"symbol", "event_time", "received_time", "price", "quantity", "is_buyer_maker"}
    if not required.issubset(pf.schema_arrow.names):
        raise ValueError("schéma du flux trade incomplet")
    result: dict[str, list[tuple[int, int, int, Decimal]]] = defaultdict(list)
    fields = ["symbol", "event_time", "received_time", "price", "quantity", "is_buyer_maker"]
    allowed = pa.array(sorted(coins), type=pa.string())
    batch_size = 65_536
    try:
        for batch in pf.iter_batches(batch_size=batch_size, columns=fields):
            tab = pa.Table.from_batches([batch])
            mask = pc.and_kleene(
                pc.is_in(tab.column("symbol"), value_set=allowed),
                pc.and_kleene(pc.greater_equal(tab.column("event_time"), debut_ms),
                              pc.and_kleene(pc.less_equal(tab.column("event_time"), fin_ms),
                                            pc.less_equal(tab.column("received_time"), fin_ms * 1_000_000))),
            )
            chosen = tab.filter(mask)
            for row in chosen.to_pylist():
                coin, evt, recv_ns = row["symbol"], row["event_time"], row["received_time"]
                if (type(evt) is not int or type(recv_ns) is not int or recv_ns < evt * 1_000_000
                        or type(row["is_buyer_maker"]) is not bool):
                    raise ValueError("horloge ou sens du trade invalide")
                try:
                    px, qty = Decimal(row["price"]), Decimal(row["quantity"])
                except (InvalidOperation, TypeError, ValueError):
                    raise ValueError("prix ou quantité de trade invalide") from None
                notional = px * qty
                if not px.is_finite() or not qty.is_finite() or px <= 0 or qty <= 0 or not notional.is_finite():
                    raise ValueError("valeur non finie ou non positive dans le flux trade")
                # Le dépôt traduit is_buyer_maker=True en vendeur agressif dans le rattrapage canonique.
                signed = -1 if row["is_buyer_maker"] else 1
                result[coin].append((evt, recv_ns // 1_000_000, signed, notional))
    finally:
        lecteur.prendre_les_empreintes()
    if verified_sha != expected_sha:
        raise ValueError("empreinte du compacté différente du préengagement")
    return {coin: sorted(rows) for coin, rows in result.items()}


def _feature(rows: list[tuple[int, int, int, Decimal]], signal_ms: int, direction: int, window: int) -> dict:
    eligible = [r for r in rows if signal_ms - window < r[0] <= signal_ms and r[1] <= signal_ms]
    buys = sum((n for _t, _r, s, n in eligible if s > 0), Decimal(0))
    sells = sum((n for _t, _r, s, n in eligible if s < 0), Decimal(0))
    total = buys + sells
    if not total:
        return {"fenetre_ms": window, "trades": 0, "imbalance": None, "concordant": None}
    imbalance = float((buys - sells) / total)
    if not math.isfinite(imbalance):
        raise ValueError("imbalance non finie")
    return {"fenetre_ms": window, "trades": len(eligible), "imbalance": imbalance,
            "concordant": (1 if imbalance > 0 else -1) == direction if imbalance else None}


def _milieu(row: dict, cutoff: int) -> float | None:
    preuve = validate_complete_causal_l2(row, as_of_ms=cutoff)
    if preuve.get("status") != "PROVEN":
        return None
    mid = (float(row["bid"]) + float(row["ask"])) / 2
    return mid if math.isfinite(mid) and mid > 0 else None


def _markout(rows: list[dict], signal_ms: int, direction: int, horizon: int) -> dict:
    times = [r["ts_ms"] for r in rows]
    i = bisect.bisect_right(times, signal_ms) - 1
    if i < 0:
        return {"markout": None, "reason": "NO_REFERENCE"}
    ref = rows[i]
    if signal_ms - ref["ts_ms"] > TOLERANCE_CARNET_MS or _milieu(ref, signal_ms) is None:
        return {"markout": None, "reason": "STALE_OR_INVALID_REFERENCE"}
    j = bisect.bisect_left(times, signal_ms + horizon)
    if j >= len(rows):
        return {"markout": None, "reason": "NO_FUTURE_BOOK"}
    future = rows[j]
    if future["ts_ms"] - signal_ms - horizon > TOLERANCE_CARNET_MS:
        return {"markout": None, "reason": "STALE_FUTURE_BOOK"}
    if (future.get("l2_gap_epoch") != ref.get("l2_gap_epoch")
            or future.get("connection_id") != ref.get("connection_id")):
        return {"markout": None, "reason": "CONNECTION_OR_GAP_CHANGED"}
    start, end = _milieu(ref, signal_ms), _milieu(future, signal_ms + horizon + TOLERANCE_CARNET_MS)
    if start is None or end is None:
        return {"markout": None, "reason": "INVALID_FUTURE_BOOK"}
    return {"markout": direction * (end / start - 1.0), "reason": "OK"}


def _summary(values: list[float]) -> dict:
    return {"n": len(values), "mean": sum(values) / len(values) if values else None,
            "median": sorted(values)[len(values) // 2] if values else None}


def mesurer(tranche: Path, compact: Path, config: dict) -> dict:
    manifeste = verifier_tranche_preparee(tranche)
    if (manifeste["source_du_corpus"] != "TELECHARGEMENTS"
            or manifeste["sha256_metaordres"] != config["sha256_metaordres"]
            or manifeste["sha256_carnets"] != config["sha256_carnets"]):
        raise ValueError("tranche téléchargée incompatible avec le préengagement")
    with gzip.open(compact.with_suffix(".manifeste.json.gz"), "rt", encoding="utf-8") as flux:
        preuve = json.load(flux)
    if preuve.get("palier") != "EXTERNE" or preuve.get("jamais_safe") is not True:
        raise ValueError("la source n'est pas déclarée externe exploratoire")
    if preuve.get("parquet_sha256") != config["sha256_trades"]:
        raise ValueError("flux trade différent du préengagement")
    signaux = _selectionner(tranche, config["limite"], config["signal_min_ms"])
    coins = {x["coin"] for x in signaux}
    bas, haut = min(x["signal_ts_ms"] for x in signaux), max(x["signal_ts_ms"] for x in signaux)
    trades = _trades_marche(compact, coins, bas - max(FENETRES_MS), haut, config["sha256_trades"])
    books: dict[str, list[dict]] = defaultdict(list)
    with (tranche / "carnets.jsonl").open(encoding="utf-8") as flux:
        for line in flux:
            block = json.loads(line)
            if block["coin"] not in coins:
                continue
            if any(row.get("coin") != block["coin"] for row in block["carnets"]):
                raise ValueError("identité de carnet incohérente")
            books[block["coin"]].extend(block["carnets"])
    for rows in books.values():
        rows.sort(key=lambda r: r["ts_ms"])
    per_signal = []
    for signal in signaux:
        coin, t, direction = signal["coin"], signal["signal_ts_ms"], signal["direction"]
        per_signal.append({"metaorder_id": signal["metaorder_id"], "coin": coin, "signal_ts_ms": t,
                           "features": [_feature(trades.get(coin, []), t, direction, w) for w in FENETRES_MS],
                           "markouts": {str(h): _markout(books.get(coin, []), t, direction, h) for h in HORIZONS_MS}})
    aggregate = {}
    for w in FENETRES_MS:
        fs = [s["features"][FENETRES_MS.index(w)] for s in per_signal]
        for h in HORIZONS_MS:
            vals = [(s, s["markouts"][str(h)]["markout"]) for s in per_signal
                    if s["markouts"][str(h)]["markout"] is not None]
            aligned = [v for s, v in vals if s["features"][FENETRES_MS.index(w)]["concordant"] is True]
            opposed = [v for s, v in vals if s["features"][FENETRES_MS.index(w)]["concordant"] is False]
            aggregate[f"flow_{w}_horizon_{h}"] = {
                "signals_with_flow": sum(f["imbalance"] is not None for f in fs),
                "flow_concordant": sum(f["concordant"] is True for f in fs),
                "flow_opposed": sum(f["concordant"] is False for f in fs),
                "markout_all": _summary([v for _, v in vals]),
                "markout_concordant": _summary(aligned), "markout_opposed": _summary(opposed),
            }
    if verifier_tranche_preparee(tranche) != manifeste:
        raise ValueError("tranche modifiée pendant le diagnostic")
    return {"signals": len(signaux), "coins": len(coins), "market_trades": sum(map(len, trades.values())),
            "aggregates": aggregate, "observations": per_signal,
            "safe_certified": False, "replay_coverage_proven": False, "economic_proof": False,
            "limits": ["Échantillon chronologique borné et non indépendant.",
                       "Markout au milieu du carnet, sans simulation d'exécution ni coûts.",
                       "Données téléchargées externes, jamais admises comme SAFE ou forward local."]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tranche", type=Path)
    p.add_argument("compact", type=Path)
    p.add_argument("--predeclaration", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    args = p.parse_args()
    raw = args.predeclaration.read_bytes()
    config = json.loads(raw)
    sources = _sources()
    if (config.get("outil_sha256") != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            or config.get("sources_sha256") != sources):
        raise ValueError("outil ou sources modifiés depuis le préengagement")
    report = mesurer(args.tranche, args.compact, config)
    if _sources() != sources:
        raise ValueError("sources modifiées pendant le diagnostic")
    report.update({"mode": "EXPLORATORY_EXTERNAL", "predeclaration_sha256": hashlib.sha256(raw).hexdigest(),
                   "sources_sha256": sources, "trade_file_sha256": config["sha256_trades"]})
    with args.sortie.open("x", encoding="utf-8") as flux:
        json.dump(report, flux, ensure_ascii=False, indent=2, allow_nan=False)
        flux.write("\n")
    print(json.dumps({"signals": report["signals"], "market_trades": report["market_trades"],
                      "aggregates": report["aggregates"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
