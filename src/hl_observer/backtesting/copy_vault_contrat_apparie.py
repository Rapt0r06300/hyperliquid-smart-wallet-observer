"""Contrat quotidien apparié TRAIN et hachage canonique (extraits de copy_vault_local_lab.py).

12/12/2026 : extraits tels quels pour ramener copy_vault_local_lab.py sous son plafond de lignes
(tests/test_invariants_architecture.py, 4944). Aucun comportement ne change : le labo local importe ces
deux fonctions d'ici, sous les mêmes noms.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from hl_observer.backtesting.copy_vault_protocol import PAPER_EQUITY_USD, PAPER_LEVERAGE

PAPER_CAPITAL_USD = PAPER_EQUITY_USD


def _canonical_json_sha256(value: object) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _paired_train_comparison_contract(
    baseline: Mapping[str, Any] | None,
    candidate: Mapping[str, Any],
    *,
    source_catalog_sha256: object,
    source_asset_inventory_sha256: object,
    selection_digest: object,
    engine_source_sha256: object,
    trial_count: int,
) -> dict[str, Any] | None:
    """Bind a TRAIN-only daily comparison to the same current replay inputs.

    This receipt supports exploratory paired analysis only.  It never certifies a
    challenger, OOS result, forward observation, or champion promotion.
    """
    if not isinstance(baseline, Mapping) or not isinstance(candidate, Mapping):
        return None
    identity_fields = {
        "source_catalog_sha256": source_catalog_sha256,
        "source_asset_inventory_sha256": source_asset_inventory_sha256,
        "selection_digest": selection_digest,
        "engine_source_sha256": engine_source_sha256,
    }
    if any(
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
        for value in identity_fields.values()
    ) or type(trial_count) is not int or trial_count < 1:
        return None
    baseline_stats = baseline.get("calendar_day_statistics")
    candidate_stats = candidate.get("calendar_day_statistics")
    if not isinstance(baseline_stats, Mapping) or not isinstance(
        candidate_stats, Mapping
    ):
        return None
    days = baseline_stats.get("calendar_day_starts_ms")
    values = baseline_stats.get("calendar_day_net_pnl_usd_exact_decimal")
    if (
        baseline_stats.get("status") != "MEASURABLE"
        or candidate_stats.get("status") != "MEASURABLE"
        or not isinstance(days, list)
        or not days
        or days != candidate_stats.get("calendar_day_starts_ms")
        or not isinstance(values, list)
        or len(values) != len(days)
        or not isinstance(
            candidate_stats.get("calendar_day_net_pnl_usd_exact_decimal"), list
        )
        or len(candidate_stats["calendar_day_net_pnl_usd_exact_decimal"]) != len(days)
        or baseline.get("start_ms") != candidate.get("start_ms")
        or baseline.get("end_ms") != candidate.get("end_ms")
        or baseline.get("eligible") is not True
        or candidate.get("eligible") is not True
        or baseline.get("economic_valuation_status") != "MEASURED_OR_NO_SETTLEMENT"
        or candidate.get("economic_valuation_status") != "MEASURED_OR_NO_SETTLEMENT"
        or baseline.get("paper_read_only") is not True
        or candidate.get("paper_read_only") is not True
        or baseline.get("real_execution") is not False
        or candidate.get("real_execution") is not False
    ):
        return None
    for segment in (baseline, candidate):
        funding = segment.get("funding_receipt")
        if not isinstance(funding, Mapping) or funding.get("status") not in {
            "MEASURED_ZERO_NO_SETTLEMENT_CROSSED", "MEASURED",
        }:
            return None
    start_ms, end_ms = baseline.get("start_ms"), baseline.get("end_ms")
    if type(start_ms) is not int or type(end_ms) is not int or end_ms <= start_ms:
        return None
    dataset_identity_sha256 = _canonical_json_sha256(identity_fields)
    # The existing engine fingerprint is a closure over the active evaluation
    # path. Role-scoped digests retain that complete identity without pretending
    # that separate cost/execution source manifests already exist.
    cost_model_sha256 = _canonical_json_sha256({
        "engine_source_sha256": engine_source_sha256,
        "identity_scope": "FULL_ACTIVE_ENGINE_SOURCE_CLOSURE",
        "role": "COST_MODEL",
    })
    execution_model_sha256 = _canonical_json_sha256({
        "engine_source_sha256": engine_source_sha256,
        "identity_scope": "FULL_ACTIVE_ENGINE_SOURCE_CLOSURE",
        "role": "EXECUTION_MODEL",
    })
    return {
        "schema_version": "hypersmart.copy_vault_paired_daily_contract.v1",
        "segment": "train",
        "dataset_identity_sha256": dataset_identity_sha256,
        "engine_source_sha256": engine_source_sha256,
        "cost_model_sha256": cost_model_sha256,
        "execution_model_sha256": execution_model_sha256,
        "calendar_day_starts_ms_sha256": _canonical_json_sha256(days),
        "window_start_ms": start_ms,
        "window_end_ms": end_ms,
        "trial_count": trial_count,
        "paper_capital_usd": PAPER_CAPITAL_USD,
        "paper_leverage": PAPER_LEVERAGE,
        "observation_mode": "HISTORICAL_TRAIN_EXPLORATORY",
        "promotion_eligible": False,
        "paper_read_only": True,
        "real_execution": False,
    }
