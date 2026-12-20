"""Offline Copy-Vault Discovery tournament on canonical PAPER replay rows.

The tournament ranks causal, pre-outcome filters on the same executable trades and
cost model. It is TRAIN-only and can never emit a freeze verdict. Missing feature
surfaces fail closed so an attractive PnL cannot hide unavailable causal evidence.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal, localcontext
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_executable import PaperPortfolioLedger
from hl_observer.backtesting.copy_vault_protocol import (
    MAX_GROSS_EXPOSURE_USD,
    MAX_OPEN_POSITIONS,
    NOTIONAL_USD,
    RUNTIME_PAPER_MAX_POSITION_USD,
)
from hl_observer.backtesting.train_statistics import summarize_train_rows
from hl_observer.economics.numeric import (
    USD_RECONCILIATION_ABS_TOLERANCE,
    decimal_difference,
    decimal_sum,
    decimal_value,
)
from hl_observer.simulation.economic_objective import STARTING_CAPITAL_USD

ROOT = Path(__file__).resolve().parents[1]
RAW_REPORT = ROOT / "runtime" / "reports" / "economic_campaigns" / "raw" / "copy_vault.json"

MECHANISM_FEATURES = {
    "EXIT_HAZARD": "feature_exit_hazard",
    "INDEPENDENT_CONSENSUS": "feature_independent_consensus",
    "BURST_ACCELERATION": "feature_burst_acceleration_hz_per_s",
    "EXECUTION_EFFICIENCY": "feature_execution_efficiency",
    "CAPACITY_SLACK": "feature_signal_capacity_slack",
    "L2_STATE_INTERACTION": "feature_l2_state_quality",
    "DEVIATION_REENTRY": "feature_price_deviation_reentry",
    "CROSS_VENUE_ANTICIPATION": "feature_cross_venue_lead_ms",
    "TOXICITY_VETO": "feature_adverse_selection",
    "ROTATION_FLOW": "feature_rotation",
    "REGIME_PERSISTENCE": "feature_regime_persistence",
    "NET_EXPOSURE_IMBALANCE": "feature_net_exposure_imbalance",
    "FUNDING_CONTEXT": "feature_funding_context",
}
DISABLED_MECHANISMS = frozenset({"CROSS_VENUE_ANTICIPATION"})

_CACHE: tuple[
    tuple[int, int, str],
    tuple[tuple[str, int, int, int, int, int], ...] | None,
    list[dict[str, Any]],
    tuple[str | None, int | None],
] | None = None


def _number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _economic_row_is_valid(row: Mapping[str, Any]) -> bool:
    """Return whether a row is safe to use in an economic summary.

    Missing values must not silently become zero: that would turn an incomplete
    observation into apparently measured PnL, cost, or ROI.  Timestamps are
    checked here as well because the summary and its day count depend on them.
    """

    timestamp = row.get("signal_ts_ms")
    entry_ts_ms = row.get("entry_ts_ms")
    exit_ts_ms = row.get("exit_ts_ms")
    if (
        type(timestamp) is not int
        or timestamp <= 0
        or type(entry_ts_ms) is not int
        or entry_ts_ms < timestamp
        or type(exit_ts_ms) is not int
        or exit_ts_ms <= entry_ts_ms
        or not isinstance(row.get("trade_id"), str)
        or not str(row.get("trade_id") or "").strip()
        or row.get("financeable_under_paper_policy") is not True
    ):
        return False
    accounting = _paper_accounting_values(row)
    return accounting is not None


def _observed_signal_context(
    entries: Sequence[Mapping[str, Any]], metaorders: Sequence[Mapping[str, Any]]
) -> dict[str, dict[str, float | None]]:
    """Build context from received SAFE signals, including ones never executed.

    Counts describe the observed input tape. They do not prove complete market
    coverage. An absent lookback or ambiguous identity remains unknown.
    """
    from hl_observer.backtesting.copy_vault_causal_selection import (
        _event_identity,
        _source_evidence_reference,
        causal_live_observation,
    )
    from hl_observer.backtesting.copy_vault_protocol import (
        COPYABLE_ENTRY_ACTIONS,
        canonical_copy_vault_coin,
        expected_open_direction,
    )
    from hl_observer.collection.forward_poll_fills import is_local_forward_source

    targets = []
    for row in metaorders:
        ts, identity = row.get("signal_ts_ms"), row.get("metaorder_id")
        if (row.get("signal_time_basis") == "LOCAL_RECEIPT" and row.get("causal_forward_eligible") is True
                and type(ts) is int and ts > 0 and isinstance(identity, str) and identity):
            targets.append((ts, identity, str(row.get("vault") or "").lower(),
                            canonical_copy_vault_coin(row.get("coin")), row.get("direction"),
                            row.get("first_event_id")))
    if not targets:
        return {}
    targets.sort(key=lambda t: (t[0], t[1]))
    lower, upper = targets[0][0] - 3_600_000, targets[-1][0]
    events: dict[str, tuple[int, str, str, int, bool]] = {}
    event_catalogs: dict[str, str] = {}
    event_provenance: dict[str, tuple[Any, ...] | None] = {}
    for row in entries:
        direction, vault = row.get("direction"), row.get("vault")
        coin = canonical_copy_vault_coin(row.get("coin"))
        if (type(direction) is not int or direction not in (-1, 1) or not isinstance(vault, str)
                or not vault.strip() or not coin or row.get("action") not in COPYABLE_ENTRY_ACTIONS
                or expected_open_direction(row) != direction or not is_local_forward_source(row.get("source"))
                or not causal_live_observation(row)):
            continue
        receipt = row.get("received_at_ms")
        notional = _number(row.get("taille_usd"))
        if type(receipt) is not int or not lower <= receipt <= upper or notional is None or notional <= 0:
            continue
        identity = _event_identity({**row, "taille_usd": notional})
        evidence = _source_evidence_reference(row, event_id=identity)
        safe = bool(evidence is not None and evidence.get("quality") == "SAFE"
                    and evidence.get("forward_evidence_allowed") is True)
        catalog = str(evidence["source_catalog_sha256"]) if safe else ""
        event = (receipt, vault.lower(), coin, direction, safe)
        provenance = (tuple(evidence.get(key) for key in (
            "dataset_id", "shard_sha256", "raw_frame_sha256", "source_catalog_sha256", "event_ts_ms",
        )) if evidence is not None else None)
        if identity in events and (events[identity] != event or event_catalogs[identity] != catalog
                                   or event_provenance[identity] != provenance):
            raise RuntimeError("CONTRADICTORY_SIGNAL_CONTEXT_IDENTITY")
        events[identity] = event
        event_catalogs[identity] = catalog
        event_provenance[identity] = provenance

    ordered = sorted((event[0], identity, *event[1:]) for identity, event in events.items())
    recent: deque[tuple[int, str, str, int, bool]] = deque()
    counts: dict[tuple[str, int], Counter[str]] = {}
    uncertain: dict[tuple[str, int], Counter[str]] = {}
    latest: dict[str, tuple[int, set[str], bool]] = {}
    seen_catalogs: set[str] = set()
    result: dict[str, dict[str, float | None]] = {}
    cursor = 0
    first_receipt = next((event[0] for event in ordered if event[-1]), None)
    for ts, identity, vault, coin, direction, first_id in targets:
        result[identity] = {"feature_prior_consensus": None, "feature_rotation": None}
        first_event = events.get(first_id) if isinstance(first_id, str) else None
        if first_event != (ts, vault, coin, direction, True):
            continue
        while cursor < len(ordered) and ordered[cursor][0] < ts:
            at, event_id, other_vault, other_coin, side, safe = ordered[cursor]
            cursor += 1
            if safe:
                seen_catalogs.add(event_catalogs[event_id])
            recent.append((at, other_vault, other_coin, side, safe))
            (counts if safe else uncertain).setdefault((other_coin, side), Counter())[other_vault] += 1
            previous = latest.get(other_vault)
            if previous is None or previous[0] != at:
                latest[other_vault] = (at, {other_coin}, safe)
            else:
                previous[1].add(other_coin)
                latest[other_vault] = (at, previous[1], previous[2] and safe)
        while recent and recent[0][0] < ts - 300_000:
            _, old_vault, old_coin, old_side, safe = recent.popleft()
            table = counts if safe else uncertain
            bucket = table[(old_coin, old_side)]
            bucket[old_vault] -= 1
            if not bucket[old_vault]:
                del bucket[old_vault]
            if not bucket:
                del table[(old_coin, old_side)]
        if seen_catalogs - {event_catalogs[first_id]}:
            # Never combine generations, and never let a future catalog affect
            # a decision made before that catalog was observed.
            continue
        unknown_others = uncertain.get((coin, direction), {})
        others = counts.get((coin, direction), {})
        observed_others = sum(v != vault for v in others)
        if (first_receipt is not None and first_receipt <= ts - 300_000
                and observed_others and not any(v != vault for v in unknown_others)):
            # A positive observation is a lower bound. No observed peer does not
            # establish a complete, gap-free window with zero peers.
            result[identity]["feature_prior_consensus"] = float(observed_others)
        previous = latest.get(vault)
        if (previous is not None and previous[2] and ts - previous[0] <= 3_600_000
                and len(previous[1]) == 1):
            result[identity]["feature_rotation"] = float(coin not in previous[1])
    return result


def _reconciled_trade_values(row: Mapping[str, Any]) -> tuple[Decimal, Decimal] | None:
    """Check trade-level costs without consulting the final portfolio state."""
    notional = decimal_value(row.get("notional_usd"))
    gross = decimal_value(row.get("gross_pnl_usd"))
    net = decimal_value(row.get("net_pnl_usd"))
    costs = [
        decimal_value(row.get(key))
        for key in (
            "fees_usd",
            "spread_cost_usd",
            "slippage_cost_usd",
            "latency_cost_usd",
        )
    ]
    if (
        notional is None
        or notional <= 0
        or notional > Decimal(str(RUNTIME_PAPER_MAX_POSITION_USD))
        or gross is None
        or net is None
        or any(value is None or value < 0 for value in costs)
    ):
        return None
    reconciled_net = decimal_sum(
        (gross, *(value.copy_negate() for value in costs if value is not None))
    )
    discrepancy = (
        decimal_difference(reconciled_net, net)
        if reconciled_net is not None
        else None
    )
    if discrepancy is None or discrepancy.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE:
        return None
    return notional, net


def _reconciled_funding_net(row: Mapping[str, Any], net: Decimal) -> Decimal | None:
    """Require a reconciled funding cashflow, including the hourly boundary check."""
    entry, exit_ts = row.get("entry_ts_ms"), row.get("exit_ts_ms")
    if type(entry) is not int or type(exit_ts) is not int or not 0 < entry < exit_ts:
        return None
    hour = 3_600_000
    # Ordering at an exact settlement boundary is not established by ms alone.
    if entry % hour == 0 or exit_ts % hour == 0:
        return None
    crossings = exit_ts // hour - entry // hour
    if type(row.get("settlement_crossing_count")) is not int or row["settlement_crossing_count"] != crossings:
        return None
    carry = decimal_value(row.get("carry_pnl_usd"))
    carry_exact = decimal_value(row.get("carry_pnl_usd_exact_decimal"))
    after = decimal_value(row.get("net_after_carry_usd"))
    after_exact = decimal_value(row.get("net_after_carry_usd_exact_decimal"))
    status = row.get("carry_status")
    if (
        carry is None or carry_exact is None or after is None or after_exact is None
        or not (
            (status == "MEASURED_ZERO_NO_SETTLEMENT_CROSSED" and crossings == 0 and carry == carry_exact == 0)
            or (status == "MEASURED" and crossings == 0 and carry == carry_exact == 0
                and bool(row.get("carry_provenance")))
        )
    ):
        return None
    expected = decimal_sum((net, carry_exact))
    if expected is None:
        return None
    for left, right in ((carry, carry_exact), (after, after_exact), (after_exact, expected)):
        difference = decimal_difference(left, right)
        if difference is None or difference.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE:
            return None
    return min(after, after_exact, expected)


def _closed_result_net(row: Mapping[str, Any]) -> Decimal | None:
    """Read a closed trade without consulting end-of-campaign portfolio fields."""
    signal, entry, exit_ts = (row.get(k) for k in ("signal_ts_ms", "entry_ts_ms", "exit_ts_ms"))
    trade = _reconciled_trade_values(row)
    if not (
        all(type(t) is int for t in (signal, entry, exit_ts))
        and 0 < signal <= entry < exit_ts
        and isinstance(row.get("trade_id"), str) and row["trade_id"].strip()
        and row.get("financeable_under_paper_policy") is True
        and trade is not None
    ):
        return None
    return _reconciled_funding_net(row, trade[1])


def _paper_accounting_values(
    row: Mapping[str, Any],
) -> tuple[Decimal, Decimal, Decimal] | None:
    """Validate replay PnL and exact entry-cost reserve before portfolio replay."""
    trade = _reconciled_trade_values(row)
    if trade is None:
        return None
    notional, execution_net = trade
    net = _reconciled_funding_net(row, execution_net)
    if net is None:
        return None
    reserve = decimal_value(row.get("entry_fee_reserve_usd_exact_decimal"))
    reported_reserve = decimal_value(row.get("entry_fee_reserve_usd"))
    reserve_basis = decimal_value(row.get("entry_fee_reserve_basis_usd_exact_decimal"))
    reserve_rate = decimal_value(row.get("entry_fee_reserve_rate_bps"))
    paper_reserve = decimal_value(row.get("paper_cost_reserve_usd_exact_decimal"))
    source_final_equity = decimal_value(
        row.get("paper_portfolio_final_equity_usd_exact_decimal")
    )
    reserve_discrepancy = (
        decimal_difference(reserve, reported_reserve)
        if reserve is not None and reported_reserve is not None
        else None
    )
    expected_reserve = None
    if reserve_basis is not None and reserve_rate is not None:
        with localcontext() as context:
            context.prec = 80
            context.rounding = ROUND_CEILING
            expected_reserve = reserve_basis * reserve_rate / Decimal(10_000)
    if (
        reserve is None
        or reserve < 0
        or reported_reserve is None
        or reserve_discrepancy is None
        or reserve_discrepancy.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE
        or reserve_basis is None
        or reserve_basis <= 0
        or reserve_rate is None
        or reserve_rate < 0
        or paper_reserve != reserve
        or source_final_equity is None
        or source_final_equity <= 0
        or expected_reserve != reserve
        or row.get("entry_fee_reserve_formula_id")
        != "copy_vault.entry_fee_reserved_before_admission.v1"
        or row.get("paper_portfolio_final_equity_usd_exact_decimal") is None
    ):
        return None
    return notional, net, reserve


def _metaorder_feature_index() -> dict[str, dict[str, Any]]:
    """Build features available at the first-fill signal, never from later slices."""

    from hl_observer.backtesting.copy_vault_causal_selection import cluster_metaorders
    from tools import pipeline_copie_reel

    entries, _audit = pipeline_copie_reel.charger_entrees_alpha_avec_audit(ROOT)
    metaorders, _meta_audit = cluster_metaorders(entries)
    signal_context = _observed_signal_context(entries, metaorders)
    result: dict[str, dict[str, Any]] = {}
    for row in metaorders:
        identity = str(row.get("metaorder_id") or "")
        members = [item for item in (row.get("member_events") or []) if isinstance(item, Mapping)]
        first_event_id = str(row.get("first_event_id") or "")
        first = next(
            (item for item in members if str(item.get("event_id") or "") == first_event_id),
            None,
        )
        signal_ts_ms = row.get("signal_ts_ms")
        event_ts_ms = first.get("ts_ms") if first is not None else None
        if row.get("signal_time_basis") == "LOCAL_RECEIPT":
            available_at_ms = first.get("local_receipt_at_ms") if first is not None else None
            signal_prefix_is_proven = (
                type(available_at_ms) is int
                and type(event_ts_ms) is int
                and type(signal_ts_ms) is int
                and event_ts_ms <= available_at_ms <= signal_ts_ms
            )
        else:
            signal_prefix_is_proven = (
                row.get("signal_time_basis") == "EXCHANGE_EVENT_TIME_REPLAY_ONLY"
                and type(event_ts_ms) is int
                and type(signal_ts_ms) is int
                and event_ts_ms == signal_ts_ms
            )
        first_notional = _number(first.get("taille_usd")) if first is not None else None
        first_move = _number(first.get("move_frac")) if first is not None else None
        prefix_is_measurable = bool(
            signal_prefix_is_proven
            and first_notional is not None
            and first_notional > 0.0
            and first_move is not None
        )
        refs = row.get("source_evidence_refs") or ()
        first_ref = next((ref for ref in refs if isinstance(ref, Mapping)
                          and ref.get("event_id") == first_event_id
                          and ref.get("quality") == "SAFE"
                          and ref.get("manifest_verified") is True
                          and ref.get("replay_compatible") is True
                          and ref.get("forward_evidence_allowed") is True), None)
        result[identity] = {
            "_source_catalog_sha256": first_ref.get("source_catalog_sha256") if first_ref else None,
            "_source_dataset_id": first_ref.get("dataset_id") if first_ref else None,
            "_source_shard_sha256": first_ref.get("shard_sha256") if first_ref else None,
            "_source_raw_sha256": first_ref.get("raw_frame_sha256") if first_ref else None,
            "_first_event_id": first_event_id,
            "_signal_ts_ms": signal_ts_ms,
            # The canonical campaign emits its decision at the first fill. At that
            # point count is exactly one; burst and acceleration need later fills.
            "feature_fill_count": 1.0 if prefix_is_measurable else None,
            "feature_burst_rate_hz": None,
            "feature_size_acceleration": None,
            "feature_leader_notional_usd": first_notional if prefix_is_measurable else None,
            "feature_move_fraction": first_move if prefix_is_measurable else None,
            **signal_context.get(identity, {}),
        }
    return result


def _bound_metaorder_features(
    trades: Sequence[Mapping[str, Any]], features: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, float | None]]:
    """Join features only to the same signal and verified source generation."""
    bound: dict[str, dict[str, float | None]] = {}
    for row in trades:
        identity = row.get("metaorder_id")
        feature = features.get(identity) if isinstance(identity, str) else None
        refs = row.get("leader_fill_evidence_refs")
        if not feature or row.get("leader_fill_evidence_status") != "SAFE_CAUSAL_COMPLETE" or not isinstance(refs, list):
            continue
        catalog = feature.get("_source_catalog_sha256")
        if not isinstance(catalog, str) or len(catalog) != 64 or any(c not in "0123456789abcdef" for c in catalog):
            continue
        first_id = feature.get("_first_event_id")
        signal_ts = feature.get("_signal_ts_ms")
        dataset = feature.get("_source_dataset_id")
        shard = feature.get("_source_shard_sha256")
        raw = feature.get("_source_raw_sha256")
        if (not isinstance(dataset, str) or not dataset.strip()
                or any(not isinstance(sha, str) or len(sha) != 64
                       or any(c not in "0123456789abcdef" for c in sha) for sha in (shard, raw))):
            continue
        if (not isinstance(first_id, str) or not first_id or type(signal_ts) is not int or signal_ts <= 0
                or signal_ts != row.get("signal_ts_ms")):
            continue
        if not any(
            isinstance(ref, Mapping) and ref.get("event_id") == first_id
            and ref.get("source_catalog_sha256") == catalog and ref.get("dataset_id") == dataset
            and ref.get("shard_sha256") == shard and ref.get("raw_frame_sha256") == raw
            and ref.get("quality") == "SAFE"
            and ref.get("manifest_verified") is True and ref.get("replay_compatible") is True
            and ref.get("forward_evidence_allowed") is True for ref in refs
        ):
            continue
        bound[identity] = {key: value for key, value in feature.items() if not key.startswith("_")}
    return bound


def _signal_prefix_features(row: Mapping[str, Any]) -> dict[str, float | None]:
    """Derive prefix features from causal, source-bound replay receipts only.

    A confirmation may contain several fills. Never use the final metaorder
    count or infer a burst from exchange timestamps when receipts are absent.
    """
    empty = {"feature_fill_count": None, "feature_burst_rate_hz": None,
             "feature_burst_acceleration_hz_per_s": None}
    signal = row.get("signal_ts_ms")
    ids = row.get("member_event_ids_at_signal")
    refs = row.get("leader_fill_evidence_refs")
    count = row.get("confirmation_fill_count")
    if (row.get("signal_time_basis") != "LOCAL_RECEIPT"
            or row.get("causal_forward_eligible") is not True
            or row.get("leader_fill_evidence_status") != "SAFE_CAUSAL_COMPLETE"
            or type(signal) is not int or signal <= 0 or type(count) is not int or count <= 0
            or not isinstance(ids, list) or not isinstance(refs, list)
            or len(ids) != count or len(refs) != count
            or any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != count):
        return empty
    from hl_observer.collection.forward_poll_fills import is_local_forward_source

    seen: set[str] = set()
    catalogs: set[str] = set()
    receipts: list[int] = []
    for ref in refs:
        if not isinstance(ref, Mapping):
            return empty
        event, dataset = ref.get("event_id"), ref.get("dataset_id")
        exchange, received = ref.get("event_ts_ms"), ref.get("received_at_ms")
        hashes = (ref.get("source_catalog_sha256"), ref.get("shard_sha256"), ref.get("raw_frame_sha256"))
        if (not isinstance(event, str) or event not in ids or event in seen
                or not isinstance(dataset, str) or not dataset.strip()
                or any(not isinstance(h, str) or len(h) != 64
                       or any(c not in "0123456789abcdef" for c in h) for h in hashes)
                or ref.get("quality") != "SAFE" or ref.get("manifest_verified") is not True
                or ref.get("replay_compatible") is not True or ref.get("forward_evidence_allowed") is not True
                or not is_local_forward_source(ref.get("source"))
                or type(exchange) is not int or type(received) is not int
                or not 0 < exchange <= received <= signal):
            return empty
        seen.add(event)
        catalogs.add(hashes[0])
        receipts.append(received)
    if len(catalogs) != 1 or max(receipts) != signal:
        return empty
    receipts.sort()
    span = receipts[-1] - receipts[0]
    acceleration = None
    if count >= 3 and all(a < b for a, b in zip(receipts, receipts[1:], strict=False)):
        first_interval_s = (receipts[1] - receipts[0]) / 1000.0
        last_interval_s = (receipts[-1] - receipts[-2]) / 1000.0
        midpoint_distance_s = (receipts[-2] + receipts[-1] - receipts[0] - receipts[1]) / 2000.0
        acceleration = (1.0 / last_interval_s - 1.0 / first_interval_s) / midpoint_distance_s
    return {"feature_fill_count": float(count),
            "feature_burst_rate_hz": (count - 1) * 1000.0 / span if count > 1 and span > 0 else None,
            "feature_burst_acceleration_hz_per_s": acceleration}


def _feature_source_signature() -> tuple[tuple[str, int, int, int, int, int], ...]:
    """Cheaply identify every local file used to derive first-fill features.

    The signature is a cache invalidator, not a content-integrity receipt. It covers
    ordinary appends, edits, and atomic replacements without hashing multi-gigabyte
    fill tapes on every tournament cycle.
    """

    from tools import pipeline_copie_reel

    relatives = (
        pipeline_copie_reel.FILLS,
        pipeline_copie_reel.FILLS_LIVE,
        pipeline_copie_reel.LEDGER,
        pipeline_copie_reel.EPISODES,
        pipeline_copie_reel.SNAP,
        Path("runtime/reports/datasets/SELECTION_PROVENANCE.json"),
    )
    signature: list[tuple[str, int, int, int, int, int]] = []
    for relative in relatives:
        path = ROOT / relative
        try:
            stat = path.stat()
            signature.append(
                (
                    str(path.resolve()),
                    int(stat.st_dev),
                    int(stat.st_ino),
                    int(stat.st_size),
                    int(stat.st_mtime_ns),
                    int(stat.st_ctime_ns),
                )
            )
        except OSError:
            signature.append((str(path), -1, -1, -1, -1, -1))
    return tuple(signature)


def _causal_enrichment_row_is_valid(row: Mapping[str, Any]) -> bool:
    """Reject missing identities before a row can affect another row's features."""

    segment = row.get("walk_forward_segment")
    signal_ts_ms = row.get("signal_ts_ms")
    vault = row.get("vault")
    coin = row.get("coin")
    direction = row.get("direction")
    return bool(
        isinstance(segment, str)
        and segment.strip().lower() in {"train", "validation", "oos", "forward"}
        and type(signal_ts_ms) is int
        and signal_ts_ms > 0
        and isinstance(vault, str)
        and bool(vault.strip())
        and isinstance(coin, str)
        and bool(coin.strip())
        and type(direction) is int
        and direction in {-1, 1}
    )


def _train_row_bounds_error(
    payload: Mapping[str, Any], trades: Sequence[Mapping[str, Any]]
) -> str | None:
    """Require every row called TRAIN to match the canonical replay's TRAIN window."""

    train_rows = [
        row
        for row in trades
        if str(row.get("walk_forward_segment") or "").strip().lower() == "train"
    ]
    if not train_rows:
        return None
    walk_forward = payload.get("walk_forward")
    bounds = walk_forward.get("bounds") if isinstance(walk_forward, Mapping) else None
    if not isinstance(bounds, Mapping):
        return "RAW_REPORT_TRAIN_BOUNDS_UNVERIFIED"
    train_start = bounds.get("train_start_ms")
    train_end = bounds.get("train_end_ms")
    if (
        type(train_start) is not int
        or type(train_end) is not int
        or train_start <= 0
        or train_start > train_end
    ):
        return "RAW_REPORT_TRAIN_BOUNDS_UNVERIFIED"
    if any(
        not train_start <= row["signal_ts_ms"] <= train_end
        for row in train_rows
    ):
        return "RAW_REPORT_TRAIN_ROW_OUTSIDE_DECLARED_BOUNDS"
    return None


def _enrich(
    rows: Sequence[Mapping[str, Any]],
    *,
    metaorder_features: Mapping[str, Mapping[str, float | None]] | None = None,
) -> list[dict[str, Any]]:
    ordered = sorted(
        (dict(row) for row in rows),
        key=lambda row: (int(row.get("signal_ts_ms") or 0), str(row.get("trade_id") or "")),
    )
    closed_net_by_vault: dict[str, float] = {}
    closed_count_by_vault: dict[str, int] = {}
    pending_closed_by_vault: dict[str, list[tuple[int, int, float]]] = {}
    next_pending_order = 0
    enriched: list[dict[str, Any]] = []
    group_start = 0
    while group_start < len(ordered):
        signal_ts = int(ordered[group_start].get("signal_ts_ms") or 0)
        group_end = group_start + 1
        while (
            group_end < len(ordered)
            and int(ordered[group_end].get("signal_ts_ms") or 0) == signal_ts
        ):
            group_end += 1
        simultaneous = ordered[group_start:group_end]
        active_vaults = {str(row.get("vault") or "").lower() for row in simultaneous}
        for active_vault in active_vaults:
            pending = pending_closed_by_vault.get(active_vault, [])
            while pending and pending[0][0] < signal_ts:
                _, _, net_value = heapq.heappop(pending)
                closed_net_by_vault[active_vault] = closed_net_by_vault.get(active_vault, 0.0) + net_value
                closed_count_by_vault[active_vault] = closed_count_by_vault.get(active_vault, 0) + 1
        for row in simultaneous:
            vault = str(row.get("vault") or "").lower()
            signal_features = (metaorder_features or {}).get(str(row.get("metaorder_id") or ""), {})
            prefix_features = _signal_prefix_features(row)
            prior_count = closed_count_by_vault.get(vault, 0)
            reference_ts = row.get("regime_reference_ts_ms")
            duplicate_reference_ts = row.get("reference_ts_ms")
            decision_reference_is_verified = bool(
                row.get("regime_source") == "REFERENCE_BOOK_PRE_SIGNAL"
                and type(row.get("signal_ts_ms")) is int
                and row["signal_ts_ms"] > 0
                and type(reference_ts) is int
                and 0 < reference_ts <= row["signal_ts_ms"]
                and type(duplicate_reference_ts) is int
                and duplicate_reference_ts == reference_ts
            )
            spread = (
                _number(row.get("regime_reference_spread_bps"))
                if decision_reference_is_verified
                else None
            )
            signal_capacity = (
                _number(row.get("signal_reference_capacity_usd"))
                if decision_reference_is_verified
                else None
            )
            # Compare with the fixed protocol sizing known before the signal.
            # A reported fill notional can depend on later execution.
            capacity_slack = (
                signal_capacity / NOTIONAL_USD
                if signal_capacity is not None
                and signal_capacity > 0.0
                and NOTIONAL_USD > 0.0
                else None
            )
            # Entry latency is measured after the signal. Until a separately
            # validated causal latency estimate exists, this feature is unknown.
            execution_efficiency = None
            l2_quality = (
                capacity_slack / (1.0 + max(0.0, float(spread)))
                if capacity_slack is not None and spread is not None
                else None
            )
            enriched_row = {
                **row,
                **dict((metaorder_features or {}).get(str(row.get("metaorder_id") or ""), {})),
                **prefix_features,
                # Counts of distinct vaults do not prove independence, and past
                # mean PnL does not measure toxicity or regime persistence. These
                # mechanisms remain unavailable until their own evidence exists.
                "feature_exit_hazard": None,
                "feature_independent_consensus": None,
                "feature_adverse_selection": None,
                "feature_regime_persistence": None,
                "feature_net_exposure_imbalance": None,
                "feature_price_deviation_reentry": None,
                "feature_cross_venue_lead_ms": None,
                "feature_funding_context": None,
                # Finalized trades are selected using their later execution and
                # cannot serve as the universe of signals known at decision time.
                "feature_prior_consensus": signal_features.get("feature_prior_consensus"),
                "feature_rotation": signal_features.get("feature_rotation"),
                "feature_prior_vault_mean_net": (
                    closed_net_by_vault[vault] / prior_count if prior_count else None
                ),
                "feature_signal_capacity_slack": capacity_slack,
                "feature_execution_efficiency": execution_efficiency,
                "feature_l2_state_quality": l2_quality,
            }
            enriched.append(enriched_row)
        for row in simultaneous:
            net_after_funding = _closed_result_net(row)
            if net_after_funding is None:
                continue
            try:
                prior_signal_ts = int(row.get("signal_ts_ms") or 0)
                exit_ts = int(row.get("exit_ts_ms") or 0)
            except (TypeError, ValueError, OverflowError):
                continue
            if prior_signal_ts <= 0 or exit_ts < prior_signal_ts:
                continue
            net_value = _number(net_after_funding)
            if net_value is None:
                continue
            vault = str(row.get("vault") or "").lower()
            heap = pending_closed_by_vault.setdefault(vault, [])
            heapq.heappush(heap, (exit_ts, next_pending_order, net_value))
            next_pending_order += 1
        group_start = group_end
    return enriched


def _report_identity_error(
    identity: tuple[str | None, int | None],
    *,
    expected_fingerprint: str | None,
    expected_cutoff_ms: int | None,
) -> str | None:
    if expected_fingerprint is None or expected_cutoff_ms is None:
        return "EXPERIMENT_DATA_IDENTITY_UNVERIFIED"
    fingerprint, cutoff_ms = identity
    if fingerprint is None or cutoff_ms is None:
        return "REPORT_DATA_IDENTITY_UNVERIFIED"
    if fingerprint != expected_fingerprint:
        return "DATA_FINGERPRINT_MISMATCH"
    if cutoff_ms != expected_cutoff_ms:
        return "DATA_CUTOFF_MISMATCH"
    return None


def _utc_cutoff_ms(value: object) -> int | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        return None
    if parsed.microsecond % 1_000:
        return None
    utc = parsed.astimezone(timezone.utc)
    delta = utc - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86_400_000 + delta.seconds * 1_000 + delta.microseconds // 1_000


def _blocked_candidate(
    params: Mapping[str, Any], *, reason: str, family_trial_count: int
) -> dict[str, Any]:
    mechanism = str(params.get("mechanism") or "")
    return {
        "candidate_verdict": "BLOCKED",
        "candidate_reasons": [reason],
        "mechanism": mechanism,
        "feature": MECHANISM_FEATURES.get(mechanism),
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        "heldout_evaluated": False,
        "paper_read_only": True,
        "real_execution": False,
        # The report could not be read/admitted, so an economic sample size is unknown.
        "sample_count": None,
        "train_row_count": None,
        "feature_row_count": None,
        "net_usd": None,
        "gross_usd": None,
        "costs_usd": None,
        "roi": None,
        "pf": None,
        "family_trial_count": family_trial_count,
    }


def _load_rows(
    *,
    expected_fingerprint: str | None = None,
    expected_cutoff_ms: int | None = None,
) -> list[dict[str, Any]]:
    global _CACHE
    before = RAW_REPORT.stat()
    raw_bytes = RAW_REPORT.read_bytes()
    after = RAW_REPORT.stat()
    if (
        len(raw_bytes) != before.st_size
        or len(raw_bytes) != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
    ):
        raise RuntimeError("RAW_REPORT_CHANGED_DURING_READ")
    stamp = (
        int(after.st_mtime_ns),
        len(raw_bytes),
        hashlib.sha256(raw_bytes).hexdigest(),
    )
    if _CACHE is not None and _CACHE[0] == stamp:
        cached_source_signature = _CACHE[1]
        cached_rows = _CACHE[2]
        if cached_source_signature is None or cached_source_signature == _feature_source_signature():
            if expected_fingerprint is not None or expected_cutoff_ms is not None:
                identity_error = _report_identity_error(
                    _CACHE[3],
                    expected_fingerprint=expected_fingerprint,
                    expected_cutoff_ms=expected_cutoff_ms,
                )
                if identity_error is not None:
                    raise RuntimeError(identity_error)
            return cached_rows
    payload = json.loads(raw_bytes)
    if (
        not isinstance(payload, Mapping)
        or payload.get("schema_version")
        != "hypersmart.copy_vault_executable_campaign.v1"
        or payload.get("paper_read_only") is not True
        or payload.get("real_execution") is not False
    ):
        raise RuntimeError("RAW_REPORT_SCHEMA_OR_SAFETY_INVALID")
    report_fingerprint = payload.get("dataset_fingerprint")
    report_cutoff_ms = payload.get("data_cutoff_ms")
    identity = (
        report_fingerprint.strip()
        if isinstance(report_fingerprint, str) and report_fingerprint.strip()
        else None,
        report_cutoff_ms if type(report_cutoff_ms) is int and report_cutoff_ms > 0 else None,
    )
    if expected_fingerprint is not None or expected_cutoff_ms is not None:
        identity_error = _report_identity_error(
            identity,
            expected_fingerprint=expected_fingerprint,
            expected_cutoff_ms=expected_cutoff_ms,
        )
        if identity_error is not None:
            raise RuntimeError(identity_error)
    trades = payload.get("trades") if isinstance(payload, Mapping) else None
    if not isinstance(trades, list):
        raise RuntimeError("canonical Copy-Vault raw report has no trades")
    if any(not isinstance(row, Mapping) for row in trades):
        raise RuntimeError("RAW_REPORT_TRADE_ROW_INVALID")
    trade_ids = [row.get("trade_id") for row in trades]
    if (
        any(not isinstance(trade_id, str) or not trade_id.strip() for trade_id in trade_ids)
        or len(set(trade_ids)) != len(trade_ids)
    ):
        raise RuntimeError("RAW_REPORT_TRADE_ID_INVALID")
    if any(not _causal_enrichment_row_is_valid(row) for row in trades):
        raise RuntimeError("RAW_REPORT_CAUSAL_ROW_INVALID")
    train_bounds_error = _train_row_bounds_error(payload, trades)
    if train_bounds_error is not None:
        raise RuntimeError(train_bounds_error)
    train_trades = [row for row in trades if str(row.get("walk_forward_segment") or "").strip().lower() == "train"]
    metaorder_ids = {
        str(row.get("metaorder_id")).strip()
        for row in train_trades
        if isinstance(row.get("metaorder_id"), str) and row["metaorder_id"].strip()
    }
    has_bound_signal = any(
        row.get("leader_fill_evidence_status") == "SAFE_CAUSAL_COMPLETE"
        and isinstance(row.get("leader_fill_evidence_refs"), list)
        and any(isinstance(ref, Mapping) and ref.get("quality") == "SAFE"
                and ref.get("manifest_verified") is True and ref.get("replay_compatible") is True
                and ref.get("forward_evidence_allowed") is True
                for ref in row["leader_fill_evidence_refs"])
        for row in train_trades
    )
    if train_trades and metaorder_ids and has_bound_signal:
        source_signature_before = _feature_source_signature()
        metaorder_features = _bound_metaorder_features(train_trades, _metaorder_feature_index())
        source_signature_after = _feature_source_signature()
        if source_signature_before != source_signature_after:
            raise RuntimeError("RAW_REPORT_FEATURE_SOURCES_CHANGED_DURING_READ")
        cache_source_signature = source_signature_after
    else:
        metaorder_features = {}
        cache_source_signature = None
    # Held-out outcomes never enter training features or the budget calculation.
    rows = _enrich(train_trades, metaorder_features=metaorder_features) if train_trades else []
    _CACHE = (stamp, cache_source_signature, rows, identity)
    return rows


def _replay_selected_portfolio(
    rows: Sequence[Mapping[str, Any]],
    *,
    priority_by_trade_id: Mapping[str, int] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int], list[str], Decimal | None, str | None]:
    """Re-admit the feature-selected TRAIN trades under the canonical $100 x1 ledger."""

    ledger = PaperPortfolioLedger(
        starting_equity_usd=STARTING_CAPITAL_USD,
        gross_exposure_limit_usd=MAX_GROSS_EXPOSURE_USD,
        max_open_positions=MAX_OPEN_POSITIONS,
    )
    ordered = sorted(
        (dict(row) for row in rows),
        key=lambda row: (
            int(row["entry_ts_ms"]),
            int(row["signal_ts_ms"]),
            int((priority_by_trade_id or {}).get(str(row["trade_id"]), 2**31 - 1)),
            str(row["trade_id"]),
        ),
    )
    seen_ids: set[str] = set()
    admitted: list[dict[str, Any]] = []
    refusal_counts: Counter[str] = Counter()
    refused_ids: list[str] = []
    ordinary_refusals = {
        "PAPER_GROSS_EXPOSURE_REJECTED",
        "PAPER_COST_RESERVE_REJECTED",
        "PORTFOLIO_CAPACITY_REJECTED",
    }
    for row in ordered:
        trade_id = str(row["trade_id"])
        if trade_id in seen_ids:
            return [], {}, [], None, "DUPLICATE_TRADE_ID"
        seen_ids.add(trade_id)
        values = _paper_accounting_values(row)
        if values is None:
            return [], {}, [], None, "PAPER_INPUT_UNMEASURABLE"
        notional, net, reserve = values
        admission = ledger.admit(
            entry_ts_ms=row["entry_ts_ms"],
            exit_ts_ms=row["exit_ts_ms"],
            notional_usd=notional,
            reserved_cost_usd=reserve,
            net_pnl_usd=net,
        )
        if admission.get("allowed") is not True:
            reason = str(admission.get("reason") or "PAPER_ACCOUNTING_UNMEASURABLE")
            if reason not in ordinary_refusals:
                return [], {}, [], None, reason
            refusal_counts[reason] += 1
            refused_ids.append(trade_id)
            continue
        admitted.append(row)
    finalized = ledger.finalize()
    if finalized.get("valid") is not True:
        return [], {}, [], None, str(finalized.get("reason") or "PAPER_FINALIZATION_FAILED")
    ending_equity = decimal_value(finalized.get("ending_equity_usd"))
    if ending_equity is None or ending_equity <= 0:
        return [], {}, [], None, "PAPER_FINAL_EQUITY_UNMEASURABLE"
    realized_net = decimal_sum(
        accounting[1]
        for row in admitted
        if (accounting := _paper_accounting_values(row)) is not None
    )
    expected_equity = (
        decimal_sum((Decimal(str(STARTING_CAPITAL_USD)), realized_net))
        if realized_net is not None
        else None
    )
    discrepancy = (
        decimal_difference(ending_equity, expected_equity)
        if expected_equity is not None
        else None
    )
    if (
        discrepancy is None
        or discrepancy.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE
    ):
        return [], {}, [], None, "PAPER_FINAL_EQUITY_RECONCILIATION_FAILED"
    return admitted, dict(refusal_counts), refused_ids, ending_equity, None


def _validated_fraction(value: object, name: str) -> float:
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number in (0, 1]")
    number = _number(value)
    if number is None or not 0 < number <= 1:
        raise ValueError(f"{name} must be a finite number in (0, 1]")
    return number


def _validated_family_trial_count(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("family_trial_count must be explicitly declared as a positive integer")
    return value


def _causal_feature_selection(
    rows: Sequence[Mapping[str, Any]], feature: str, fraction: float,
) -> list[Mapping[str, Any]]:
    """Estimate the cutoff from previously closed, measurable trades only.

    This remains a TRAIN exploration on the available trade tape. Simultaneous
    signals share one cutoff, and no later observation changes earlier choices.
    """
    ordered = sorted(rows, key=lambda row: (row["signal_ts_ms"], str(row["trade_id"])))
    pending: list[tuple[int, int, float]] = []
    lower: list[float] = []  # negative values, largest first
    upper: list[float] = []  # top fraction, smallest first
    selected: list[Mapping[str, Any]] = []
    count = cursor = sequence = 0
    while cursor < len(ordered):
        ts = ordered[cursor]["signal_ts_ms"]
        while pending and pending[0][0] < ts:
            _, _, value = heapq.heappop(pending)
            count += 1
            if not upper or value >= upper[0]:
                heapq.heappush(upper, value)
            else:
                heapq.heappush(lower, -value)
            target = max(1, math.ceil(count * fraction))
            while len(upper) > target:
                heapq.heappush(lower, -heapq.heappop(upper))
            while len(upper) < target:
                heapq.heappush(upper, -heapq.heappop(lower))
        end = cursor + 1
        while end < len(ordered) and ordered[end]["signal_ts_ms"] == ts:
            end += 1
        group = ordered[cursor:end]
        cutoff = upper[0] if upper else None
        selected.extend(sorted(
            (row for row in group if fraction == 1.0 or (cutoff is not None and float(row[feature]) >= cutoff)),
            key=lambda row: (-float(row[feature]), str(row["trade_id"])),
        ))
        for row in group:
            heapq.heappush(pending, (row["exit_ts_ms"], sequence, float(row[feature])))
            sequence += 1
        cursor = end
    return selected


def evaluate_feature_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    mechanism: str,
    keep_fraction: float,
    family_trial_count: int,
) -> dict[str, Any]:
    """Rank a causal feature and summarize TRAIN economics without certifying it."""

    family_trial_count = _validated_family_trial_count(family_trial_count)
    feature = MECHANISM_FEATURES.get(str(mechanism))
    train = [dict(row) for row in rows if str(row.get("walk_forward_segment") or "").strip().lower() == "train"]
    feature_rows = [
        row for row in train if feature and _number(row.get(feature)) is not None
    ]
    if str(mechanism) in DISABLED_MECHANISMS:
        reason = "MECHANISM_DISABLED_BY_SCOPE"
        verdict = "REJECT"
        available: list[dict[str, Any]] = []
    elif not feature:
        reason = "MECHANISM_UNSUPPORTED"
        verdict = "REJECT"
        available = []
    elif not train:
        reason = "TRAIN_DATA_UNAVAILABLE"
        verdict = "BLOCKED"
        available = []
    elif not feature_rows:
        reason = "FEATURE_UNAVAILABLE"
        verdict = "BLOCKED"
        available: list[dict[str, Any]] = []
    elif not all(_economic_row_is_valid(row) for row in feature_rows):
        reason = "ECONOMIC_INPUT_UNMEASURABLE"
        verdict = "BLOCKED"
        available = []
    elif len({_number(row.get(feature)) for row in feature_rows}) < 2:
        reason = "FEATURE_CONSTANT"
        verdict = "REJECT"
        available = []
    else:
        reason = ""
        verdict = ""
        available = feature_rows
    if not available:
        return {
            "candidate_verdict": verdict,
            "candidate_reasons": [reason],
            "mechanism": str(mechanism),
            "feature": feature,
            "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
            "heldout_evaluated": False,
            # No portfolio replay was completed; keep its sample size unknown.
            "sample_count": None,
            "train_row_count": len(train),
            "feature_row_count": len(feature_rows) if feature is not None else None,
            "net_usd": None,
            "gross_usd": None,
            "costs_usd": None,
            "roi": None,
            "pf": None,
            "family_trial_count": family_trial_count,
        }
    fraction = _validated_fraction(keep_fraction, "keep_fraction")
    selected = _causal_feature_selection(available, feature, fraction)
    feature_selected_ids = [str(row.get("trade_id") or "") for row in selected]
    selected_priority = {
        str(row.get("trade_id") or ""): priority
        for priority, row in enumerate(selected)
    }
    selected, portfolio_refusals, portfolio_refused_ids, final_equity, portfolio_error = (
        _replay_selected_portfolio(selected, priority_by_trade_id=selected_priority)
    )
    if portfolio_error is not None or not selected:
        reason = portfolio_error or "NO_FINANCEABLE_PAPER_TRADES"
        return {
            # A ledger/input failure leaves the economic hypothesis unmeasured.
            # Only a successfully replayed but wholly unfinanceable selection is
            # evidence that this policy cannot trade under the paper contract.
            "candidate_verdict": "BLOCKED" if portfolio_error else "REJECT",
            "candidate_reasons": [reason],
            "mechanism": str(mechanism),
            "feature": feature,
            "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
            "heldout_evaluated": False,
            "paper_read_only": True,
            "real_execution": False,
            "sample_count": None if portfolio_error is not None else 0,
            "train_row_count": len(train),
            "feature_row_count": len(feature_rows),
            "feature_selected_count": len(feature_selected_ids),
            "net_usd": None,
            "gross_usd": None,
            "costs_usd": None,
            "roi": None,
            "pf": None,
            "selected_trade_ids": [],
            "feature_selected_trade_ids": feature_selected_ids,
            "portfolio_rejected_trade_count": len(portfolio_refused_ids),
            "portfolio_rejected_trade_ids": portfolio_refused_ids,
            "portfolio_rejection_reasons": portfolio_refusals,
        }
    # Portfolio admission already checked the same funding reconciliation.
    # Use the after-funding cashflow for every economic statistic.
    net_values = [float(_paper_accounting_values(row)[1]) for row in selected]
    gross = sum(float(row["gross_pnl_usd"]) for row in selected)
    execution_net = sum(float(row["net_pnl_usd"]) for row in selected)
    funding = sum(float(row["carry_pnl_usd"]) for row in selected)
    costs = gross - sum(net_values)
    equity = drawdown = peak = 0.0
    for _row, value in sorted(zip(selected, net_values, strict=True),
                             key=lambda pair: (int(pair[0]["exit_ts_ms"]), str(pair[0]["trade_id"]))):
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    stats_rows = [dict(row, net_after_carry_usd=value) for row, value in zip(selected, net_values, strict=True)]
    stats = summarize_train_rows(
        stats_rows,
        value_key="net_after_carry_usd",
        timestamp_key="exit_ts_ms",
        trial_count=family_trial_count,
    )
    timestamps = [int(row["exit_ts_ms"]) for row in selected]
    span_seconds = (max(timestamps) - min(timestamps)) / 1_000.0 if len(timestamps) >= 2 else 0.0
    daily_net = sum(net_values) / (span_seconds / 86_400.0) if span_seconds >= 86_400.0 else None
    vault_counts = Counter(str(row.get("vault") or "") for row in selected)
    coin_counts = Counter(str(row.get("coin") or "") for row in selected)
    entry_capacities = [_number(row.get("entry_capacity_usd")) for row in selected]
    capacity = (
        min(float(value) for value in entry_capacities if value is not None)
        if entry_capacities
        and all(value is not None and value >= 0.0 for value in entry_capacities)
        else None
    )
    reasons: list[str] = ["TOURNAMENT_ONLY_NOT_FREEZE_EVIDENCE"]
    if portfolio_refusals:
        reasons.append("PAPER_PORTFOLIO_REFUSALS_PRESENT")
    if len(selected) < 8:
        reasons.append("INSUFFICIENT_TRAIN_SAMPLE")
    if int(stats.get("distinct_days") or 0) < 3:
        reasons.append("INSUFFICIENT_DISTINCT_DAYS")
    if daily_net is None:
        reasons.append("DAILY_RATE_UNMEASURABLE")
    if float(stats.get("total_lcb_usd") or 0.0) <= 0.0:
        reasons.append("MULTIPLICITY_ADJUSTED_LCB_NOT_POSITIVE")
    promising = not any(
        reason in reasons
        for reason in (
            "INSUFFICIENT_TRAIN_SAMPLE",
            "INSUFFICIENT_DISTINCT_DAYS",
            "DAILY_RATE_UNMEASURABLE",
            "MULTIPLICITY_ADJUSTED_LCB_NOT_POSITIVE",
        )
    )
    return {
        "candidate_verdict": "ITERATE" if promising else "REJECT",
        "candidate_reasons": reasons,
        "mechanism": str(mechanism),
        "feature": feature,
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        "heldout_evaluated": False,
        "paper_read_only": True,
        "real_execution": False,
        "sample_count": len(selected),
        "train_row_count": len(train),
        "feature_row_count": len(feature_rows),
        "distinct_days": int(stats.get("distinct_days") or 0),
        "observed_utc_day_starts_ms": list(
            stats.get("observed_utc_day_starts_ms") or []
        ),
        "net_usd": round(sum(net_values), 8),
        "daily_net_usd": round(daily_net, 8) if daily_net is not None else None,
        "gross_usd": round(gross, 8),
        "costs_usd": round(costs, 8),
        "execution_costs_usd": round(gross - execution_net, 8),
        "funding_pnl_usd": round(funding, 8),
        "pf": round(stats["profit_factor"], 8) if stats.get("profit_factor") is not None else None,
        "pf_status": stats.get("profit_factor_status"),
        "max_drawdown_usd": round(drawdown, 8),
        "roi": round(sum(net_values) / sum(float(row["notional_usd"]) for row in selected), 8),
        "largest_vault_share": max(vault_counts.values(), default=0) / len(selected),
        "largest_coin_share": max(coin_counts.values(), default=0) / len(selected),
        "concentration": max(vault_counts.values(), default=0) / len(selected),
        "capacity": capacity,
        "feature_selected_count": len(feature_selected_ids),
        "feature_selected_trade_ids": feature_selected_ids,
        "portfolio_rejected_trade_count": len(portfolio_refused_ids),
        "portfolio_rejected_trade_ids": portfolio_refused_ids,
        "portfolio_rejection_reasons": portfolio_refusals,
        "paper_portfolio": {
            "starting_equity_usd": float(STARTING_CAPITAL_USD),
            "gross_exposure_limit_usd": float(MAX_GROSS_EXPOSURE_USD),
            "max_open_positions": MAX_OPEN_POSITIONS,
            "ending_equity_usd": float(final_equity),
            "ending_equity_usd_exact_decimal": format(final_equity, "f"),
            "execution": "PAPER_ONLY",
        },
        "family_trial_count": family_trial_count,
        "multiplicity_adjusted_lcb_usd": stats.get("total_lcb_usd"),
        "selected_trade_ids": [str(row.get("trade_id") or "") for row in selected],
    }


def evaluate(
    params: Mapping[str, Any], *, budget: float = 1.0, context: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    if not isinstance(params, Mapping):
        raise ValueError("experiment params must be a mapping")
    if not isinstance(context, Mapping):
        raise ValueError("experiment context with family_trial_count is required")
    cost_model = context.get("cost_model")
    if not isinstance(cost_model, Mapping):
        raise ValueError("cost_model.family_trial_count is required")
    family_trial_count = _validated_family_trial_count(cost_model.get("family_trial_count"))
    if context.get("phase") != "train_search":
        return _blocked_candidate(
            params,
            reason="TRAIN_ONLY_EVALUATOR_PHASE_REQUIRED",
            family_trial_count=family_trial_count,
        )

    expected_fingerprint = context.get("data_fingerprint")
    if not isinstance(expected_fingerprint, str) or not expected_fingerprint.strip():
        return _blocked_candidate(
            params,
            reason="EXPERIMENT_DATA_FINGERPRINT_MISSING",
            family_trial_count=family_trial_count,
        )
    expected_cutoff_ms = _utc_cutoff_ms(context.get("data_cutoff_utc"))
    if expected_cutoff_ms is None:
        return _blocked_candidate(
            params,
            reason="EXPERIMENT_DATA_CUTOFF_INVALID",
            family_trial_count=family_trial_count,
        )

    fraction = _validated_fraction(params.get("keep_fraction", 0.5), "keep_fraction")
    budget_fraction = _validated_fraction(budget, "budget")
    try:
        rows = _load_rows(
            expected_fingerprint=expected_fingerprint.strip(),
            expected_cutoff_ms=expected_cutoff_ms,
        )
    except RuntimeError as exc:
        reason = str(exc)
        if reason in {
            "EXPERIMENT_DATA_IDENTITY_UNVERIFIED",
            "REPORT_DATA_IDENTITY_UNVERIFIED",
            "DATA_FINGERPRINT_MISMATCH",
            "DATA_CUTOFF_MISMATCH",
            "RAW_REPORT_CAUSAL_ROW_INVALID",
            "RAW_REPORT_TRAIN_BOUNDS_UNVERIFIED",
            "RAW_REPORT_TRAIN_ROW_OUTSIDE_DECLARED_BOUNDS",
        }:
            return _blocked_candidate(
                params, reason=reason, family_trial_count=family_trial_count
            )
        raise

    ordered = sorted(
        (row for row in rows if str(row.get("walk_forward_segment") or "").strip().lower() == "train"),
        key=lambda row: int(row.get("signal_ts_ms") or 0),
    )
    prefix_count = min(len(ordered), math.ceil(len(ordered) * budget_fraction))
    # A decision-time group is indivisible, even when it crosses the budget.
    while (0 < prefix_count < len(ordered)
           and ordered[prefix_count]["signal_ts_ms"] == ordered[prefix_count - 1]["signal_ts_ms"]):
        prefix_count += 1
    return evaluate_feature_rows(
        ordered[:prefix_count],
        mechanism=str(params.get("mechanism") or ""),
        keep_fraction=fraction,
        family_trial_count=family_trial_count,
    )


__all__ = ["MECHANISM_FEATURES", "evaluate", "evaluate_feature_rows"]
