"""Causal episode accounting for local PAPER simulation events.

Entry fees are cash movements, while close rows carry round-trip PnL fragments.
Only a fully closed, strictly measured position episode is a trade outcome.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Iterable


_ENTRY_ACTIONS = {
    "OPEN",
    "ENTRY",
    "INCREASE",
    "ADD",
    "PAPER_ENTRY_REPLAYED",
    "PAPER_ADD_REPLAYED",
    "PAPER_JOIN_ADD_AS_ENTRY",
    "PAPER_CONSENSUS_ENTRY_REPLAYED",
    "PAPER_CONSENSUS_ADD_ENTRY_REPLAYED",
    "PAPER_CONSENSUS_ADD_REPLAYED",
}
_EXIT_ACTIONS = {
    "CLOSE",
    "REDUCE",
    "EXIT",
    "PARTIAL",
    "PAPER_CLOSE_REPLAYED",
    "PAPER_REDUCE_REPLAYED",
    "PAPER_CONSENSUS_CLOSE_REPLAYED",
    "PAPER_CONSENSUS_REDUCE_REPLAYED",
}
_INITIAL_ENTRY_ACTIONS = {
    "OPEN",
    "ENTRY",
    "PAPER_ENTRY_REPLAYED",
    "PAPER_JOIN_ADD_AS_ENTRY",
    "PAPER_CONSENSUS_ENTRY_REPLAYED",
    "PAPER_CONSENSUS_ADD_ENTRY_REPLAYED",
}


@dataclass(frozen=True)
class ClosedPaperEpisode:
    """One fully closed, strictly measured episode in the local paper ledger."""

    instance_id: str
    matched_position_key: str
    net_pnl_usdc: float
    confidence: float | None
    closing_delta_key: str | None


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def paper_position_instance_id(
    matched_position_key: str,
    opening_delta_key: str,
    opened_at_ms: int | float,
) -> str | None:
    """Return a stable ID for one opening cycle; missing identity stays unknown."""

    position_key = str(matched_position_key or "").strip()
    delta_key = str(opening_delta_key or "").strip()
    opened_at = _finite_number(opened_at_ms)
    if not position_key or not delta_key or opened_at is None or opened_at <= 0:
        return None
    identity = json.dumps(
        [position_key, delta_key, int(opened_at)],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return "episode:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()


def decision_confidence_from_event(row: dict[str, Any]) -> float | None:
    stored = _finite_number(row.get("paper_decision_confidence"))
    if stored is not None and 0.0 <= stored <= 1.0:
        return stored
    leader_score = _finite_number(row.get("leader_score"))
    edge_bps = _finite_number(row.get("edge_remaining_bps"))
    if leader_score is None or edge_bps is None:
        return None
    leader_confidence = max(0.0, min(1.0, leader_score / 100.0))
    edge_confidence = 0.5 + max(-0.2, min(0.35, edge_bps / 100.0))
    return max(0.01, min(0.99, (leader_confidence * 0.45) + (edge_confidence * 0.55)))


def _position_key(row: dict[str, Any]) -> str | None:
    value = row.get("matched_position_key")
    return str(value) if value else None


def _action(row: dict[str, Any]) -> str:
    return str(row.get("paper_action_type") or row.get("bot_replay_action") or "").upper()


def _is_entry(row: dict[str, Any]) -> bool:
    return _action(row) in _ENTRY_ACTIONS


def _is_initial_entry(row: dict[str, Any]) -> bool:
    return _action(row) in _INITIAL_ENTRY_ACTIONS


def _is_exit(row: dict[str, Any]) -> bool:
    return _action(row) in _EXIT_ACTIONS


def _size_after(row: dict[str, Any]) -> float | None:
    value = _finite_number(row.get("size_after"))
    if value is None:
        value = _finite_number(row.get("bot_position_size_after"))
    return value if value is not None and value >= 0.0 else None


def closed_paper_episodes(events: Iterable[dict[str, Any]]) -> list[ClosedPaperEpisode]:
    """Reconstruct closed episodes without merging reopenings or partial exits.

    New ledger rows carry an explicit ``paper_position_instance_id``. For older
    rows, an episode is reconstructed only from an observed opening followed by
    exits for the same key; ambiguous exits are omitted instead of guessed.
    """

    episodes: dict[str, dict[str, Any]] = {}
    active_by_position: dict[str, str] = {}
    completed: list[ClosedPaperEpisode] = []
    completed_ids: set[str] = set()
    seen_delta_keys: set[str] = set()

    for row in events:
        if not isinstance(row, dict) or row.get("status") != "LOCAL_REPLAY":
            continue
        delta_key = str(row.get("delta_key") or "")
        if delta_key and delta_key in seen_delta_keys:
            continue
        if delta_key:
            seen_delta_keys.add(delta_key)

        position_key = _position_key(row)
        explicit_id = str(row.get("paper_position_instance_id") or "") or None
        if _is_entry(row):
            if explicit_id is not None:
                episode_id = explicit_id
            elif position_key and position_key in active_by_position:
                episode_id = active_by_position[position_key]
            elif position_key and delta_key:
                episode_id = paper_position_instance_id(
                    position_key,
                    delta_key,
                    row.get("observed_at_ms") or row.get("leader_signal_ts") or 1,
                )
            else:
                episode_id = None
            if episode_id is None:
                continue
            episode = episodes.setdefault(
                episode_id,
                {
                    "position_key": position_key or "",
                    "pnl": 0.0,
                    "measurable": True,
                    "has_exit": False,
                    "confidence": decision_confidence_from_event(row) if _is_initial_entry(row) else None,
                },
            )
            if episode["confidence"] is None:
                episode["confidence"] = (
                    decision_confidence_from_event(row) if _is_initial_entry(row) else None
                )
            if position_key:
                active_by_position[position_key] = episode_id
            continue

        if not _is_exit(row):
            continue
        episode_id = explicit_id or (active_by_position.get(position_key) if position_key else None)
        if episode_id is None:
            continue
        if episode_id in completed_ids:
            continue
        episode = episodes.get(episode_id)
        if episode is None:
            # A stable explicit instance ID still links this close to a known
            # opening cycle when an older ledger window no longer has the OPEN.
            # Legacy exits without that ID remain ambiguous and are excluded.
            if explicit_id is None:
                continue
            episode = episodes.setdefault(
                episode_id,
                {
                    "position_key": position_key or "",
                    "pnl": 0.0,
                    "measurable": True,
                    "has_exit": False,
                    "confidence": (
                        _finite_number(row.get("paper_decision_confidence"))
                        if _finite_number(row.get("paper_decision_confidence")) is not None
                        else None
                    ),
                },
            )
        if episode["position_key"] and position_key and episode["position_key"] != position_key:
            episode["measurable"] = False
        if row.get("pnl_strict") is not True:
            episode["measurable"] = False
        else:
            pnl = _finite_number(row.get("round_trip_net_pnl_usdc"))
            if pnl is None:
                pnl = _finite_number(row.get("estimated_net_pnl_usdc"))
            if pnl is None:
                episode["measurable"] = False
            else:
                episode["pnl"] += pnl
                episode["has_exit"] = True

        remaining = _size_after(row)
        if remaining is None or remaining > 1e-12:
            continue
        if episode["measurable"] and episode["has_exit"]:
            completed.append(
                ClosedPaperEpisode(
                    instance_id=episode_id,
                    matched_position_key=episode["position_key"] or position_key or "",
                    net_pnl_usdc=round(float(episode["pnl"]), 12),
                    confidence=episode["confidence"],
                    closing_delta_key=delta_key or None,
                )
            )
        completed_ids.add(episode_id)
        if position_key and active_by_position.get(position_key) == episode_id:
            active_by_position.pop(position_key, None)

    return completed


def closed_confidence_samples(
    events: Iterable[dict[str, Any]], *, limit: int = 120
) -> list[tuple[float, bool]]:
    """Return one calibration observation per strictly measured closed episode."""

    if limit <= 0:
        return []
    samples = [
        (episode.confidence, episode.net_pnl_usdc > 0.0)
        for episode in closed_paper_episodes(events)
        if episode.confidence is not None
    ]
    return samples[-limit:]
