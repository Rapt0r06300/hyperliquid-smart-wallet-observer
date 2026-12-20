"""Compare archival Hyperliquid trades by native tid, never infer continuity."""
from decimal import Decimal
import hashlib
import json


def plan_native_ticks(existing, archive, *, coin, start_ms, end_ms, source_sha256):
    """Bounds are half-open. Inputs must be normalized native Hyperliquid ticks."""
    if (type(start_ms) is not int or type(end_ms) is not int
            or not 0 < start_ms < end_ms <= start_ms + 3_600_000
            or not isinstance(coin, str) or not coin):
        raise ValueError("invalid bounded scope")
    if len(source_sha256) != 64 or any(c not in "0123456789abcdef" for c in source_sha256):
        raise ValueError("expected verified archive SHA-256")

    def index(rows, origins):
        result = {}
        for r in rows:
            tid, ts = r.get("tid"), r.get("exchange_ts_ms")
            if (r.get("coin") != coin or type(tid) is not int or tid <= 0
                    or type(ts) is not int or not start_ms <= ts < end_ms
                    or r.get("source") not in origins or r.get("aggressor_side") not in {"BUY", "SELL"}):
                raise ValueError("invalid native trade")
            facts = tuple(Decimal(str(r[k])) for k in ("price", "size"))
            if not all(x.is_finite() and x > 0 for x in facts):
                raise ValueError("invalid price or size")
            key = (ts, r["aggressor_side"], *facts)
            if tid in result and result[tid] != key:
                raise ValueError("conflicting duplicate tid")
            result[tid] = key
        return result

    current = index(existing, {"HYPERLIQUID_TRADES_WS", "EXTERNE_CRYPTOHFTDATA"})
    reference = index(archive, {"EXTERNE_CRYPTOHFTDATA"})
    if not reference:
        raise ValueError("empty source cannot prove anything")
    common = current.keys() & reference.keys()
    if any(current[k] != reference[k] for k in common):
        raise ValueError("native trade conflicts across sources")
    ids = sorted(reference.keys() - current.keys())
    supplement = []
    for tid in ids:
        ts, side, price, size = reference[tid]
        supplement.append({"coin": coin, "tid": tid, "exchange_ts_ms": ts, "aggressor_side": side,
                           "price": str(price), "size": str(size), "source": "EXTERNE_CRYPTOHFTDATA",
                           "archive_sha256": source_sha256, "causal_observation": False})
    return {"archive_ids": len(reference), "matched_ids": len(common), "existing_only_ids": len(current.keys()-reference.keys()),
            "supplement": supplement, "native_id_digest": hashlib.sha256(json.dumps(ids).encode()).hexdigest(),
            "continuity_proven": False, "local_reception_recovered": False}
