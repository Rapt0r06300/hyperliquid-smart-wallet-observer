"""Gates de validation unifiées (walk-forward, OOS, régime, lookahead, Monte-Carlo).

Inspiré du cadre « 5 checks avant de passer live » (thread Minara) MAIS strictement
paper-only : aucun ordre réel, jamais. Compose nos modules EXISTANTS (walk_forward,
lookahead_analysis) en UN rapport de gates pass/fail + verdict global, pour valider
une config de flags en replay A/B après le run.

Chaque gate répond à une question honnête :
- sample_size : assez de trades pour que ce ne soit pas du bruit ?
- profit_factor : gross gains / gross pertes >= seuil (le juge de paix, pas le winrate) ?
- out_of_sample : l'edge tient-il sur les 30% derniers (pas seulement en in-sample) ?
- regime_robustness : le profit ne vient-il pas d'UNE seule tranche chanceuse ?
- lookahead : aucun signal n'a utilisé de donnée future (anti-leakage) ?
- monte_carlo_dd : le pire chemin (drawdown p95 sur ordres rebattus) est-il survivable ?

Un verdict DEPLOY_CANDIDATE est un verdict de RECHERCHE, jamais une promesse de PnL.
Pur, déterministe (seed). Réutilise l'existant, zéro duplication de logique lourde.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Mapping
from typing import Any

from hl_observer.backtest.walk_forward import split_walk_forward
from hl_observer.backtesting.validation_pnl import (  # noqa: F401 - 10/12/2026 : sortis (taille)
    _PNL_FIELDS,
    _extract_pnl,
    _finite_pnl,
    _pf_str,
    _pnls,
    max_drawdown,
    profit_factor,
)


def economic_integrity_gate(trades, pnls) -> dict:
    rows = list(trades or ())
    total = len(rows)
    invalid = max(0, total - len(pnls))
    conflicts = sum(1 for row in rows if _extract_pnl(row)[1])
    return {
        "gate": "economic_integrity",
        "passed": invalid == 0,
        "invalid_rows": invalid,
        "pnl_alias_conflicts": conflicts,
        "reason": None if invalid == 0 else "malformed_missing_or_conflicting_pnl",
    }


def sample_size_gate(pnls, *, min_trades: int = 30) -> dict:
    if isinstance(min_trades, bool) or int(min_trades) < 1:
        return {"gate": "sample_size", "passed": False, "n": len(pnls), "min": min_trades,
                "reason": "invalid_min_trades"}
    n = len(pnls)
    return {"gate": "sample_size", "passed": n >= int(min_trades), "n": n, "min": int(min_trades)}


def profit_factor_gate(pnls, *, min_pf: float = 1.1) -> dict:
    if isinstance(min_pf, bool) or not math.isfinite(float(min_pf)) or float(min_pf) < 0.0:
        return {"gate": "profit_factor", "passed": False, "pf": None, "min": min_pf,
                "reason": "invalid_min_profit_factor"}
    pf = profit_factor(pnls)
    wins = sum(value for value in pnls if value > 0)
    losses = -sum(value for value in pnls if value < 0)
    if losses <= 0:
        status = "NO_LOSSES" if wins > 0 else "NO_GAINS_OR_LOSSES"
        return {
            "gate": "profit_factor",
            "passed": False,
            "pf": None,
            "min": float(min_pf),
            "status": status,
            "gross_gains": wins,
            "gross_losses": losses,
            "reason": status,
        }
    return {
        "gate": "profit_factor",
        "passed": math.isfinite(pf) and pf >= float(min_pf),
        "pf": _pf_str(pf),
        "min": float(min_pf),
        "status": "MEASURED",
        "gross_gains": wins,
        "gross_losses": losses,
    }


def out_of_sample_gate(pnls, *, train_fraction: float = 0.7, min_oos_pf: float = 1.0) -> dict:
    """Positional OOS diagnostic; strict validation uses a frozen identity split."""
    if (isinstance(train_fraction, bool) or not math.isfinite(float(train_fraction))
            or not 0.0 < float(train_fraction) < 1.0
            or isinstance(min_oos_pf, bool) or not math.isfinite(float(min_oos_pf))
            or float(min_oos_pf) < 0.0):
        return {"gate": "out_of_sample", "passed": False,
                "reason": "invalid_oos_parameters"}
    if len(pnls) < 2:
        return {
            "gate": "out_of_sample",
            "passed": False,
            "reason": "insufficient_train_test_samples",
            "pf_in_sample": None,
            "pf_out_sample": None,
            "n_test": 0,
            "min_oos_pf": min_oos_pf,
        }
    train, test = split_walk_forward(pnls, train_fraction=float(train_fraction))
    pf_in, pf_out = profit_factor(train), profit_factor(test)
    net_out = sum(test)
    passed = (
        bool(test)
        and net_out > 0
        and math.isfinite(pf_out)
        and pf_out >= float(min_oos_pf)
    )
    return {
        "gate": "out_of_sample",
        "passed": passed,
        "pf_in_sample": _pf_str(pf_in),
        "pf_out_sample": _pf_str(pf_out),
        "n_test": len(test),
        "net_oos": net_out,
        "min_oos_pf": min_oos_pf,
        "reason": None if passed else "NON_POSITIVE_OOS_NET_OR_INVALID_PF",
    }


def frozen_split_gate(
    trades: Any,
    split_plan: Any,
    *,
    min_oos_pf: float = 1.0,
    evaluation_cutoff_ms: object = None,
) -> dict:
    """Evaluate OOS by a pre-materialized identity/date split, never row order."""
    if split_plan is None:
        return {
            "gate": "out_of_sample",
            "passed": False,
            "skipped": True,
            "reason": "FROZEN_SPLIT_PLAN_NOT_SUPPLIED",
            "n_train": 0,
            "n_test": 0,
        }
    if not isinstance(split_plan, Mapping):
        return {"gate": "out_of_sample", "passed": False, "reason": "INVALID_SPLIT_PLAN"}

    train_raw = split_plan.get("train_trade_ids")
    oos_raw = split_plan.get("oos_trade_ids")
    freeze_ts = split_plan.get("freeze_ts_ms")
    if (
        not isinstance(train_raw, (list, tuple))
        or not isinstance(oos_raw, (list, tuple))
        or not train_raw
        or not oos_raw
        or type(freeze_ts) is not int
        or freeze_ts <= 0
    ):
        return {"gate": "out_of_sample", "passed": False, "reason": "INVALID_SPLIT_PLAN"}

    def normalize_ids(values: list | tuple) -> list[str] | None:
        normalized: list[str] = []
        for value in values:
            if isinstance(value, bool) or value is None or not str(value).strip():
                return None
            normalized.append(str(value).strip())
        return normalized if len(normalized) == len(set(normalized)) else None

    train_ids = normalize_ids(train_raw)
    oos_ids = normalize_ids(oos_raw)
    if train_ids is None or oos_ids is None:
        return {"gate": "out_of_sample", "passed": False, "reason": "DUPLICATE_OR_INVALID_SPLIT_ID"}
    if set(train_ids) & set(oos_ids):
        return {"gate": "out_of_sample", "passed": False, "reason": "TRAIN_OOS_ID_OVERLAP"}

    rows = list(trades or ())
    by_id: dict[str, Mapping[str, Any]] = {}
    invalid_rows = 0
    for row in rows:
        if not isinstance(row, Mapping):
            invalid_rows += 1
            continue
        raw_id = row.get("trade_id")
        identity = str(raw_id).strip() if raw_id is not None and not isinstance(raw_id, bool) else ""
        if not identity or identity in by_id:
            invalid_rows += 1
            continue
        by_id[identity] = row
    if invalid_rows:
        return {
            "gate": "out_of_sample",
            "passed": False,
            "reason": "INVALID_OR_DUPLICATE_TRADE_IDENTITY",
            "invalid_trade_count": invalid_rows,
        }
    expected_ids = set(by_id)
    assigned_ids = set(train_ids) | set(oos_ids)
    if expected_ids != assigned_ids:
        return {
            "gate": "out_of_sample",
            "passed": False,
            "reason": "SPLIT_TRADE_COVERAGE_MISMATCH",
            "missing_trade_count": len(expected_ids - assigned_ids),
            "orphan_split_id_count": len(assigned_ids - expected_ids),
        }

    timestamps: dict[str, int] = {}
    for identity, row in by_id.items():
        timestamp = row.get("decision_ts_ms")
        if type(timestamp) is not int or timestamp <= 0:
            return {
                "gate": "out_of_sample",
                "passed": False,
                "reason": "INVALID_TRADE_DECISION_TIMESTAMP",
                "invalid_trade_id": identity,
            }
        timestamps[identity] = timestamp
    wrong_train = [identity for identity in train_ids if timestamps[identity] > freeze_ts]
    wrong_oos = [identity for identity in oos_ids if timestamps[identity] <= freeze_ts]
    if wrong_train or wrong_oos:
        return {
            "gate": "out_of_sample",
            "passed": False,
            "reason": "TRADE_OUTSIDE_FROZEN_SPLIT_WINDOW",
            "train_timestamp_mismatch_count": len(wrong_train),
            "oos_timestamp_mismatch_count": len(wrong_oos),
        }

    train_pnls = [_extract_pnl(by_id[identity])[0] for identity in train_ids]
    oos_pnls = [_extract_pnl(by_id[identity])[0] for identity in oos_ids]
    if any(value is None for value in (*train_pnls, *oos_pnls)):
        return {"gate": "out_of_sample", "passed": False, "reason": "INVALID_SPLIT_PNL"}
    train_values = [value for value in train_pnls if value is not None]
    oos_values = [value for value in oos_pnls if value is not None]
    oos_pf = profit_factor(oos_values)
    oos_net = sum(oos_values)
    pf_gate = profit_factor_gate(oos_values, min_pf=min_oos_pf)

    # A positive trade-level total is only a point estimate. Require complete
    # calendar coverage, a multiple-testing adjustment, and a paired control
    # before allowing even a research-candidate verdict.
    from hl_observer.backtesting.train_statistics import (
        summarize_complete_utc_days,
        summarize_daily_values,
    )

    raw_days = split_plan.get("complete_oos_day_starts_ms")
    control_identity = split_plan.get("oos_control_identity")
    control_raw = split_plan.get("oos_control_daily_net_pnl_usd")
    trial_count = split_plan.get("oos_trial_count")
    cutoff_valid = type(evaluation_cutoff_ms) is int and evaluation_cutoff_ms > 0
    days_valid = (
        cutoff_valid
        and isinstance(raw_days, (list, tuple))
        and len(raw_days) >= 20
        and all(type(day) is int and day >= 0 and day % 86_400_000 == 0 for day in raw_days)
        and len(raw_days) == len(set(raw_days))
        and all(
            current - previous == 86_400_000
            for previous, current in zip(sorted(raw_days), sorted(raw_days)[1:], strict=False)
        )
        and raw_days == sorted(raw_days)
        and min(raw_days) > (freeze_ts // 86_400_000) * 86_400_000
        and max(raw_days) + 86_400_000 <= evaluation_cutoff_ms
    )
    control_values = (
        [_finite_pnl(value) for value in control_raw]
        if isinstance(control_raw, (list, tuple))
        else []
    )
    control_valid = (
        isinstance(control_identity, str)
        and bool(control_identity.strip())
        and days_valid
        and len(control_values) == len(raw_days)
        and all(value is not None for value in control_values)
        and type(trial_count) is int
        and trial_count >= 1
    )
    daily_summary: dict[str, Any] | None = None
    delta_summary: dict[str, Any] | None = None
    daily_coverage = None
    if control_valid:
        oos_rows = [
            {
                "net": value,
                "decision_ts_ms": timestamps[identity],
            }
            for identity, value in zip(oos_ids, oos_values, strict=True)
        ]
        daily_coverage = summarize_complete_utc_days(
            oos_rows,
            value_key="net",
            timestamp_key="decision_ts_ms",
            complete_day_starts_ms=raw_days,
        )
        if daily_coverage.get("status") == "MEASURABLE":
            candidate_daily = daily_coverage["calendar_day_net_pnl_usd"]
            daily_summary = summarize_daily_values(
                candidate_daily,
                trial_count=trial_count,
            )
            paired_delta = [
                candidate - control
                for candidate, control in zip(candidate_daily, control_values, strict=True)
            ]
            if all(math.isfinite(value) for value in paired_delta):
                delta_summary = summarize_daily_values(
                    paired_delta,
                    trial_count=trial_count,
                )

    def positive_measured_lcb(summary: Mapping[str, Any] | None) -> bool:
        if not summary or summary.get("lcb_status") != "MEASURED":
            return False
        lower_bound = _finite_pnl(summary.get("daily_mean_lcb_usd"))
        return lower_bound is not None and lower_bound > 0.0

    own_lcb_passed = positive_measured_lcb(daily_summary)
    control_lcb_passed = positive_measured_lcb(delta_summary)
    all_statistical_inputs_present = (
        control_valid
        and daily_coverage is not None
        and daily_coverage.get("status") == "MEASURABLE"
        and daily_summary is not None
        and delta_summary is not None
    )
    passed = (
        oos_net > 0
        and pf_gate["passed"]
        and own_lcb_passed
        and control_lcb_passed
    )
    uncertain = oos_net > 0 and all_statistical_inputs_present and not (
        own_lcb_passed and control_lcb_passed
    )
    plan_identity = {
        "train_trade_ids": sorted(train_ids),
        "oos_trade_ids": sorted(oos_ids),
        "freeze_ts_ms": freeze_ts,
        "evaluation_cutoff_ms": evaluation_cutoff_ms,
        "complete_oos_day_starts_ms": sorted(raw_days) if days_valid else None,
        "oos_control_identity": control_identity if control_valid else None,
        "oos_control_daily_net_pnl_usd": control_values if control_valid else None,
        "oos_trial_count": trial_count if control_valid else None,
    }
    plan_sha256 = hashlib.sha256(
        json.dumps(plan_identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "gate": "out_of_sample",
        "passed": passed,
        "skipped": not passed and (uncertain or not all_statistical_inputs_present),
        "reason": None if passed else (
            "NON_POSITIVE_OOS_NET"
            if oos_net <= 0
            else "POSITIVE_OOS_EDGE_UNCERTAIN"
            if uncertain
            else "COMPLETE_OOS_DAYS_OR_PAIRED_CONTROL_MISSING"
            if not all_statistical_inputs_present
            else pf_gate.get("reason", "OOS_OR_PAIRED_CONTROL_LCB_FAILED")
        ),
        "n_train": len(train_values),
        "n_test": len(oos_values),
        "pf_in_sample": _pf_str(profit_factor(train_values)),
        "pf_out_sample": _pf_str(oos_pf) if math.isfinite(oos_pf) else None,
        "oos_profit_factor_status": pf_gate["status"],
        "net_oos": oos_net,
        "min_oos_pf": min_oos_pf,
        "train_trade_ids": sorted(train_ids),
        "oos_trade_ids": sorted(oos_ids),
        "freeze_ts_ms": freeze_ts,
        "split_plan_sha256": plan_sha256,
        "split_plan_attestation": "IDENTITY_HASH_ONLY_NOT_EXTERNAL_PREREGISTRATION_PROOF",
        "complete_oos_day_count": len(raw_days) if days_valid else 0,
        "control_identity": control_identity if control_valid else None,
        "oos_daily_lcb_usd": (
            daily_summary.get("daily_mean_lcb_usd") if daily_summary else None
        ),
        "paired_control_daily_lcb_usd": (
            delta_summary.get("daily_mean_lcb_usd") if delta_summary else None
        ),
        "oos_daily_lcb_status": daily_summary.get("lcb_status") if daily_summary else None,
        "paired_control_lcb_status": delta_summary.get("lcb_status") if delta_summary else None,
        "economic_proof_attestation": (
            "NUMERICAL_RESEARCH_GATE_ONLY_EXTERNAL_DATASET_AND_CONTROL_RECEIPTS_NOT_VERIFIED"
        ),
    }


def regime_robustness_gate(trades, pnls, *, buckets: int = 4, max_slice_share: float = 0.7) -> dict:
    """Découpe par régime (champ 'regime' si présent) sinon en tranches temporelles
    égales. PASS si profit net positif, ≥2 tranches, ≥2 tranches profitables, et
    aucune tranche ne fournit > max_slice_share du profit total (anti « un mois chanceux »).

    🚩 CORRIGÉ le 13/07 (#127) — CE GATE SE DÉGRADAIT EN SILENCE.

    Il cherchait un champ `regime` que **personne n'écrivait jamais** (`eval_trades` renvoie des
    floats, pas des dicts : la branche « régime » était structurellement inatteignable). Il
    retombait donc TOUJOURS sur des tranches de temps — et s'appelait quand même
    « regime_robustness ». Le nom promettait un contrôle par régime de marché ; le code faisait
    un découpage chronologique.

    Le comportement (pass/fail) est INCHANGÉ. Ce qui change : le gate **DÉCLARE** son mode.
    Une dégradation qu'on voit est une dégradation qu'on peut corriger ; une dégradation
    silencieuse est un mensonge qui dure des mois.

    Pour obtenir le vrai mode `regime`, étiqueter les trades avec
    `backtesting.regime_label.trades_etiquetes` (labels CAUSAUX, seuil calculé sur le TRAIN seul).
    """
    rows = list(trades or ())
    slices: dict[str, list[float]] = {}
    has_regime = any(
        isinstance(t, Mapping)
        and isinstance(t.get("regime"), str)
        and bool(t["regime"].strip())
        for t in rows
    )
    mode = "regime" if has_regime else "tranches_temporelles_FAUTE_DE_LABEL"
    unlabeled_count = 0
    unlabeled_net = 0.0
    row_values: list[float | None] = []
    if has_regime:
        for trade in rows:
            value, _conflict = _extract_pnl(trade)
            row_values.append(value)
            label = (
                trade.get("regime", "").strip()
                if isinstance(trade, Mapping)
                and isinstance(trade.get("regime"), str)
                else ""
            )
            if not label:
                unlabeled_count += 1
                if value is not None:
                    unlabeled_net += value
            elif value is not None:
                slices.setdefault(label, []).append(value)
        valid_row_values = [value for value in row_values if value is not None]
        net_reconciles = (
            len(rows) == len(pnls)
            and len(valid_row_values) == len(pnls)
            and math.isclose(sum(valid_row_values), sum(pnls), rel_tol=0.0, abs_tol=1e-9)
        )
        labelled_net = sum(sum(values) for values in slices.values())
        denominator = labelled_net
    else:
        n = len(pnls)
        k = max(1, n // max(1, int(buckets)))
        for i in range(0, n, k):
            slices[f"chunk_{i // k}"] = pnls[i:i + k]
        unlabeled_count = len(rows)
        net_reconciles = len(_pnls(rows)) == len(pnls) if rows else len(pnls) > 0
        labelled_net = sum(pnls)
        denominator = labelled_net
    net = sum(pnls)
    slice_net = {kk: sum(vv) for kk, vv in slices.items()}
    profitable = sum(1 for v in slice_net.values() if v > 0)
    top = max(slice_net.values()) if slice_net else 0.0
    share = (top / denominator) if denominator > 0 else None
    passed = (
        net > 0
        and labelled_net > 0
        and net_reconciles
        and len(slices) >= 2
        and share is not None
        and share <= max_slice_share
        and profitable >= 2
    )
    return {
        "gate": "regime_robustness",
        "passed": passed,
        "slices": len(slices),
        "profitable_slices": profitable,
        "top_slice_share": round(share, 3) if share is not None else None,
        "max_share": max_slice_share,
        "net": net,
        "labelled_net": labelled_net,
        "unlabeled_trade_count": unlabeled_count,
        "unlabeled_net": unlabeled_net,
        "net_reconciles": net_reconciles,
            # 🚩 Le gate DIT desormais ce qu'il a fait. Tant que `mode` vaut
            # "tranches_temporelles_FAUTE_DE_LABEL", ce gate ne teste PAS la robustesse au regime :
            # il teste la robustesse dans le TEMPS. Les deux sont utiles, mais ce ne sont pas les memes.
            "mode": mode,
            "regime_labels_presents": has_regime,
    }


def lookahead_gate(events, *, trades=None, min_gap_ms: int = 0) -> dict:
    if not events:
        return {
            "gate": "lookahead",
            "passed": False,
            "skipped": True,
            "reason": "causal_events_not_supplied",
            "violation_count": None,
        }
    try:
        from hl_observer.backtesting.lookahead_analysis import lookahead_analysis_report
        rep = lookahead_analysis_report(events, min_gap_ms=min_gap_ms)
        if not rep.get("ok"):
            return {
                "gate": "lookahead",
                "passed": False,
                "skipped": False,
                "reason": "LOOKAHEAD_VIOLATION",
                "violation_count": rep.get("violation_count"),
            }
        rows = list(trades or ())
        expected_by_trade: dict[str, set[str]] = {}
        for trade in rows:
            if not isinstance(trade, Mapping):
                return {
                    "gate": "lookahead",
                    "passed": False,
                    "skipped": True,
                    "reason": "TRADE_CAUSAL_IDENTITIES_UNAVAILABLE",
                    "violation_count": 0,
                }
            raw_trade_id = trade.get("trade_id")
            trade_id = (
                str(raw_trade_id).strip()
                if raw_trade_id is not None and not isinstance(raw_trade_id, bool)
                else ""
            )
            dependencies = trade.get("causal_event_ids")
            if (
                not trade_id
                or trade_id in expected_by_trade
                or not isinstance(dependencies, (list, tuple))
                or not dependencies
            ):
                return {
                    "gate": "lookahead",
                    "passed": False,
                    "skipped": True,
                    "reason": "TRADE_CAUSAL_IDENTITIES_UNAVAILABLE",
                    "violation_count": 0,
                }
            dependency_ids = [str(value).strip() for value in dependencies]
            if any(not value for value in dependency_ids) or len(dependency_ids) != len(set(dependency_ids)):
                return {
                    "gate": "lookahead",
                    "passed": False,
                    "skipped": False,
                    "reason": "INVALID_OR_DUPLICATE_REQUIRED_EVENT_ID",
                    "violation_count": 0,
                }
            expected_by_trade[trade_id] = set(dependency_ids)

        actual_by_trade: dict[str, set[str]] = {}
        seen_event_ids: set[str] = set()
        duplicate_event_count = 0
        invalid_event_count = 0
        for event in events:
            if not isinstance(event, Mapping):
                invalid_event_count += 1
                continue
            event_id = event.get("event_id")
            trade_id = event.get("trade_id")
            event_id = str(event_id).strip() if event_id is not None else ""
            trade_id = str(trade_id).strip() if trade_id is not None else ""
            if not event_id or not trade_id:
                invalid_event_count += 1
                continue
            if event_id in seen_event_ids:
                duplicate_event_count += 1
                continue
            seen_event_ids.add(event_id)
            actual_by_trade.setdefault(trade_id, set()).add(event_id)

        missing_trade_count = sum(
            1
            for trade_id, expected in expected_by_trade.items()
            if not (expected & actual_by_trade.get(trade_id, set()))
        )
        expected_events = set().union(*expected_by_trade.values()) if expected_by_trade else set()
        actual_events = set().union(*actual_by_trade.values()) if actual_by_trade else set()
        missing_event_count = len(expected_events - actual_events)
        orphan_event_count = len(actual_events - expected_events)
        orphan_trade_count = len(set(actual_by_trade) - set(expected_by_trade))
        passed = (
            bool(expected_by_trade)
            and not invalid_event_count
            and not duplicate_event_count
            and not missing_trade_count
            and not missing_event_count
            and not orphan_event_count
            and not orphan_trade_count
        )
        return {
            "gate": "lookahead",
            "passed": passed,
            "skipped": False,
            "reason": None if passed else "CAUSAL_EVIDENCE_COVERAGE_MISMATCH",
            "violation_count": rep.get("violation_count", 0),
            "trade_count": len(expected_by_trade),
            "event_count": len(events),
            "missing_trade_count": missing_trade_count,
            "missing_event_count": missing_event_count,
            "orphan_event_count": orphan_event_count,
            "orphan_trade_count": orphan_trade_count,
            "duplicate_event_count": duplicate_event_count,
            "invalid_event_count": invalid_event_count,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "gate": "lookahead",
            "passed": False,
            "skipped": False,
            "reason": f"lookahead_analysis_error:{str(exc)[:50]}",
            "violation_count": None,
        }


def dataset_cutoff_gate(
    rows: Any,
    *,
    cutoff_ms: object,
    publication_timestamp_key: str = "published_at_ms",
) -> dict:
    """Reject evaluation data whose publication timestamp crosses the cutoff."""
    if type(cutoff_ms) is not int or cutoff_ms <= 0:
        return {
            "gate": "dataset_cutoff",
            "passed": False,
            "skipped": False,
            "reason": "invalid_evaluation_cutoff",
            "post_cutoff_count": None,
        }
    cutoff = cutoff_ms
    observations = list(rows or [])
    if not observations:
        return {
            "gate": "dataset_cutoff",
            "passed": False,
            "skipped": False,
            "reason": "dataset_rows_missing",
            "post_cutoff_count": None,
        }
    post_cutoff = 0
    invalid = 0
    for row in observations:
        if not isinstance(row, Mapping):
            invalid += 1
            continue
        raw = row.get(publication_timestamp_key)
        if type(raw) is not int:
            invalid += 1
            continue
        timestamp = raw
        if timestamp <= 0:
            invalid += 1
        elif timestamp > cutoff:
            post_cutoff += 1
    passed = invalid == 0 and post_cutoff == 0
    return {
        "gate": "dataset_cutoff",
        "passed": passed,
        "skipped": False,
        "reason": None if passed else (
            "INVALID_DATASET_TIMESTAMP" if invalid else "DATASET_EVENT_AFTER_CUTOFF"
        ),
        "n_rows": len(observations),
        "invalid_timestamp_count": invalid,
        "post_cutoff_count": post_cutoff,
        "cutoff_ms": cutoff,
        "publication_timestamp_key": publication_timestamp_key,
    }


def monte_carlo_drawdown_gate(pnls, *, runs: int = 1000, seed: int = 7, max_p95_dd_over_net: float = 2.0) -> dict:
    if (isinstance(runs, bool) or int(runs) < 1
            or isinstance(max_p95_dd_over_net, bool)
            or not math.isfinite(float(max_p95_dd_over_net))
            or float(max_p95_dd_over_net) < 0.0):
        return {"gate": "monte_carlo_dd", "passed": False,
                "skipped": False, "reason": "invalid_monte_carlo_parameters"}
    """Rebat l'ordre des trades `runs` fois → distribution du pire drawdown. PASS si le
    drawdown p95 reste <= max_p95_dd_over_net × le profit net (le pire chemin est tenable)."""
    if len(pnls) < 5:
        return {"gate": "monte_carlo_dd", "passed": False, "skipped": True, "reason": "too_few_trades"}
    rng = random.Random(int(seed))
    dds = []
    for _ in range(int(runs)):
        shuffled = pnls[:]
        rng.shuffle(shuffled)
        dds.append(max_drawdown(shuffled))
    dds.sort()
    p95 = dds[int(0.95 * (len(dds) - 1))]
    net = sum(pnls)
    ratio = (p95 / net) if net > 0 else float("inf")
    passed = net > 0 and math.isfinite(ratio) and ratio <= float(max_p95_dd_over_net)
    return {"gate": "monte_carlo_dd", "passed": passed, "p95_drawdown": round(p95, 3),
            "net": round(net, 3), "p95_dd_over_net": _pf_str(ratio), "max": max_p95_dd_over_net}


def run_validation_gates(
    trades, *, events=None, min_trades: int = 30, min_pf: float = 1.1,
    min_oos_pf: float = 1.0, seed: int = 7, dataset_rows=None,
    evaluation_cutoff_ms: object = None, split_plan=None,
) -> dict:
    """Rapport unifié : lance tous les gates, verdict global. DEPLOY_CANDIDATE seulement
    si tous les gates critiques (non skippés) passent. Verdict de recherche, paper-only."""
    trade_rows = list(trades or ())
    pnls = _pnls(trade_rows)
    gates = [
        economic_integrity_gate(trade_rows, pnls),
        sample_size_gate(pnls, min_trades=min_trades),
        profit_factor_gate(pnls, min_pf=min_pf),
        frozen_split_gate(
            trade_rows,
            split_plan,
            min_oos_pf=min_oos_pf,
            evaluation_cutoff_ms=evaluation_cutoff_ms,
        ),
        regime_robustness_gate(trade_rows, pnls),
        lookahead_gate(events, trades=trade_rows),
        monte_carlo_drawdown_gate(pnls, seed=seed),
    ]
    if dataset_rows is None or evaluation_cutoff_ms is None:
        gates.append(
            {
                "gate": "dataset_cutoff",
                "passed": False,
                "skipped": True,
                "reason": "DATASET_ROWS_OR_CUTOFF_NOT_SUPPLIED",
                "post_cutoff_count": None,
            }
        )
    else:
        gates.append(
            dataset_cutoff_gate(
                dataset_rows,
                cutoff_ms=evaluation_cutoff_ms,
            )
        )
    failures = [g for g in gates if not g.get("skipped") and not g.get("passed")]
    skipped = [g for g in gates if g.get("skipped")]
    verdict = (
        "REJECT" if failures else "UNMEASURABLE" if skipped else "DEPLOY_CANDIDATE"
    )
    exploratory_gate_names = {
        "economic_integrity",
        "sample_size",
        "profit_factor",
        "regime_robustness",
        "monte_carlo_dd",
    }
    exploratory_gates = [g for g in gates if g["gate"] in exploratory_gate_names]
    return {
        "verdict": verdict,
        "exploratory_status": (
            "PROMISING"
            if exploratory_gates and all(g.get("passed") for g in exploratory_gates)
            else "REJECTED"
        ),
        "note": "verdict strict de recherche; toute gate absente rend le résultat UNMEASURABLE; paper-only",
        "gates_passed": sum(
            1 for g in gates if g["passed"] and not g.get("skipped")
        ),
        "gates_total": len(gates),
        "gates_skipped": [g["gate"] for g in skipped],
        "gates_failed": [g["gate"] for g in failures],
        "gates": gates,
        "real_execution": False,
    }


__all__ = [
    "run_validation_gates", "profit_factor", "max_drawdown", "sample_size_gate",
    "profit_factor_gate", "out_of_sample_gate", "regime_robustness_gate",
    "lookahead_gate", "monte_carlo_drawdown_gate", "economic_integrity_gate",
    "dataset_cutoff_gate", "frozen_split_gate",
]
