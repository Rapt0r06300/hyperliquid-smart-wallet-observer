"""Paper-only, isolated OPEN/ADD eligibility comparison. No settlement or IO."""
from __future__ import annotations

from collections import Counter
import math

from hl_observer.backtesting import copy_vault_v21_frozen as frozen


def compare_eligibility(metaorders, books_by_coin, *, start_ms, end_ms,
                        minimum_leader_fill_notional_usd,
                        signed_depth_imbalance_minimum):
    """Use the same cohort scope/thresholds without editing the frozen ADD witness."""
    if type(start_ms) is not int or type(end_ms) is not int or not 0 < start_ms <= end_ms:
        raise ValueError("invalid experiment bounds")
    if (not math.isfinite(minimum_leader_fill_notional_usd)
            or minimum_leader_fill_notional_usd < 0
            or not math.isfinite(signed_depth_imbalance_minimum)
            or not -1 <= signed_depth_imbalance_minimum <= 1):
        raise ValueError("invalid experiment thresholds")
    lag = frozen.FROZEN_MAX_REFERENCE_LAG_MS
    kwargs = dict(start_ms=start_ms, end_ms=end_ms, max_reference_lag_ms=lag,
                  minimum_leader_fill_notional_usd=minimum_leader_fill_notional_usd,
                  signed_depth_imbalance_minimum=signed_depth_imbalance_minimum)
    gestures = {}
    audit = Counter()
    cohort = {"OPEN": [], "ADD": []}
    for row in metaorders:
        ts = frozen._strict_positive_int(row.get("signal_ts_ms"))
        if ts is None:
            audit["SIGNAL_TIMESTAMP_UNMEASURABLE"] += 1
            continue
        if not start_ms <= ts <= end_ms:
            audit["OUTSIDE_EXPERIMENT_BOUNDS"] += 1
            continue
        coin = row.get("coin")
        if not isinstance(coin, str) or not coin or coin not in books_by_coin or not books_by_coin[coin]:
            audit["BOOK_MARKET_MISSING"] += 1
            continue
        gesture = frozen._first_action(row)
        if gesture not in cohort:
            audit["OTHER_GESTURE"] += 1
            continue
        gestures.setdefault((ts // 86_400_000, coin), set()).add(gesture)
        cohort[gesture].append((ts // 86_400_000, coin, row))
    paired = sorted(k for k, v in gestures.items() if v == {"OPEN", "ADD"})
    base = {"paper_only": True, "capital_paper_usd": 100, "pnl_calculated": False,
            "execution_enabled": False, "full_day_coverage_verified": False,
            "common_day_markets": paired, "scope_audit": dict(audit)}
    if not paired or audit["SIGNAL_TIMESTAMP_UNMEASURABLE"]:
        return dict(base, status="REFUSED_UNMATCHED_OR_MALFORMED")
    paired_set = set(paired)
    rows = {g: [r for d, c, r in group if (d, c) in paired_set]
            for g, group in cohort.items()}
    add_candidates, add_audit = frozen._segment_candidates(rows["ADD"], books_by_coin, **kwargs)
    open_audit = Counter()
    prepared = []
    for raw in rows["OPEN"]:
        open_audit["SIGNALS_IN_SEGMENT"] += 1
        row = dict(raw)
        features = frozen._reference_depth_features(
            row, books_by_coin[row["coin"]], max_reference_lag_ms=lag)
        if features is None:
            open_audit["REFERENCE_DEPTH_FEATURE_UNMEASURABLE"] += 1
            continue
        imbalance, capacity = features
        row["signed_reference_depth_imbalance"] = imbalance
        row["reference_two_sided_capacity_usd"] = capacity
        notional = frozen._first_fill_notional_usd(row)
        if notional is not None:
            row["first_fill_leader_notional_usd"] = notional
        prepared.append((row, imbalance, notional))
    # Locally inject prepared features only for this candidate-only call; no monkeypatch,
    # no change to OPEN labels and no sharing cache with witness or actual settlement.
    open_candidates, open_audit = frozen._segment_candidates(
        rows["OPEN"], books_by_coin, **kwargs,
        prepared_cache={(start_ms, end_ms, lag): (prepared, dict(open_audit))})
    return dict(base, status="ELIGIBILITY_ONLY",
                counts={g: len(rs) for g, rs in rows.items()},
                eligibility_counts={"OPEN": len(open_candidates), "ADD": len(add_candidates)},
                audits={"OPEN": open_audit, "ADD": add_audit},
                candidate_identity={"OPEN": [r.get("metaorder_id") for r in open_candidates],
                                    "ADD": [r.get("metaorder_id") for r in add_candidates]})
