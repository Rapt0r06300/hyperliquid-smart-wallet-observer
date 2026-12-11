"""Research verdict after causal OOS, walk-forward and forward-paper checks."""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from hl_observer.backtesting.validation_gates import (
    max_drawdown,
    profit_factor,
    run_validation_gates,
)

_KNOWN_FILL_STATUSES = {
    "FILLED",
    "PARTIAL",
    "NO_FILL",
    "NO_BOOK",
    "STALE_BOOK",
    "QUALITY_BLOCKED",
    "INVALID_INTENT",
    "UNMEASURABLE",
}
_HASH_CHARS = frozenset("0123456789abcdef")


@dataclass(frozen=True, slots=True)
class ResearchVerdict:
    verdict: str
    reason: str
    backtest: Mapping[str, Any]
    forward: Mapping[str, Any]
    quality_violations: int
    reconciliation_violations: int
    paper_only: bool = True
    real_execution: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "reason": self.reason,
            "backtest": dict(self.backtest),
            "forward": dict(self.forward),
            "quality_violations": self.quality_violations,
            "reconciliation_violations": self.reconciliation_violations,
            "paper_only": True,
            "real_execution": False,
            "profit_guaranteed": False,
        }


def evaluate_research_candidate(
    *,
    backtest_trades: Iterable[Any],
    forward_trades: Iterable[Any],
    evidence: Iterable[Mapping[str, Any]] = (),
    causal_events: Iterable[Mapping[str, Any]] = (),
    backtest_validation: Mapping[str, Any] | None = None,
    forward_binding: Mapping[str, Any] | None = None,
    min_backtest_trades: int = 30,
    min_backtest_pf: float = 1.10,
    min_oos_pf: float = 1.0,
    min_forward_trades: int = 10,
    min_forward_pf: float = 1.05,
    max_forward_drawdown_usdc: float = 25.0,
) -> ResearchVerdict:
    """Return PEPITE only with identity-bound post-freeze PAPER evidence.

    Numerical-only inputs remain useful for exploration, but cannot prove a
    frozen OOS or forward result. Missing proof is UNMEASURABLE; contradictory
    supplied proof is KILL.
    """
    evidence_rows = list(evidence)

    def valid_quality_score(row: Mapping[str, Any]) -> bool:
        fill = row.get("fill")
        if not isinstance(fill, Mapping):
            return False
        value = row.get("feed_quality_score")
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
            and 0.0 <= float(value) <= 100.0
        )

    quality_violations = sum(
        1 for row in evidence_rows if not _valid_forward_evidence_row(row, valid_quality_score)
    )
    reconciliation_violations = sum(
        1
        for row in evidence_rows
        if not isinstance(row, Mapping)
        or not isinstance(row.get("reconciliation"), Mapping)
        or row["reconciliation"].get("ok") is not True
    )
    backtest_rows = list(backtest_trades)
    forward_rows = list(forward_trades)
    causal_event_rows = list(causal_events)
    binding_status = _validate_forward_binding(
        backtest_rows,
        forward_rows,
        evidence_rows,
        forward_binding,
    )
    validation = backtest_validation if isinstance(backtest_validation, Mapping) else {}
    backtest_report = run_validation_gates(
        backtest_rows,
        events=causal_event_rows,
        min_trades=min_backtest_trades,
        min_pf=min_backtest_pf,
        min_oos_pf=min_oos_pf,
        dataset_rows=validation.get("dataset_rows"),
        evaluation_cutoff_ms=validation.get("evaluation_cutoff_ms"),
        split_plan=validation.get("split_plan"),
    )
    invalid_forward_pnls = _invalid_pnl_count(forward_rows)
    forward_pnls = _pnls(forward_rows)
    forward_pf = profit_factor(forward_pnls)
    forward_net = sum(forward_pnls)
    forward_dd = max_drawdown(forward_pnls)
    forward_report = {
        "trades": len(forward_pnls),
        "invalid_economic_rows": invalid_forward_pnls,
        "profit_factor": "inf" if forward_pf == float("inf") else round(forward_pf, 6),
        "net_pnl_usdc": round(forward_net, 10),
        "max_drawdown_usdc": round(forward_dd, 10),
        "min_trades": int(min_forward_trades),
        "min_profit_factor": float(min_forward_pf),
        "max_drawdown_limit_usdc": float(max_forward_drawdown_usdc),
        "identity_binding_status": binding_status["status"],
        "identity_binding_reason": binding_status["reason"],
    }
    if invalid_forward_pnls:
        return ResearchVerdict(
            verdict="KILL",
            reason="FORWARD_EVIDENCE_INVALID",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=quality_violations,
            reconciliation_violations=reconciliation_violations,
        )
    if binding_status["status"] == "INVALID":
        return ResearchVerdict(
            verdict="KILL",
            reason="FORWARD_VALIDATION_BINDING_INVALID",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=max(1, quality_violations),
            reconciliation_violations=reconciliation_violations,
        )
    if quality_violations or reconciliation_violations:
        return ResearchVerdict(
            verdict="KILL",
            reason="TRUTH_OR_DATA_QUALITY_VIOLATION",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=quality_violations,
            reconciliation_violations=reconciliation_violations,
        )
    if binding_status["status"] == "MISSING":
        return ResearchVerdict(
            verdict="UNMEASURABLE",
            reason="FORWARD_PROOF_BINDING_MISSING",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=quality_violations,
            reconciliation_violations=reconciliation_violations,
        )
    if not backtest_validation:
        return ResearchVerdict(
            verdict="UNMEASURABLE",
            reason="BACKTEST_VALIDATION_RECEIPT_MISSING",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=quality_violations,
            reconciliation_violations=reconciliation_violations,
        )
    if backtest_report.get("verdict") == "UNMEASURABLE":
        return ResearchVerdict(
            verdict="UNMEASURABLE",
            reason="BACKTEST_VALIDATION_UNMEASURABLE",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=0,
            reconciliation_violations=0,
        )
    if backtest_report.get("verdict") != "DEPLOY_CANDIDATE":
        return ResearchVerdict(
            verdict="KILL",
            reason="OOS_OR_WALK_FORWARD_FAILED",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=0,
            reconciliation_violations=0,
        )
    if len(forward_pnls) < int(min_forward_trades):
        return ResearchVerdict(
            verdict="FORWARD_PAPER",
            reason="FORWARD_SAMPLE_INSUFFICIENT",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=0,
            reconciliation_violations=0,
        )
    if (
        forward_pf < float(min_forward_pf)
        or forward_net <= 0
        or forward_dd > float(max_forward_drawdown_usdc)
    ):
        return ResearchVerdict(
            verdict="KILL",
            reason="FORWARD_PAPER_FAILED",
            backtest=backtest_report,
            forward=forward_report,
            quality_violations=0,
            reconciliation_violations=0,
        )
    return ResearchVerdict(
        verdict="PEPITE",
        reason="OOS_AND_FORWARD_PAPER_PASSED",
        backtest=backtest_report,
        forward=forward_report,
        quality_violations=0,
        reconciliation_violations=0,
    )


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in _HASH_CHARS for character in value)
    )


def _valid_forward_evidence_row(row: Mapping[str, Any], quality_check) -> bool:
    """Validate the existing TruthChain record contract, including its hash link."""
    if not isinstance(row, Mapping) or not quality_check(row):
        return False
    receipt_sha = row.get("receipt_sha256")
    if not _is_sha256(receipt_sha) or row.get("schema_version") != "alina.market_truth.evidence.v2":
        return False
    receipt_payload = dict(row)
    receipt_payload.pop("receipt_sha256", None)
    expected_receipt_sha = hashlib.sha256(
        json.dumps(
            receipt_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    if receipt_sha != expected_receipt_sha:
        return False
    fill = row.get("fill")
    reconciliation = row.get("reconciliation")
    event_ids = row.get("paper_event_ids")
    signal_id = row.get("signal_id")
    if (
        not isinstance(fill, Mapping)
        or not isinstance(reconciliation, Mapping)
        or reconciliation.get("ok") is not True
        or row.get("paper_only") is not True
        or row.get("real_execution") is not False
        or row.get("outcome") != "APPLIED"
        or fill.get("status") not in {"FILLED", "PARTIAL"}
        or fill.get("signal_id") != signal_id
        or row.get("source_event_id") != fill.get("source_event_id")
        or row.get("feed_quality_score") != fill.get("feed_quality_score")
        or not isinstance(signal_id, str)
        or not signal_id.strip()
        or type(row.get("signal_observable_at_ms")) is not int
        or row["signal_observable_at_ms"] <= 0
        or not isinstance(event_ids, (list, tuple))
        or not event_ids
        or any(not isinstance(value, str) or not value.strip() for value in event_ids)
        or len(event_ids) != len(set(event_ids))
    ):
        return False
    source_event_id = fill.get("source_event_id")
    if not isinstance(source_event_id, str) or not source_event_id.strip():
        return False
    material = "|".join(
        (
            signal_id,
            str(source_event_id or ""),
            ",".join(event_ids),
            "APPLIED",
        )
    )
    expected_chain_id = "truth:" + hashlib.sha256(material.encode("utf-8")).hexdigest()
    return row.get("chain_id") == expected_chain_id


def _validate_forward_binding(
    backtest_rows: list[Any],
    forward_rows: list[Any],
    evidence_rows: list[Mapping[str, Any]],
    binding: Mapping[str, Any] | None,
) -> dict[str, str]:
    if binding is None:
        return {"status": "MISSING", "reason": "FORWARD_PROOF_BINDING_MISSING"}
    if not isinstance(binding, Mapping):
        return {"status": "INVALID", "reason": "FORWARD_BINDING_NOT_A_MAPPING"}

    freeze_ts = binding.get("freeze_ts_ms")
    forward_start = binding.get("forward_started_at_ms")
    config_sha = binding.get("candidate_config_sha256")
    backtest_config_sha = binding.get("backtest_config_sha256")
    forward_config_sha = binding.get("forward_config_sha256")
    backtest_dataset_sha = binding.get("backtest_dataset_sha256")
    forward_dataset_sha = binding.get("forward_dataset_sha256")
    backtest_ids = binding.get("backtest_trade_ids")
    forward_ids = binding.get("forward_trade_ids")
    evidence_by_trade = binding.get("forward_evidence_chain_ids")
    if (
        binding.get("schema_version") != "alina.market_truth.forward_binding.v1"
        or type(freeze_ts) is not int
        or freeze_ts <= 0
        or type(forward_start) is not int
        or forward_start <= freeze_ts
        or not all(_is_sha256(value) for value in (config_sha, backtest_config_sha, forward_config_sha))
        or not (config_sha == backtest_config_sha == forward_config_sha)
        or not _is_sha256(backtest_dataset_sha)
        or not _is_sha256(forward_dataset_sha)
        or backtest_dataset_sha == forward_dataset_sha
        or not isinstance(backtest_ids, (list, tuple))
        or not isinstance(forward_ids, (list, tuple))
        or not backtest_ids
        or not forward_ids
        or not isinstance(evidence_by_trade, Mapping)
    ):
        return {"status": "INVALID", "reason": "FORWARD_BINDING_FIELDS_INVALID"}

    if any(
        not isinstance(value, str) or not value.strip()
        for value in (*backtest_ids, *forward_ids)
    ):
        return {"status": "INVALID", "reason": "INVALID_DECLARED_TRADE_ID"}

    def row_identities(rows: list[Any], expected_dataset: str, *, is_forward: bool):
        identities: list[str] = []
        for row in rows:
            if not isinstance(row, Mapping):
                return None
            raw_id = row.get("trade_id")
            timestamp = row.get("decision_ts_ms")
            if (
                not isinstance(raw_id, str)
                or not raw_id.strip()
                or type(timestamp) is not int
                or (is_forward and timestamp <= freeze_ts)
                or (is_forward and timestamp < forward_start)
                or row.get("candidate_config_sha256") != config_sha
                or row.get("dataset_sha256") != expected_dataset
                or not isinstance(row.get("signal_id"), str)
                or not row["signal_id"].strip()
            ):
                return None
            identities.append(raw_id.strip())
        return identities if len(identities) == len(set(identities)) else None

    observed_backtest_ids = row_identities(
        backtest_rows, backtest_dataset_sha, is_forward=False
    )
    observed_forward_ids = row_identities(
        forward_rows, forward_dataset_sha, is_forward=True
    )
    declared_backtest_ids = list(backtest_ids)
    declared_forward_ids = list(forward_ids)
    backtest_timestamps = [
        row["decision_ts_ms"] for row in backtest_rows if isinstance(row, Mapping)
    ]
    if (
        observed_backtest_ids is None
        or observed_forward_ids is None
        or len(declared_backtest_ids) != len(set(declared_backtest_ids))
        or len(declared_forward_ids) != len(set(declared_forward_ids))
        or set(observed_backtest_ids) != set(declared_backtest_ids)
        or set(observed_forward_ids) != set(declared_forward_ids)
        or set(declared_backtest_ids) & set(declared_forward_ids)
        or set(evidence_by_trade) != set(declared_forward_ids)
        or len(evidence_rows) != len(declared_forward_ids)
        or not backtest_timestamps
        or forward_start <= max(backtest_timestamps)
    ):
        return {"status": "INVALID", "reason": "TRADE_OR_EVIDENCE_IDENTITY_MISMATCH"}

    by_chain_id: dict[str, Mapping[str, Any]] = {}
    for row in evidence_rows:
        if not isinstance(row, Mapping):
            return {"status": "INVALID", "reason": "INVALID_FORWARD_EVIDENCE_ROW"}
        chain_id = row.get("chain_id")
        if not isinstance(chain_id, str) or chain_id in by_chain_id:
            return {"status": "INVALID", "reason": "DUPLICATE_FORWARD_EVIDENCE_CHAIN"}
        by_chain_id[chain_id] = row

    trades_by_id = {row["trade_id"].strip(): row for row in forward_rows}
    for trade_id in declared_forward_ids:
        chain_id = evidence_by_trade.get(trade_id)
        evidence_row = by_chain_id.get(chain_id) if isinstance(chain_id, str) else None
        trade = trades_by_id[trade_id]
        if (
            not isinstance(evidence_row, Mapping)
            or not _valid_forward_evidence_row(evidence_row, lambda row: True)
            or evidence_row.get("signal_id") != trade.get("signal_id")
            or evidence_row.get("signal_observable_at_ms") != trade.get("decision_ts_ms")
        ):
            return {"status": "INVALID", "reason": "FORWARD_EVIDENCE_NOT_BOUND_TO_TRADE"}
    return {"status": "VALID", "reason": "IDENTITIES_TIMESTAMPS_CONFIG_AND_RECEIPTS_MATCH"}


def _trade_pnl_value(trade: Any) -> Any:
    if isinstance(trade, (int, float)) and not isinstance(trade, bool):
        return trade
    if isinstance(trade, Mapping):
        return trade.get("net_pnl_usdc", trade.get("pnl"))
    return getattr(trade, "net_pnl_usdc", getattr(trade, "pnl", None))


def _invalid_pnl_count(trades: Iterable[Any]) -> int:
    invalid = 0
    for trade in trades:
        value = _trade_pnl_value(trade)
        try:
            if value is None or isinstance(value, bool) or not math.isfinite(float(value)):
                invalid += 1
        except (TypeError, ValueError, OverflowError):
            invalid += 1
    return invalid


def _pnls(trades: Iterable[Any]) -> list[float]:
    values: list[float] = []
    for trade in trades:
        value = _trade_pnl_value(trade)
        try:
            if value is not None and not isinstance(value, bool):
                numeric = float(value)
                if math.isfinite(numeric):
                    values.append(numeric)
        except (TypeError, ValueError, OverflowError):
            continue
    return values


__all__ = ["ResearchVerdict", "evaluate_research_candidate"]
