#!/usr/bin/env python3
"""Persist the current ANALYZE scoreboard as an epoch-bound Dataset V2 receipt."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Mapping

from hl_observer.alerts.durability import SingleWriterFileLock
from hl_observer.economics.proof_binding import audit_economic_contract_receipt
from hl_observer.simulation.economic_family_scoreboard import promotion_verdict
from hl_observer.strategies.active_scope import active_strategy_families

ACTIVE_FAMILIES = tuple(sorted(active_strategy_families()))


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """Publish one JSON artifact atomically and preserve the old file on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"refusing symlink output: {path}")
    serialized = json.dumps(
        payload, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False
    ) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            descriptor = -1
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise ValueError(f"refusing symlink output: {path}")
        os.replace(temporary, path)
        temporary = None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def _lock_path_for(target: Path) -> Path:
    identity = os.path.normcase(str(target.resolve(strict=False)))
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return Path(tempfile.gettempdir()) / "alina_scoreboard_locks" / f"{key}.lock"


def _digest(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        return None
    return parsed


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdefABCDEF" for character in value)
    )


def _required_int_fields(
    value: object, fields: tuple[str, ...]
) -> dict[str, int] | None:
    if not isinstance(value, Mapping):
        return None
    result: dict[str, int] = {}
    for field in fields:
        item = value.get(field)
        if isinstance(item, bool) or not isinstance(item, int):
            return None
        result[field] = item
    return result


def _eligible_comparison_context(
    source: Mapping[str, Any], identity: Mapping[str, Any], stage: str
) -> tuple[dict[str, Any] | None, list[str]]:
    """Return a context only for complete, independently re-audited proof inputs."""
    if source.get("family") != "copy_vault":
        return None, ["FAMILY_MISMATCH"]
    verdict = source.get("verdict")
    if not isinstance(verdict, str) or verdict not in {"PROVEN", "PROMOTE"}:
        return None, ["VERDICT_NOT_PROVEN"]
    if source.get("measurement_status") != "MEASURED":
        return None, ["MEASUREMENT_NOT_PROVEN"]
    if source.get("comparison_metric_source") != "proof_net_pnl_usd":
        return None, ["METRIC_NOT_PROOF_NET"]
    proof_net = _number(source.get("proof_net_pnl_usd"))
    comparison_net = _number(source.get("comparison_metric_usd"))
    if proof_net is None or comparison_net is None or comparison_net != proof_net:
        return None, ["PROOF_METRIC_MISMATCH"]
    proof_economics = source.get("proof_economics")
    proof_economics_net = (
        _number(proof_economics.get("net_pnl_usd"))
        if isinstance(proof_economics, Mapping)
        else None
    )
    try:
        recomputed_verdict, _ = promotion_verdict(source)
    except (TypeError, ValueError, KeyError, OverflowError):
        recomputed_verdict = None
    if (
        recomputed_verdict != "PROMOTE"
        or source.get("positive_net_proof") is not True
        or source.get("quality_gates_passed") is not True
        or proof_economics_net != proof_net
    ):
        return None, ["CANONICAL_PROMOTION_GATES_NOT_PASSED"]

    contract = source.get("economic_contract")
    if not isinstance(contract, Mapping):
        return None, ["ECONOMIC_CONTRACT_MISSING"]
    try:
        audited_binding = audit_economic_contract_receipt(
            contract,
            expected_family="copy_vault",
            require_certifiable_mode=True,
        )
    except (TypeError, ValueError, KeyError) as exc:
        return None, [f"ECONOMIC_CONTRACT_INVALID:{type(exc).__name__}"]
    if audited_binding.get("family") != "COPY_VAULT":
        return None, ["ECONOMIC_CONTRACT_FAMILY_MISMATCH"]
    declared_binding = source.get("economic_binding")
    if (
        audited_binding.get("ready") is not True
        or not isinstance(declared_binding, Mapping)
        or declared_binding.get("ready") is not True
    ):
        return None, ["ECONOMIC_BINDING_NOT_READY"]
    binding_fields = (
        "family",
        "policy_version",
        "run_mode",
        "assumption_snapshot_hash",
        "formula_snapshot_hash",
        "numeric_provenance_hash",
        "reality_model_hash",
        "bundle_hash",
    )
    economic_identity: dict[str, Any] = {}
    for field in binding_fields:
        expected = audited_binding.get(field)
        declared = declared_binding.get(field)
        if field.endswith("_hash"):
            if not _is_sha256(expected) or declared != expected:
                return None, [f"ECONOMIC_BINDING_MISMATCH:{field}"]
            expected = str(expected).lower()
        elif not isinstance(expected, str) or not expected.strip() or declared != expected:
            return None, [f"ECONOMIC_BINDING_MISMATCH:{field}"]
        economic_identity[field] = expected

    capital = _number(source.get("starting_capital_usd"))
    if capital is None or capital <= 0:
        return None, ["CAPITAL_MISSING_OR_INVALID"]
    provenance = source.get("dataset_provenance")
    fingerprint = (
        provenance.get("dataset_fingerprint")
        if isinstance(provenance, Mapping)
        else None
    )
    if not _is_sha256(fingerprint):
        return None, ["DATASET_FINGERPRINT_MISSING_OR_INVALID"]

    period = source.get("period")
    period = period if isinstance(period, Mapping) else {}
    walk_forward = _required_int_fields(
        period.get("walk_forward_bounds"),
        (
            "train_start_ms",
            "train_end_ms",
            "validation_start_ms",
            "validation_end_ms",
            "oos_start_ms",
            "oos_end_ms",
        ),
    )
    proof_window = _required_int_fields(
        period.get("proof_window"),
        (
            "frozen_at_ms",
            "proof_start_ms",
            "completed_cutoff_exclusive_ms",
            "oos_day_start_ms",
            "oos_day_end_ms",
            "forward_start_ms",
            "forward_end_ms",
        ),
    )
    if walk_forward is None or proof_window is None:
        return None, ["MARKET_WINDOWS_INCOMPLETE"]
    if not (
        walk_forward["train_start_ms"] <= walk_forward["train_end_ms"]
        < walk_forward["validation_start_ms"] <= walk_forward["validation_end_ms"]
        < walk_forward["oos_start_ms"] <= walk_forward["oos_end_ms"]
        and proof_window["frozen_at_ms"] < proof_window["proof_start_ms"]
        == proof_window["oos_day_start_ms"] <= proof_window["oos_day_end_ms"]
        < proof_window["forward_start_ms"] <= proof_window["forward_end_ms"]
        < proof_window["completed_cutoff_exclusive_ms"]
    ):
        return None, ["MARKET_WINDOWS_INVALID"]

    try:
        contract_digest = _digest(dict(contract))
    except (TypeError, ValueError, OverflowError):
        return None, ["ECONOMIC_CONTRACT_NOT_CANONICAL_JSON"]
    context = {
        "analysis_stage": stage,
        "phase_epoch": identity.get("phase_epoch"),
        "source_collection_epoch": identity.get("source_collection_epoch"),
        "dataset_selection_id": identity.get("dataset_selection_id"),
        "unit_id": identity.get("unit_id"),
        "metric": {"name": "proof_net_pnl_usd", "unit": "USD"},
        "starting_capital_usd": capital,
        "dataset_fingerprint": str(fingerprint).lower(),
        "walk_forward_bounds": walk_forward,
        "proof_window": proof_window,
        "economic_binding": economic_identity,
        "economic_contract_sha256": contract_digest,
    }
    return context, []


def build_improvement_ledger(
    scoreboard: Mapping[str, Any],
    previous: Mapping[str, Any] | None,
    *,
    campaign_id: str,
    phase_epoch: int,
    source_collection_epoch: int,
    dataset_selection_id: str,
    code_sha: str,
    analysis_stage: str = "SCOREBOARD",
    evidence_tag: str | None = None,
    evidence_repository: str | None = None,
    unit_id: str | None = None,
) -> dict[str, Any]:
    """Compare only audited proof metrics from an identical economic context."""
    previous = dict(previous or {})
    previous_integrity = "NO_PREVIOUS"
    supplied_digest = previous.get("ledger_digest")
    if supplied_digest is not None:
        prior_body = dict(previous)
        prior_body.pop("ledger_digest", None)
        try:
            calculated_digest = _digest(prior_body)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("previous improvement ledger digest payload is invalid") from exc
        if supplied_digest != calculated_digest:
            raise ValueError("previous improvement ledger digest mismatch")
        previous_integrity = "DIGEST_VERIFIED"
    elif previous:
        previous_integrity = "LEGACY_UNSEALED_NOT_TRUSTED"

    prior_families = previous.get("families")
    if not isinstance(prior_families, Mapping):
        prior_families = {}
    scoreboard_families = scoreboard.get("families")
    if not isinstance(scoreboard_families, Mapping):
        scoreboard_families = {}
    stage = str(analysis_stage or "SCOREBOARD").upper()
    allowed_stages = {"BACKTEST", "OOS", "FORWARD_PAPER", "PNL_PROOF", "SCOREBOARD"}
    if stage not in allowed_stages:
        raise ValueError(f"unsupported improvement stage: {stage}")

    families: dict[str, Any] = {}
    scoreboard_sha256 = _digest(dict(scoreboard))
    stage_priority = ("SCOREBOARD", "PNL_PROOF", "FORWARD_PAPER", "OOS", "BACKTEST")

    for family in ACTIVE_FAMILIES:
        source = scoreboard_families.get(family)
        source = source if isinstance(source, Mapping) else {}
        candidate_net = _number(source.get("comparison_metric_usd"))
        metric_source = str(source.get("comparison_metric_source") or "") or None
        if candidate_net is None:
            candidate_net = _number(source.get("proof_net_pnl_usd"))
            if candidate_net is not None:
                metric_source = metric_source or "proof_net_pnl_usd"
            else:
                observed = _number(source.get("net_pnl_usd"))
                closed = _number(source.get("closed_positions"))
                if observed is not None and (closed or 0.0) > 0:
                    candidate_net = observed
                    metric_source = metric_source or "net_pnl_usd"
        prior = prior_families.get(family)
        prior = prior if isinstance(prior, Mapping) else {}

        prior_stages = prior.get("stages")
        if not isinstance(prior_stages, Mapping):
            prior_stages = {}
            if isinstance(prior.get("champion"), Mapping) or prior.get("history"):
                old_history = prior.get("history")
                prior_stages = {
                    "SCOREBOARD": {
                        "champion": prior.get("champion"),
                        "latest": prior.get("latest"),
                        "history": old_history if isinstance(old_history, list) else [],
                    }
                }
        stages = json.loads(json.dumps(dict(prior_stages), sort_keys=True))
        stage_row = stages.get(stage)
        stage_row = stage_row if isinstance(stage_row, Mapping) else {}
        history_value = stage_row.get("history")
        history = list(history_value) if isinstance(history_value, list) else []

        identity = {
            "campaign_id": campaign_id,
            "analysis_stage": stage,
            "phase_epoch": phase_epoch,
            "source_collection_epoch": source_collection_epoch,
            "dataset_selection_id": dataset_selection_id,
            "code_sha": code_sha,
            "unit_id": str(unit_id) if unit_id is not None else None,
        }
        same_identity = [
            row for row in history
            if isinstance(row, Mapping)
            and all(row.get(key) == value for key, value in identity.items())
        ]
        current_exact = next(
            (
                row for row in reversed(same_identity)
                if row.get("scoreboard_sha256") == scoreboard_sha256
                and row.get("comparison_policy") == "proof_context_v1"
            ),
            None,
        )
        conflicting_identity = next(
            (
                row for row in reversed(same_identity)
                if row.get("scoreboard_sha256") != scoreboard_sha256
            ),
            None,
        )

        groups_value = stage_row.get("comparison_groups")
        groups = (
            json.loads(json.dumps(dict(groups_value), sort_keys=True))
            if isinstance(groups_value, Mapping)
            else {}
        )
        if previous and previous_integrity != "DIGEST_VERIFIED":
            groups = {}
        legacy_champion = stage_row.get("legacy_unverified_champion")
        if legacy_champion is None and isinstance(stage_row.get("champion"), Mapping):
            legacy_champion = dict(stage_row["champion"])

        if current_exact is not None:
            latest = dict(current_exact)
        elif conflicting_identity is not None:
            latest = {
                **identity,
                "net_pnl_usd": candidate_net,
                "metric_source": metric_source,
                "status": "CONFLIT_IDENTITE",
                "status_reasons": ["SAME_IDENTITY_DIFFERENT_SCOREBOARD_SHA256"],
                "verdict": source.get("verdict"),
                "measurement_status": source.get("measurement_status"),
                "scoreboard_sha256": scoreboard_sha256,
                "conflicting_scoreboard_sha256": conflicting_identity.get(
                    "scoreboard_sha256"
                ),
                "paper_read_only": True,
                "real_execution": False,
                "comparison_policy": "proof_context_v1",
            }
            history.append(latest)
        else:
            context, context_issues = _eligible_comparison_context(source, identity, stage)
            proof_gate_reasons = {
                "FAMILY_MISMATCH",
                "VERDICT_NOT_PROVEN",
                "MEASUREMENT_NOT_PROVEN",
                "METRIC_NOT_PROOF_NET",
                "PROOF_METRIC_MISMATCH",
                "CANONICAL_PROMOTION_GATES_NOT_PASSED",
                "ECONOMIC_CONTRACT_MISSING",
                "ECONOMIC_CONTRACT_FAMILY_MISMATCH",
                "ECONOMIC_BINDING_NOT_READY",
            }
            proof_ineligible = any(
                reason in proof_gate_reasons
                or reason.startswith(("ECONOMIC_BINDING_", "ECONOMIC_CONTRACT_INVALID"))
                for reason in context_issues
            )
            previous_champion_net: float | None = None
            delta: float | None = None
            group_id: str | None = None
            context_digest: str | None = None
            if candidate_net is None:
                status = "NON_MESURABLE"
                status_reasons = ["NET_METRIC_MISSING"]
            elif proof_ineligible:
                status = "OBSERVATION_NON_PROUVEE"
                status_reasons = context_issues
            elif context is None:
                status = "NON_COMPARABLE"
                status_reasons = context_issues
            else:
                context_digest = _digest(context)
                group_id = context_digest
                group_value = groups.get(group_id)
                group = group_value if isinstance(group_value, Mapping) else None
                if group_value is not None and (
                    group is None or group.get("context") != context
                ):
                    status = "CONFLIT_CONTEXTE"
                    status_reasons = ["COMPARISON_CONTEXT_HASH_MISMATCH"]
                else:
                    champion_value = group.get("champion") if group else None
                    champion = champion_value if isinstance(champion_value, Mapping) else None
                    previous_champion_net = (
                        _number(champion.get("net_pnl_usd")) if champion else None
                    )
                    if champion is None or previous_champion_net is None:
                        status = "REFERENCE_ETABLIE"
                        status_reasons = []
                    else:
                        delta = round(candidate_net - previous_champion_net, 12)
                        status = "AMELIORATION" if delta > 0 else "PAS_D_AMELIORATION"
                        status_reasons = []

            latest = {
                **identity,
                "net_pnl_usd": candidate_net,
                "metric_source": metric_source,
                "previous_champion_net_pnl_usd": previous_champion_net,
                "delta_vs_previous_champion_usd": delta,
                "status": status,
                "status_reasons": status_reasons,
                "verdict": source.get("verdict"),
                "measurement_status": source.get("measurement_status"),
                "evidence_tag": evidence_tag,
                "evidence_repository": evidence_repository,
                "scoreboard_sha256": scoreboard_sha256,
                "comparison_group_id": group_id,
                "comparison_context_sha256": context_digest,
                "comparison_context": context,
                "paper_read_only": True,
                "real_execution": False,
                "comparison_policy": "proof_context_v1",
            }
            history.append(latest)

            if context is not None and group_id is not None and status in {
                "REFERENCE_ETABLIE", "AMELIORATION"
            }:
                groups[group_id] = {
                    "context": context,
                    "champion": {
                        **identity,
                        "net_pnl_usd": candidate_net,
                        "metric_source": "proof_net_pnl_usd",
                        "evidence_tag": evidence_tag,
                        "evidence_repository": evidence_repository,
                        "scoreboard_sha256": scoreboard_sha256,
                        "comparison_context_sha256": context_digest,
                    },
                }

        valid_group_champions: list[Mapping[str, Any]] = []
        invalid_group_present = False
        for group_id, group in groups.items():
            try:
                valid_context = (
                    isinstance(group, Mapping)
                    and isinstance(group.get("context"), Mapping)
                    and _digest(group["context"]) == group_id
                    and isinstance(group.get("champion"), Mapping)
                    and group["champion"].get("comparison_context_sha256") == group_id
                    and _is_sha256(group["champion"].get("scoreboard_sha256"))
                )
            except (TypeError, ValueError, OverflowError):
                valid_context = False
            if valid_context:
                valid_group_champions.append(group["champion"])
            else:
                invalid_group_present = True
        stage_champion = (
            dict(valid_group_champions[0])
            if len(valid_group_champions) == 1 and not invalid_group_present and len(groups) == 1
            else None
        )
        stages[stage] = {
            "champion": stage_champion,
            "legacy_unverified_champion": legacy_champion,
            "latest": latest,
            "history": history,
            "comparison_groups": groups,
        }

        for existing_stage, existing_value in list(stages.items()):
            if existing_stage == stage or not isinstance(existing_value, Mapping):
                continue
            archived = dict(existing_value)
            existing_champion = archived.get("champion")
            existing_groups = archived.get("comparison_groups")
            if previous_integrity != "DIGEST_VERIFIED":
                if isinstance(existing_champion, Mapping):
                    archived.setdefault(
                        "legacy_unverified_champion", dict(existing_champion)
                    )
                if isinstance(existing_groups, Mapping) and existing_groups:
                    archived["legacy_unverified_comparison_groups"] = dict(existing_groups)
                archived["comparison_groups"] = {}
                archived["champion"] = None
            elif not isinstance(existing_groups, Mapping) or not existing_groups:
                if isinstance(existing_champion, Mapping):
                    archived.setdefault(
                        "legacy_unverified_champion", dict(existing_champion)
                    )
                archived["champion"] = None
            else:
                verified = []
                invalid = False
                for existing_group_id, existing_group in existing_groups.items():
                    try:
                        is_valid = (
                            isinstance(existing_group, Mapping)
                            and isinstance(existing_group.get("context"), Mapping)
                            and _digest(existing_group["context"]) == existing_group_id
                            and isinstance(existing_group.get("champion"), Mapping)
                            and existing_group["champion"].get(
                                "comparison_context_sha256"
                            ) == existing_group_id
                            and _is_sha256(
                                existing_group["champion"].get("scoreboard_sha256")
                            )
                        )
                    except (TypeError, ValueError, OverflowError):
                        is_valid = False
                    if is_valid:
                        verified.append(existing_group["champion"])
                    else:
                        invalid = True
                archived["champion"] = (
                    dict(verified[0])
                    if len(verified) == 1 and not invalid and len(existing_groups) == 1
                    else None
                )
            stages[existing_stage] = archived

        reference_stage = next(
            (
                name for name in stage_priority
                if isinstance(stages.get(name), Mapping)
                and isinstance(stages[name].get("champion"), Mapping)
            ),
            None,
        )
        reference = (
            dict(stages[reference_stage]["champion"])
            if reference_stage is not None
            else None
        )
        families[family] = {
            "champion": reference,
            "reference_stage": reference_stage,
            "latest": latest,
            "stages": stages,
        }

    body = {
        "schema": "alina.economic_improvement_ledger.v3",
        "policy": "PREUVE_NETTE_COMPARABLE_PAR_IDENTITE_DONNEES_FENETRES_COUTS_ET_CAPITAL",
        "previous_ledger_integrity": previous_integrity,
        "comparison_metric": "proof_net_pnl_usd_apres_couts_en_usd",
        "amelioration_stricte_requise": True,
        "families": families,
        "paper_only": True,
        "read_only": True,
        "real_execution": False,
    }
    body["ledger_digest"] = _digest(body)
    return body


def build_receipt(
    manifest: Mapping[str, Any],
    scoreboard: Mapping[str, Any],
    *,
    evidence_tag: str,
    repository: str,
    unit_id: str,
    environment_receipt: Mapping[str, Any] | None = None,
    scoreboard_artifact_path: str | Path | None = None,
) -> dict[str, Any]:
    if manifest.get("schema_version") != "alina.resumable_campaign.v2":
        raise ValueError("scoreboard campaign must use resumable campaign v2")
    if manifest.get("kind") != "scoreboard" or manifest.get("creation_phase") != "ANALYZE":
        raise ValueError("receipt requires an ANALYZE scoreboard campaign")
    phase_epoch = manifest.get("phase_epoch")
    source_epoch = manifest.get("source_collection_epoch")
    if isinstance(phase_epoch, bool) or not isinstance(phase_epoch, int) or phase_epoch < 1:
        raise ValueError("invalid phase_epoch")
    if isinstance(source_epoch, bool) or not isinstance(source_epoch, int) or source_epoch < 1:
        raise ValueError("invalid source_collection_epoch")
    selection_id = str(manifest.get("dataset_selection_id") or "")
    code_sha = str(manifest.get("code_sha") or "")
    campaign_id = str(manifest.get("campaign_id") or "")
    cutoff = str(manifest.get("collection_cutoff_at_utc") or "")
    if not campaign_id or not selection_id or not cutoff:
        raise ValueError("campaign identity/selection/cutoff is incomplete")
    if len(code_sha) != 40 or any(ch not in "0123456789abcdef" for ch in code_sha.lower()):
        raise ValueError("invalid pinned code_sha")
    if scoreboard.get("schema_version") != "hypersmart.economic_family_scoreboards.v2":
        raise ValueError("unexpected economic scoreboard schema")
    if scoreboard.get("paper_read_only") is not True or scoreboard.get("real_execution") is not False:
        raise ValueError("scoreboard is not paper/read-only")
    declared_active = scoreboard.get("active_families")
    if not isinstance(declared_active, (list, tuple)):
        raise ValueError("scoreboard active family scope is missing or invalid")
    if list(map(str, declared_active)) != list(ACTIVE_FAMILIES):
        raise ValueError("scoreboard active family scope is stale or outside policy")
    if not evidence_tag or not repository:
        raise ValueError("durable evidence coordinates are required")

    scoreboard_copy = json.loads(json.dumps(dict(scoreboard), sort_keys=True))
    environment_copy = (
        json.loads(json.dumps(dict(environment_receipt), sort_keys=True))
        if isinstance(environment_receipt, Mapping)
        else None
    )
    if environment_copy is not None:
        if environment_copy.get("schema") != "alina.analysis_stage_artifact.v1":
            raise ValueError("unexpected analysis stage receipt schema")
        declared_scoreboard = environment_copy.get("scoreboard_artifact")
        if (
            scoreboard_artifact_path is None
            or not isinstance(declared_scoreboard, str)
            or not declared_scoreboard.strip()
        ):
            raise ValueError("scoreboard artifact path binding is missing")
        if Path(declared_scoreboard).resolve(strict=False) != Path(
            scoreboard_artifact_path
        ).resolve(strict=False):
            raise ValueError("scoreboard artifact path mismatch")
        supplied_artifact_digest = environment_copy.get("artifact_digest")
        stage_payload = dict(environment_copy)
        stage_payload.pop("artifact_digest", None)
        try:
            expected_artifact_digest = hashlib.sha256(
                json.dumps(
                    stage_payload, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            ).hexdigest()
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("invalid analysis stage receipt artifact digest payload") from exc
        if (
            not isinstance(supplied_artifact_digest, str)
            or len(supplied_artifact_digest) != 64
            or supplied_artifact_digest != expected_artifact_digest
        ):
            raise ValueError("analysis stage receipt artifact digest mismatch")
        if environment_copy.get("analysis_stage") != "SCOREBOARD":
            raise ValueError("environment receipt is not from SCOREBOARD stage")
        if environment_copy.get("paper_only") is not True or environment_copy.get("real_execution") is not False:
            raise ValueError("environment receipt is not paper/read-only")
        provenance = environment_copy.get("environment_provenance")
        if not isinstance(provenance, Mapping) or not provenance:
            raise ValueError("environment provenance missing from SCOREBOARD stage receipt")

    body = {
        "schema": "alina.analysis_scoreboard_receipt.v1",
        "campaign_id": campaign_id,
        "unit_id": str(unit_id),
        "phase_epoch": phase_epoch,
        "source_collection_epoch": source_epoch,
        "collection_cutoff_at_utc": cutoff,
        "dataset_selection_id": selection_id,
        "code_sha": code_sha,
        "evidence_repository": str(repository),
        "evidence_tag": str(evidence_tag),
        "scoreboard_sha256": _digest(scoreboard_copy),
        "scoreboard": scoreboard_copy,
        "environment_receipt_sha256": (
            _digest(environment_copy) if environment_copy is not None else None
        ),
        "environment_provenance": (
            environment_copy.get("environment_provenance")
            if environment_copy is not None
            else None
        ),
        "paper_only": True,
        "read_only": True,
        "real_execution": False,
    }
    body["receipt_digest"] = _digest(body)
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--campaign-manifest", required=True)
    parser.add_argument("--scoreboard", required=True)
    parser.add_argument("--evidence-tag", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--unit-id", required=True)
    parser.add_argument("--environment-receipt")
    parser.add_argument("--output", default="catalog/ANALYSIS_SCOREBOARD_RECEIPT.json")
    parser.add_argument("--improvement-ledger", default="catalog/ECONOMIC_IMPROVEMENT_LEDGER.json")
    args = parser.parse_args(argv)

    output = Path(args.output)
    ledger_path = Path(args.improvement_ledger)
    scoreboard_path = Path(args.scoreboard)
    environment_receipt = (
        _load(Path(args.environment_receipt)) if args.environment_receipt else None
    )
    output_identity = output.resolve(strict=False)
    ledger_identity = ledger_path.resolve(strict=False)
    if output_identity == ledger_identity:
        raise ValueError("output paths must be different")

    receipt = build_receipt(
        _load(Path(args.campaign_manifest)),
        _load(scoreboard_path),
        evidence_tag=args.evidence_tag,
        repository=args.repository,
        unit_id=args.unit_id,
        environment_receipt=environment_receipt,
        scoreboard_artifact_path=(scoreboard_path if environment_receipt is not None else None),
    )
    improvement_ledger: dict[str, Any]
    lock_targets = sorted({output_identity, ledger_identity}, key=lambda path: str(path))
    with ExitStack() as locks:
        for target in lock_targets:
            locks.enter_context(SingleWriterFileLock(_lock_path_for(target)))
        if output.is_symlink() or ledger_path.is_symlink():
            raise ValueError("refusing symlink output")
        previous_ledger = _load(ledger_path) if ledger_path.is_file() else None
        improvement_ledger = build_improvement_ledger(
            receipt["scoreboard"],
            previous_ledger,
            campaign_id=receipt["campaign_id"],
            phase_epoch=receipt["phase_epoch"],
            source_collection_epoch=receipt["source_collection_epoch"],
            dataset_selection_id=receipt["dataset_selection_id"],
            code_sha=receipt["code_sha"],
            analysis_stage="SCOREBOARD",
            evidence_tag=receipt["evidence_tag"],
            evidence_repository=receipt["evidence_repository"],
            unit_id=receipt["unit_id"],
        )
        _write_json_atomic(output, receipt)
        _write_json_atomic(ledger_path, improvement_ledger)

    print(json.dumps({
        "output": str(output),
        "campaign_id": receipt["campaign_id"],
        "phase_epoch": receipt["phase_epoch"],
        "scoreboard_sha256": receipt["scoreboard_sha256"],
        "receipt_digest": receipt["receipt_digest"],
        "improvement_ledger": str(ledger_path),
        "improvement_ledger_digest": improvement_ledger["ledger_digest"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
