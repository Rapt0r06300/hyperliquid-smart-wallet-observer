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
    "EXIT_HAZARD": "feature_fill_count",
    "INDEPENDENT_CONSENSUS": "feature_prior_consensus",
    "BURST_ACCELERATION": "feature_burst_rate_hz",
    "EXECUTION_EFFICIENCY": "feature_execution_efficiency",
    "CAPACITY_SLACK": "feature_signal_capacity_slack",
    "L2_STATE_INTERACTION": "feature_l2_state_quality",
    "DEVIATION_REENTRY": "feature_price_deviation_reentry",
    "CROSS_VENUE_ANTICIPATION": "feature_cross_venue_lead_ms",
    "TOXICITY_VETO": "feature_prior_vault_mean_net",
    "ROTATION_FLOW": "feature_rotation",
    "REGIME_PERSISTENCE": "feature_prior_vault_mean_net",
    "NET_EXPOSURE_IMBALANCE": "feature_prior_consensus",
    "FUNDING_CONTEXT": "feature_funding_context",
}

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


def _paper_accounting_values(
    row: Mapping[str, Any],
) -> tuple[Decimal, Decimal, Decimal] | None:
    """Validate replay PnL and exact entry-cost reserve before portfolio replay."""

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
        discrepancy is None
        or discrepancy.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE
        or reserve is None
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


def _metaorder_feature_index() -> dict[str, dict[str, float | None]]:
    """Build features available at the first-fill signal, never from later slices."""

    from hl_observer.backtesting.copy_vault_causal_selection import cluster_metaorders
    from tools import pipeline_copie_reel

    entries, _audit = pipeline_copie_reel.charger_entrees_alpha_avec_audit(ROOT)
    metaorders, _meta_audit = cluster_metaorders(entries)
    result: dict[str, dict[str, float]] = {}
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
        result[identity] = {
            # The canonical campaign emits its decision at the first fill. At that
            # point count is exactly one; burst and acceleration need later fills.
            "feature_fill_count": 1.0 if prefix_is_measurable else None,
            "feature_burst_rate_hz": None,
            "feature_size_acceleration": None,
            "feature_leader_notional_usd": first_notional if prefix_is_measurable else None,
            "feature_move_fraction": first_move if prefix_is_measurable else None,
        }
    return result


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
    recent: deque[dict[str, Any]] = deque()
    previous_by_vault: dict[str, dict[str, Any] | None] = {}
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
        while recent and signal_ts - int(recent[0].get("signal_ts_ms") or 0) > 300_000:
            recent.popleft()
        for row in simultaneous:
            vault = str(row.get("vault") or "").lower()
            coin = str(row.get("coin") or "").upper()
            direction = int(row.get("direction") or 0)
            consensus = len(
                {
                    str(prior.get("vault") or "").lower()
                    for prior in recent
                    if str(prior.get("coin") or "").upper() == coin
                    and int(prior.get("direction") or 0) == direction
                    and str(prior.get("vault") or "").lower() != vault
                }
            )
            previous = previous_by_vault.get(vault)
            rotation = (
                None
                if previous is None
                else 1.0
                if str(previous.get("coin") or "").upper() != coin
                and 0 < signal_ts - int(previous.get("signal_ts_ms") or 0) <= 3_600_000
                else 0.0
            )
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
            notional = _number(row.get("notional_usd"))
            signal_capacity = (
                _number(row.get("signal_reference_capacity_usd"))
                if decision_reference_is_verified
                else None
            )
            capacity_slack = (
                signal_capacity / notional
                if signal_capacity is not None
                and signal_capacity > 0.0
                and notional is not None
                and float(notional) > 0.0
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
                "feature_prior_consensus": float(consensus),
                "feature_rotation": rotation,
                "feature_prior_vault_mean_net": (
                    closed_net_by_vault[vault] / prior_count if prior_count else None
                ),
                "feature_signal_capacity_slack": capacity_slack,
                "feature_execution_efficiency": execution_efficiency,
                "feature_l2_state_quality": l2_quality,
            }
            enriched.append(enriched_row)
        recent.extend(simultaneous)
        by_vault: dict[str, list[dict[str, Any]]] = {}
        for row in simultaneous:
            by_vault.setdefault(str(row.get("vault") or "").lower(), []).append(row)
        for vault, vault_rows in by_vault.items():
            coins = {str(row.get("coin") or "").upper() for row in vault_rows}
            previous_by_vault[vault] = (
                {"coin": next(iter(coins)), "signal_ts_ms": signal_ts}
                if len(coins) == 1
                else None
            )
        for row in simultaneous:
            try:
                prior_signal_ts = int(row.get("signal_ts_ms") or 0)
                exit_ts = int(row.get("exit_ts_ms") or 0)
            except (TypeError, ValueError, OverflowError):
                continue
            if prior_signal_ts <= 0 or exit_ts < prior_signal_ts:
                continue
            net_value = _number(row.get("net_pnl_usd"))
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
    metaorder_ids = {
        str(row.get("metaorder_id")).strip()
        for row in trades
        if isinstance(row.get("metaorder_id"), str) and row["metaorder_id"].strip()
    }
    if trades and metaorder_ids:
        source_signature_before = _feature_source_signature()
        metaorder_features = _metaorder_feature_index()
        source_signature_after = _feature_source_signature()
        if source_signature_before != source_signature_after:
            raise RuntimeError("RAW_REPORT_FEATURE_SOURCES_CHANGED_DURING_READ")
        cache_source_signature = source_signature_after
    else:
        metaorder_features = {}
        cache_source_signature = None
    rows = _enrich(trades, metaorder_features=metaorder_features) if trades else []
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


def _validated_family_trial_count(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("family_trial_count must be explicitly declared as a positive integer")
    return value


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
    train = [dict(row) for row in rows if str(row.get("walk_forward_segment") or "").lower() == "train"]
    feature_rows = [
        row for row in train if feature and _number(row.get(feature)) is not None
    ]
    if not feature:
        reason = "MECHANISM_UNSUPPORTED"
        verdict = "REJECT"
        available: list[dict[str, Any]] = []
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
    fraction = min(1.0, max(0.05, float(keep_fraction)))
    keep = max(1, math.ceil(len(available) * fraction))
    selected = sorted(
        available,
        key=lambda row: (
            -float(row[feature]),
            int(row.get("signal_ts_ms") or 0),
            str(row.get("trade_id") or ""),
        ),
    )[:keep]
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
    net_values = [float(row["net_pnl_usd"]) for row in selected]
    gross = sum(float(row["gross_pnl_usd"]) for row in selected)
    costs = gross - sum(net_values)
    gains = sum(value for value in net_values if value > 0.0)
    losses = -sum(value for value in net_values if value < 0.0)
    pf = gains / losses if losses > 0.0 else (999.0 if gains > 0.0 else 0.0)
    equity = drawdown = peak = 0.0
    for row in sorted(selected, key=lambda item: (int(item["exit_ts_ms"]), str(item["trade_id"]))):
        value = float(row["net_pnl_usd"])
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    stats = summarize_train_rows(
        selected,
        value_key="net_pnl_usd",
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
        "pf": round(pf, 8),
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

    ordered = sorted(rows, key=lambda row: int(row.get("signal_ts_ms") or 0))
    prefix_count = max(1, math.ceil(len(ordered) * min(1.0, max(0.05, float(budget)))))
    return evaluate_feature_rows(
        ordered[:prefix_count],
        mechanism=str(params.get("mechanism") or ""),
        keep_fraction=float(params.get("keep_fraction") or 0.5),
        family_trial_count=family_trial_count,
    )


__all__ = ["MECHANISM_FEATURES", "evaluate", "evaluate_feature_rows"]
