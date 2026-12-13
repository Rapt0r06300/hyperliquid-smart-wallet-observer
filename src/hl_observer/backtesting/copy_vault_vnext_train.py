"""Copy-Vault vNext TRAIN-only causal consensus research.

The killed simple whitelist is not reused. A candidate is admitted only when
multiple independently evidenced entities point to the same coin and direction
inside a predeclared causal lookback window. Admission reads no PnL and never
consults validation/OOS/forward. Only already executable, liquidatable and
economically reconciled TRAIN rows are scored afterwards.

Entity normalization reuses the public, point-in-time Copy-Vault consensus gate.
Missing identity evidence reduces effective independence and therefore fails
closed when the quorum cannot be proved. PAPER/READ-ONLY; selection merely
creates a freeze candidate and cannot certify the family.
"""
from __future__ import annotations

import json
import math
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from hl_observer.backtesting.copy_vault_protocol import (
    MAX_REFERENCE_LAG_MS,
    MAX_TARGET_LAG_MS,
)
from hl_observer.backtesting.train_statistics import (
    exact_lcb_rank_value,
    exact_net_rank_value,
    profit_factor_above_one,
    select_unambiguous_lcb_candidate,
    stable_hash,
    summarize_train_rows,
    top_positive_share_within_limit,
)
from hl_observer.economics.numeric import (
    USD_RECONCILIATION_ABS_TOLERANCE,
    decimal_difference,
    decimal_sum,
    decimal_value,
    float_not_above,
)
from hl_observer.following.entity_consensus import entity_consensus_gate
from hl_observer.instrument_identity import preserve_native_instrument_symbol

SCHEMA_VERSION = "hypersmart.copy_vault_vnext_train.v1"
MECHANISM = "copy_vault_vnext_causal_multiwallet_consensus"
CONSENSUS_WINDOWS_MS = (30_000, 120_000, 300_000)
MIN_DISTINCT_WALLETS = (2, 3)
MIN_TRAIN_TRADES = 8
MIN_DISTINCT_DAYS = 3
MIN_DISTINCT_REGIMES = 2
MAX_COIN_TRADE_SHARE = 0.65
MAX_VAULT_TRADE_SHARE = 0.50
MAX_TOP_POSITIVE_SHARE = 0.60
FAMILY_ALPHA = 0.05
IDENTITY_CLAIM = "ENTITY_NORMALIZED_STRICT_PUBLIC_OR_REPEATED_BEHAVIORAL_EVIDENCE"


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _strict_positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _reconciled_net(row: Mapping[str, Any]) -> Decimal | None:
    if row.get("economic_reconciliation_ok") is False:
        return None

    def amount(field: str) -> Decimal | None:
        exact = row.get(f"{field}_exact_decimal")
        return decimal_value(exact if exact is not None else row.get(field))

    net = amount("net_pnl_usd")
    gross = amount("gross_pnl_usd")
    entry_price = decimal_value(row.get("entry_price"))
    exit_price = decimal_value(row.get("exit_price"))
    quantity = decimal_value(row.get("quantity_exact_decimal")
                             if row.get("quantity_exact_decimal") is not None
                             else row.get("quantity"))
    direction = row.get("direction")
    costs = [
        amount(key)
        for key in (
            "fees_usd",
            "spread_cost_usd",
            "slippage_cost_usd",
            "latency_cost_usd",
        )
    ]
    if (
        net is None or gross is None or entry_price is None or exit_price is None
        or quantity is None or quantity <= 0
        or isinstance(direction, bool) or direction not in (-1, 1)
        or entry_price <= 0 or exit_price <= 0
        or any(cost is None or cost < 0 for cost in costs)
    ):
        return None
    try:
        expected_gross = (exit_price - entry_price) * quantity * Decimal(direction)
    except (ArithmeticError, ValueError):
        return None
    gross_delta = decimal_difference(expected_gross, gross)
    if (not expected_gross.is_finite() or gross_delta is None
            or gross_delta.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE):
        return None
    expected = decimal_sum(
        (gross, *(cost.copy_negate() for cost in costs if cost is not None))
    )
    reconciliation_delta = decimal_difference(expected, net)
    if (
        expected is None
        or reconciliation_delta is None
        or reconciliation_delta.copy_abs() > USD_RECONCILIATION_ABS_TOLERANCE
    ):
        return None
    # The tolerated discrepancy is uncertainty, never extra credited PnL.
    return min(net, expected)


def _reconciled(row: Mapping[str, Any]) -> bool:
    return _reconciled_net(row) is not None


def _execution_evidence_complete(row: Mapping[str, Any]) -> bool:
    positive_fields = (
        "entry_price",
        "exit_price",
        "notional_usd",
        "entry_capacity_usd",
        "exit_capacity_usd",
        "quantity",
    )
    nonnegative_fields = (
        "reference_lag_ms",
        "entry_target_lag_ms",
        "exit_target_lag_ms",
        "observed_latency_ms",
        "fees_usd",
        "spread_cost_usd",
        "slippage_cost_usd",
        "latency_cost_usd",
    )
    positive = {field: _number(row.get(field)) for field in positive_fields}
    nonnegative = {field: _number(row.get(field)) for field in nonnegative_fields}
    if any(value is None or value <= 0.0 for value in positive.values()):
        return False
    if any(value is None or value < 0.0 for value in nonnegative.values()):
        return False
    if (
        float(nonnegative["reference_lag_ms"]) > MAX_REFERENCE_LAG_MS
        or float(nonnegative["entry_target_lag_ms"]) > MAX_TARGET_LAG_MS
        or float(nonnegative["exit_target_lag_ms"]) > MAX_TARGET_LAG_MS
    ):
        return False
    notional = float(positive["notional_usd"])
    signal_ts = _strict_positive_int(row.get("signal_ts_ms"))
    entry_ts = _strict_positive_int(row.get("entry_ts_ms"))
    exit_ts = _strict_positive_int(row.get("exit_ts_ms"))
    if signal_ts is None or entry_ts is None or exit_ts is None or not signal_ts <= entry_ts < exit_ts:
        return False
    refs = row.get("execution_book_evidence_refs")
    if (
        row.get("execution_book_safe_evidence_status") != "SAFE_CAUSAL_COMPLETE"
        or not isinstance(refs, list)
    ):
        return False
    by_role = {
        ref.get("role"): ref for ref in refs if isinstance(ref, Mapping)
    }
    if not {"REFERENCE", "ENTRY", "EXIT"} <= set(by_role):
        return False
    catalog_ids: set[str] = set()
    for role, expected_ts in (("ENTRY", entry_ts), ("EXIT", exit_ts)):
        ref = by_role[role]
        dataset_id = ref.get("dataset_id")
        shard_sha = ref.get("shard_sha256")
        raw_sha = ref.get("raw_frame_sha256")
        catalog_sha = ref.get("source_catalog_sha256")
        exchange_ts = _strict_positive_int(ref.get("exchange_ts_ms"))
        received_ts = _strict_positive_int(ref.get("received_at_ms"))
        if (
            not isinstance(dataset_id, str) or not dataset_id.strip()
            or not all(isinstance(value, str) and len(value) == 64
                       and all(char in "0123456789abcdefABCDEF" for char in value)
                       for value in (shard_sha, raw_sha, catalog_sha))
            or ref.get("quality") != "SAFE"
            or ref.get("manifest_verified") is not True
            or ref.get("replay_compatible") is not True
            or exchange_ts is None or received_ts != expected_ts or received_ts < exchange_ts
        ):
            return False
        catalog_ids.add(catalog_sha.lower())
    if len(catalog_ids) != 1:
        return False
    if row.get("exact_l2_vwap_observed") is True:
        entry_depth = decimal_value(
            row.get("entry_executable_quote_depth_exact_decimal")
        )
        exit_depth = decimal_value(
            row.get("exit_executable_base_depth_exact_decimal")
        )
        quantity = decimal_value(row.get("quantity"))
        notional_decimal = decimal_value(positive["notional_usd"])
        return (
            entry_depth is not None
            and exit_depth is not None
            and quantity is not None
            and quantity > 0
            and notional_decimal is not None
            and entry_depth >= notional_decimal
            and exit_depth >= quantity
        )
    return (
        float(positive["entry_capacity_usd"]) >= notional
        and float(positive["exit_capacity_usd"]) >= notional
    )


def _train_rows(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    trades = report.get("trades")
    if not isinstance(trades, list):
        return []
    candidates: list[tuple[str, str, str, dict[str, Any]]] = []
    economic_fields = (
        "metaorder_id", "vault", "coin", "direction", "signal_ts_ms",
        "entry_ts_ms", "exit_ts_ms", "entry_price", "exit_price", "quantity",
        "notional_usd", "gross_pnl_usd", "fees_usd", "spread_cost_usd",
        "slippage_cost_usd", "latency_cost_usd", "net_pnl_usd",
        "execution_book_evidence_refs",
    )
    for raw in trades:
        if not isinstance(raw, Mapping):
            continue
        segment = str(raw.get("walk_forward_segment") or raw.get("segment") or "").lower()
        if segment != "train":
            continue
        trade_id = str(raw.get("trade_id") or "")
        vault = str(raw.get("vault") or "").strip().lower()
        coin = preserve_native_instrument_symbol(raw.get("coin"))
        direction = raw.get("direction")
        signal_ts_ms = _strict_positive_int(raw.get("signal_ts_ms"))
        conservative_net = _reconciled_net(raw)
        if (
            not trade_id
            or not vault
            or not coin
            or isinstance(direction, bool)
            or direction not in (-1, 1)
            or signal_ts_ms is None
            or raw.get("liquidatable_net") is not True
            or not _execution_evidence_complete(raw)
            or conservative_net is None
        ):
            continue
        accepted_net = float_not_above(conservative_net)
        if accepted_net is None:
            continue
        accepted = dict(raw)
        accepted["net_pnl_usd_exact_decimal"] = format(conservative_net, "f")
        accepted["net_pnl_usd"] = accepted_net
        signature = json.dumps(
            {key: raw.get(key) for key in economic_fields}
            | {"net_pnl_usd_exact_decimal": format(conservative_net, "f")},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        candidates.append((str(raw.get("metaorder_id") or "").strip(), trade_id, signature, accepted))

    by_trade_id: dict[str, list[tuple[str, str, str, dict[str, Any]]]] = {}
    for candidate in candidates:
        by_trade_id.setdefault(candidate[1], []).append(candidate)
    deduplicated = []
    for _trade_id, group in by_trade_id.items():
        if len({item[2] for item in group}) == 1:
            deduplicated.append(min(group, key=lambda item: item[0]))

    by_metaorder: dict[str, list[tuple[str, str, str, dict[str, Any]]]] = {}
    without_metaorder = []
    for candidate in deduplicated:
        if candidate[0]:
            by_metaorder.setdefault(candidate[0], []).append(candidate)
        else:
            without_metaorder.append(candidate)
    result = list(item[3] for item in without_metaorder)
    outcome_fields = ("coin", "direction", "net_pnl_usd_exact_decimal")
    for group in by_metaorder.values():
        outcomes = {
            json.dumps(
                {key: item[3].get(key) for key in outcome_fields},
                sort_keys=True, separators=(",", ":"), default=str,
            )
            for item in group
        }
        if len(outcomes) == 1:
            result.append(min(group, key=lambda item: (item[1], item[2]))[3])
    result.sort(key=lambda row: (int(row["signal_ts_ms"]), str(row["trade_id"])))
    return result


def _identity_vote(row: Mapping[str, Any]) -> dict[str, Any]:
    """Adapt a causal Copy-Vault row to the canonical entity-consensus schema."""

    direction = row.get("direction")
    signal_ts_ms = _strict_positive_int(row.get("signal_ts_ms"))
    return {
        "wallet": str(row.get("vault") or "").strip().lower(),
        "coin": preserve_native_instrument_symbol(row.get("coin")),
        "side": "long" if direction == 1 else "short",
        "ts_ms": signal_ts_ms,
        "size": _number(row.get("notional_usd")),
        "public_entity_id": row.get("public_entity_id"),
        "twap_cadence_ms": row.get("twap_cadence_ms"),
        "funding_profile": row.get("funding_profile"),
        "hedge_profile": row.get("hedge_profile"),
    }


def _causal_entity_keys(
    row: Mapping[str, Any], identity: Mapping[str, Any]
) -> tuple[str | None, str | None]:
    """Return the current wallet's causal economic entity key and inferred cluster."""

    current_vault = str(row.get("vault") or "").strip().lower()
    if not current_vault:
        return None, None
    cluster_id: str | None = None
    for cluster in identity.get("clusters") or []:
        if not isinstance(cluster, Mapping):
            continue
        wallets = {
            str(wallet).strip().lower()
            for wallet in (cluster.get("wallets") or [])
            if str(wallet).strip()
        }
        if current_vault in wallets:
            candidate = str(cluster.get("cluster_id") or "").strip()
            if candidate:
                cluster_id = candidate
            break
    if not cluster_id:
        return None, None
    public_entity_id = str(row.get("public_entity_id") or "").strip()
    concentration_key = (
        f"public:{public_entity_id}" if public_entity_id else f"cluster:{cluster_id}"
    )
    return concentration_key, cluster_id


def admit_consensus_train_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    window_ms: int,
    minimum_distinct_wallets: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Apply prior-only entity-normalized consensus; PnL is never read here."""

    valid_window_ms = _strict_positive_int(window_ms)
    valid_minimum_wallets = _strict_positive_int(minimum_distinct_wallets)
    if valid_window_ms is None or valid_minimum_wallets is None:
        return [], {"INVALID_CONSENSUS_PARAMETERS": len(rows)}
    reasons = Counter()
    normalized_rows: list[dict[str, Any]] = []
    for raw in rows:
        timestamp = _strict_positive_int(raw.get("signal_ts_ms"))
        direction = raw.get("direction")
        if timestamp is None or type(direction) is not int or direction not in (-1, 1):
            reasons["INVALID_SIGNAL_TIMESTAMP_OR_DIRECTION"] += 1
            continue
        normalized_rows.append(dict(raw))
    ordered = sorted(
        normalized_rows,
        key=lambda row: (
            _strict_positive_int(row["signal_ts_ms"]) or 0,
            str(row.get("trade_id") or ""),
        ),
    )
    admitted: list[dict[str, Any]] = []
    # Keep a rolling causal history for each native coin and direction. The
    # previous scan copied ordered[:index] for every signal, even though it
    # only used recent rows for the same market; this avoids that quadratic
    # prefix-copy cost without changing the consensus inputs.
    prior_by_market: dict[tuple[str, int], deque[dict[str, Any]]] = {}
    for row in ordered:
        timestamp = _strict_positive_int(row["signal_ts_ms"])
        if timestamp is None:
            reasons["INVALID_SIGNAL_TIMESTAMP_OR_DIRECTION"] += 1
            continue
        coin = preserve_native_instrument_symbol(row.get("coin"))
        direction = row["direction"]
        current_vault = str(row.get("vault") or "").lower()
        history = prior_by_market.setdefault((coin, direction), deque())
        cutoff = timestamp - valid_window_ms
        while history and (_strict_positive_int(history[0]["signal_ts_ms"]) or 0) < cutoff:
            history.popleft()
        supporting_rows: list[dict[str, Any]] = []
        prior_vaults: set[str] = set()
        for previous in history:
            previous_ts = _strict_positive_int(previous["signal_ts_ms"])
            if previous_ts is None:
                continue
            age = timestamp - previous_ts
            if age <= 0:
                continue
            vault = str(previous.get("vault") or "").lower()
            if vault and vault != current_vault:
                prior_vaults.add(vault)
                supporting_rows.append(previous)
        # Insert after snapshotting prior votes; same-time rows stay excluded.
        history.append(row)
        distinct_addresses = len(prior_vaults | {current_vault}) if current_vault else len(prior_vaults)
        if distinct_addresses < valid_minimum_wallets:
            reasons["INSUFFICIENT_PRIOR_DISTINCT_WALLET_CONSENSUS"] += 1
            continue
        identity = entity_consensus_gate(
            [_identity_vote(item) for item in [*reversed(supporting_rows), row]],
            min_independent_votes=float(valid_minimum_wallets),
            strict=True,
            as_of_ms=timestamp,
        )
        if identity.get("decision") != "ALLOW_SHADOW":
            reasons["ENTITY_INDEPENDENCE_NOT_PROVEN"] += 1
            continue
        concentration_key, cluster_id = _causal_entity_keys(row, identity)
        if not concentration_key or not cluster_id:
            reasons["ENTITY_CLUSTER_ASSIGNMENT_NOT_PROVEN"] += 1
            continue
        admitted.append(
            {
                **row,
                "consensus_window_ms": valid_window_ms,
                "minimum_distinct_wallets": valid_minimum_wallets,
                "prior_supporting_wallet_addresses": sorted(prior_vaults),
                "distinct_wallet_addresses_at_signal": distinct_addresses,
                "entity_cluster_count_at_signal": int(identity["entity_cluster_count"]),
                "effective_independent_votes_at_signal": float(identity["effective_independent_votes"]),
                "entity_independence_measurable": bool(identity["independence_measurable"]),
                "entity_consensus_warnings": list(identity.get("warnings") or []),
                "entity_concentration_key_at_signal": concentration_key,
                "entity_cluster_id_at_signal": cluster_id,
                "consensus_observation_policy": "STRICTLY_PRIOR_ENTITY_NORMALIZED_SAME_COIN_DIRECTION",
            }
        )
        reasons["ADMITTED"] += 1
    return admitted, dict(reasons)


def _concentration(rows: Sequence[Mapping[str, Any]], field: str) -> float:
    counts = Counter(str(row.get(field) or "UNKNOWN") for row in rows)
    return max(counts.values(), default=0) / max(1, len(rows))


def _distinct_regimes(rows: Sequence[Mapping[str, Any]]) -> int:
    """Count explicit TRAIN regime labels; missing evidence contributes no regime."""

    return len(
        {
            regime
            for row in rows
            if (regime := str(row.get("regime_id") or "").strip())
        }
    )


def explore_copy_vault_vnext_train(report: Mapping[str, Any]) -> dict[str, Any]:
    """Select a consensus freeze candidate without reopening heldout outcomes."""

    physical_freeze_blocked = report.get("provisional_without_physical_freeze") is True
    rows = _train_rows(report)
    grid = [
        (window, minimum)
        for window in CONSENSUS_WINDOWS_MS
        for minimum in MIN_DISTINCT_WALLETS
    ]
    trial_count = len(grid)
    variants: list[dict[str, Any]] = []
    for window, minimum in grid:
        admitted, diagnostics = admit_consensus_train_rows(
            rows,
            window_ms=window,
            minimum_distinct_wallets=minimum,
        )
        stats = summarize_train_rows(
            admitted,
            value_key="net_pnl_usd",
            timestamp_key="signal_ts_ms",
            trial_count=trial_count,
            family_alpha=FAMILY_ALPHA,
        )
        coin_share = _concentration(admitted, "coin")
        entity_share = _concentration(admitted, "entity_concentration_key_at_signal")
        distinct_regimes = _distinct_regimes(admitted)
        net = decimal_value(stats.get("net_pnl_usd_exact_decimal"))
        lcb = decimal_value(stats.get("total_lcb_usd_exact_decimal"))
        train_statistics_eligible = bool(
            len(admitted) >= MIN_TRAIN_TRADES
            and int(stats.get("distinct_days") or 0) >= MIN_DISTINCT_DAYS
            and distinct_regimes >= MIN_DISTINCT_REGIMES
            and net is not None
            and net > 0
            and profit_factor_above_one(stats)
            and stats.get("lcb_status") == "MEASURED"
            and lcb is not None
            and lcb > 0
            and coin_share <= MAX_COIN_TRADE_SHARE
            and entity_share <= MAX_VAULT_TRADE_SHARE
            and top_positive_share_within_limit(stats, MAX_TOP_POSITIVE_SHARE)
        )
        variants.append(
            {
                "consensus_window_ms": int(window),
                "minimum_distinct_wallets": int(minimum),
                "statistics": stats,
                "distinct_regimes": distinct_regimes,
                "minimum_distinct_regimes": MIN_DISTINCT_REGIMES,
                "largest_coin_trade_share": coin_share,
                "largest_vault_trade_share": entity_share,
                "largest_entity_trade_share": entity_share,
                "concentration_unit": "CAUSAL_ECONOMIC_ENTITY",
                "diagnostics": diagnostics,
                "train_statistics_eligible": train_statistics_eligible,
                "eligible": train_statistics_eligible and not physical_freeze_blocked,
            }
        )
    diagnostic_rows = [row for row in variants if row["train_statistics_eligible"]]
    # Diagnostics may name the nominal top row but never authorize a freeze.
    # The separate resolution status makes an overlapping rank explicit.
    diagnostic_selected = max(
        diagnostic_rows,
        key=lambda row: (
            exact_lcb_rank_value(row["statistics"] or {}),
            exact_net_rank_value(row["statistics"] or {}),
            int((row["statistics"] or {}).get("sample_count") or 0),
        ),
        default=None,
    )
    _, diagnostic_selection_resolution = select_unambiguous_lcb_candidate(
        diagnostic_rows
    )
    eligible_rows = [row for row in variants if row["eligible"]]
    selected, selection_resolution = select_unambiguous_lcb_candidate(eligible_rows)
    freeze_candidate = (
        {
            "mechanism": MECHANISM,
            "consensus_window_ms": selected["consensus_window_ms"],
            "minimum_distinct_wallets": selected["minimum_distinct_wallets"],
            "minimum_distinct_regimes": MIN_DISTINCT_REGIMES,
            "identity_claim": IDENTITY_CLAIM,
            "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        }
        if selected
        else None
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "mechanism": MECHANISM,
        "status": (
            "BASE_COPY_PARAMETERS_NOT_PHYSICALLY_FROZEN"
            if physical_freeze_blocked
            else "TRAIN_ELIGIBLE_TO_FREEZE"
            if selected
            else "NO_ROBUST_TRAIN_CANDIDATE"
        ),
        "selection_eligible": selected is not None,
        "selection_numeric_resolution": selection_resolution,
        "diagnostic_selection_numeric_resolution": diagnostic_selection_resolution,
        "physical_freeze_allowed": selected is not None,
        "selection_scope": "TRAIN_ONLY_PRE_FREEZE",
        "heldout_evaluated": False,
        "base_parameters_already_frozen": True,
        "physical_freeze_blocked": physical_freeze_blocked,
        "diagnostic_only": physical_freeze_blocked,
        "diagnostic_train_candidate": diagnostic_selected,
        "diagnostic_train_candidate_count": len(diagnostic_rows),
        "diagnostic_not_admitted_pnl": physical_freeze_blocked,
        "identity_claim": IDENTITY_CLAIM,
        "train_rows_seen": len(rows),
        "fixed_grid": {
            "consensus_windows_ms": list(CONSENSUS_WINDOWS_MS),
            "minimum_distinct_wallets": list(MIN_DISTINCT_WALLETS),
            "minimum_distinct_regimes": MIN_DISTINCT_REGIMES,
            "trial_count": trial_count,
        },
        "selected": selected,
        "freeze_candidate": freeze_candidate,
        "freeze_candidate_sha256": stable_hash(freeze_candidate) if freeze_candidate else None,
        "variants": variants,
        "paper_read_only": True,
        "real_execution": False,
    }


__all__ = [
    "MECHANISM",
    "SCHEMA_VERSION",
    "admit_consensus_train_rows",
    "explore_copy_vault_vnext_train",
]
