"""Forward-only causal L2 checkpoints for Copy-Vault economic evidence.

The main ``userfills-live`` collector owns the live fill stream.  This small
companion tails only bytes appended after its first startup and captures public
Hyperliquid ``/info`` L2 books after predeclared REFERENCE, ENTRY and EXIT
instants.  It never reads historical books, interpolates a quote, or performs
an exchange action.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_executable import (
    canonical_metaorder_id,
    classify_live_entry_action,
    expected_open_direction,
)
from hl_observer.backtesting.copy_vault_protocol import (
    INSTRUMENT_IDENTITY_SCHEMA,
)
from hl_observer.collection import copy_vault_gap_windows as GAPS
from hl_observer.collection.copy_vault_checkpoint_contracts import (
    _atomic_write,
    _event_identity,
    _snapshot_marker,
    _trim,
    coverage_receipt,
    record_checkpoint_stage,
    valid_checkpoint_stage,
)
from hl_observer.collection.copy_vault_checkpoint_etat import (  # noqa: F401 - 10/12/2026 : sortis (taille)
    COMPANION_PROTOCOL,
    INPUT_RELPATH,
    OUTPUT_RELPATH,
    SCHEMA_VERSION,
    STATE_RELPATH,
    EtatDeLEcrivain,
    _default_state,
)
from hl_observer.collection.copy_vault_checkpoint_socle import (
    INFO_URL,
    MAX_TARGET_LAG_MS,
    _append_jsonl,
    _file_identity,
    _file_identity_changed,
    _parse_book,
    _strict_int,
    fetch_hyperliquid_l2_book,
)
from hl_observer.collection.copy_vault_presignal_lane import (
    LANE_RELPATH,
    VoiePreSignal,
)
from hl_observer.collection.vault_fills_backfill import canonical_fill_id  # noqa: F401 — API legacy
from hl_observer.instrument_identity import preserve_native_instrument_symbol

COPY_DELAY_MS = 60_000
HORIZONS_MS = (30_000, 60_000, 120_000, 180_000, 300_000, 900_000, 1_800_000, 3_600_000)
METAORDER_GAP_MS = 60_000
CONTINUATION_SIGNAL_FILL_COUNT = 3
MAX_EVENT_IDS = 20_000
MAX_CHECKPOINT_IDS = 20_000
MAX_PENDING = 5_000
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

BookFetcher = Callable[[str], Mapping[str, Any] | None]
Clock = Callable[[], int]






class CopyVaultCheckpointTail(VoiePreSignal, EtatDeLEcrivain):
    """Durable forward-only tail and causal checkpoint scheduler."""

    def __init__(
        self,
        root: str | Path,
        *,
        fetch_book: BookFetcher = fetch_hyperliquid_l2_book,
        clock_ms: Clock | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.input_path = self.root / INPUT_RELPATH
        self.output_path = self.root / OUTPUT_RELPATH
        self.state_path = self.root / STATE_RELPATH
        self.lane_path = self.root / LANE_RELPATH
        self.fetch_book = fetch_book
        self.clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        # Carnets WS récents par coin, en MEMOIRE seulement : au redémarrage on repart du bout du
        # ruban, ce qui refuse des liaisons pendant quelques secondes au lieu d'en inventer.
        self._dernier_carnet: dict[str, list[dict[str, Any]]] = {}
        self.state = self._load_or_initialize()
        self._sanitize_pending()

    def _read_appended_lines(self) -> list[dict[str, Any]]:
        try:
            handle = self.input_path.open("rb")
        except OSError as exc:
            self._record_input_read_error(exc)
            return []
        with handle:
            try:
                stat = os.fstat(handle.fileno())
            except OSError as exc:
                self._record_input_read_error(exc)
                return []
            size = int(stat.st_size)
            offset = int(self.state.get("input_offset") or 0)
            prior_identity = self.state.get("input_file_identity")
            prefix_len = (int(prior_identity[2]) if isinstance(prior_identity, list) and len(prior_identity) > 2
                          and type(prior_identity[2]) is int else None)
            identity = _file_identity(stat, self.input_path, prefix_len)
            input_rotated = (prior_identity is not None and _file_identity_changed(prior_identity, identity)) or size < offset
            if input_rotated:
                offset = 0
                # A replacement file may already contain a reconnect snapshot or
                # REST backfill. Baseline it atomically: only bytes appended after
                # this observed identity change may enter the causal live tail.
                self.state["input_offset"] = size
                self.state["counters"]["input_rotations"] += 1
                self.state["counters"]["reconnect_backfill_blocked"] += 1
                detecte_ms = self.clock_ms()
                # Les octets entre l'ancien offset et la taille du remplacant ne seront JAMAIS
                # lus. On ne sait pas ce qu'ils contenaient : la fenetre va donc de la derniere
                # ligne reellement ingeree (ou du debut de l'epoque, si on n'en a aucune) a
                # l'instant de la detection. C'est conservateur, et c'est le point : on ne
                # certifie pas une periode dont on ignore ce qu'on a manque.
                depuis = int(self.state.get("last_input_received_ms") or 0) or int(
                    self.state.get("clean_epoch_ms") or detecte_ms)
                GAPS.ajouter_fenetre(self.state, GAPS.fenetre(
                    GAPS.TROU_ROTATION, debut_ms=depuis, fin_ms=detecte_ms))
                self.state["last_reconnect_epoch_ms"] = detecte_ms
                self.state["input_file_identity"] = identity
                self.state["input_read_status"] = "ROTATED"
                return []
            self.state["input_file_identity"] = identity
            if size == offset:
                self.state["input_read_status"] = "READABLE_EOF"
                return []
            try:
                handle.seek(offset)
                chunk = handle.read()
            except OSError as exc:
                self._record_input_read_error(exc)
                return []
        complete_end = chunk.rfind(b"\n")
        if complete_end < 0:
            self.state["input_read_status"] = "PARTIAL_LINE"
            return []
        consumed = chunk[: complete_end + 1]
        self.state["input_offset"] = offset + len(consumed)
        self.state["input_read_status"] = (
            "READABLE_EOF" if len(consumed) == len(chunk) else "PARTIAL_LINE"
        )
        if prefix_len == 0 and self.state["input_offset"] > 0:
            self.state["input_file_identity"] = _file_identity(stat, self.input_path)
        rows: list[dict[str, Any]] = []
        for line in consumed.splitlines():
            if not line.strip():
                continue
            self.state["counters"]["complete_lines"] += 1
            try:
                row = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, TypeError):
                self._record_invalid_input_rejection()
                continue
            if isinstance(row, dict):
                rows.append(row)
                recu = row.get("received_at_ms")
                if type(recu) is int and recu > int(self.state.get("last_input_received_ms") or 0):
                    self.state["last_input_received_ms"] = recu
            else:
                self._record_invalid_input_rejection()
        return rows

    def _record_input_read_error(self, error: OSError) -> None:
        now_ms = int(self.clock_ms())
        counters = self.state["counters"]
        counters["input_read_errors"] = int(counters.get("input_read_errors") or 0) + 1
        previous = self.state.get("updated_at_ms")
        clean_epoch = self.state.get("clean_epoch_ms")
        start = previous if type(previous) is int and 0 < previous <= now_ms else clean_epoch
        start_ms = start if type(start) is int and 0 < start <= now_ms else now_ms
        GAPS.ajouter_fenetre(
            self.state,
            GAPS.fenetre(GAPS.TROU_LECTURE, debut_ms=start_ms, fin_ms=now_ms),
        )
        self.state["input_read_status"] = "READ_ERROR"
        self.state["last_input_read_error"] = {
            "at_ms": now_ms,
            "cause": type(error).__name__,
            "errno": getattr(error, "errno", None),
            "window_start_ms": start_ms,
            "window_end_ms": now_ms,
        }

    def _sanitize_pending(self) -> None:
        pending = self.state.get("pending")
        if not isinstance(pending, list):
            self.state["pending"] = []
            self._record_invalid_input_rejection()
            return
        captured = set(self.state.get("captured_checkpoint_ids") or [])
        seen: set[str] = set()
        retained: list[dict[str, Any]] = []
        for target in pending:
            valid = (
                isinstance(target, dict)
                and isinstance(target.get("checkpoint_id"), str)
                and bool(target.get("checkpoint_id"))
                and isinstance(target.get("metaorder_id"), str)
                and bool(target.get("metaorder_id"))
                and isinstance(target.get("coin"), str)
                and bool(preserve_native_instrument_symbol(target.get("coin")))
                and valid_checkpoint_stage(target.get("stage"))
                and type(target.get("target_wall_ms")) is int
                and target["target_wall_ms"] > 0
                and type(target.get("attempts", 0)) is int
                and target.get("attempts", 0) >= 0
            )
            if not valid:
                timestamp = target.get("target_wall_ms") if isinstance(target, dict) else None
                self._record_invalid_input_rejection(timestamp)
                continue
            checkpoint_id = target["checkpoint_id"]
            if checkpoint_id in seen:
                self._record_invalid_input_rejection(target.get("target_wall_ms"))
                continue
            seen.add(checkpoint_id)
            if checkpoint_id not in captured:
                retained.append(target)
        self.state["pending"] = retained

    def _record_invalid_input_rejection(self, received_at_ms: Any = None) -> None:
        """Count and time-box rejected input; unknown timestamps quarantine since last good input."""
        now_ms = int(self.clock_ms())
        self.state["counters"]["invalid_rejected"] += 1
        if type(received_at_ms) is int and 0 < received_at_ms <= now_ms:
            start_ms = received_at_ms
        else:
            last_received = self.state.get("last_input_received_ms")
            clean_epoch = self.state.get("clean_epoch_ms")
            candidate = last_received if type(last_received) is int and last_received > 0 else clean_epoch
            start_ms = candidate if type(candidate) is int and candidate > 0 else now_ms
        GAPS.ajouter_fenetre(
            self.state,
            GAPS.fenetre(
                GAPS.TROU_REJET_INVALIDE,
                debut_ms=min(start_ms, now_ms),
                fin_ms=max(start_ms, now_ms),
            ),
        )

    def _record_temporal_rejection(
        self, *, counter: str, nature: str, received_at_ms: int, now_ms: int,
    ) -> None:
        self.state["counters"][counter] = int(
            self.state["counters"].get(counter) or 0
        ) + 1
        GAPS.ajouter_fenetre(
            self.state,
            GAPS.fenetre(
                nature,
                debut_ms=min(received_at_ms, now_ms),
                fin_ms=max(received_at_ms, now_ms),
            ),
        )

    def _enqueue_checkpoints(self, additions: list[dict[str, Any]]) -> bool:
        """Admit one logical checkpoint batch or reject it visibly as a unit."""

        pending = list(self.state.get("pending") or [])
        for checkpoint in additions:
            if (
                not isinstance(checkpoint, dict)
                or not valid_checkpoint_stage(checkpoint.get("stage"))
                or not isinstance(checkpoint.get("checkpoint_id"), str)
                or not checkpoint.get("checkpoint_id")
            ):
                self._record_invalid_input_rejection(
                    checkpoint.get("target_wall_ms") if isinstance(checkpoint, dict) else None
                )
                return False
        for stage in {str(checkpoint["stage"]) for checkpoint in additions}:
            record_checkpoint_stage(
                self.state, stage=stage, outcome="planned",
                count=sum(checkpoint["stage"] == stage for checkpoint in additions),
            )
        if len(pending) + len(additions) > MAX_PENDING:
            counters = self.state["counters"]
            counters["pending_overflow_rejected"] = int(
                counters.get("pending_overflow_rejected") or 0
            ) + len(additions)
            for stage in {str(checkpoint["stage"]) for checkpoint in additions}:
                record_checkpoint_stage(
                    self.state, stage=stage, outcome="overflow",
                    count=sum(checkpoint["stage"] == stage for checkpoint in additions),
                )
            # Ce lot de checkpoints n'existera jamais : la fenetre couvre les instants qu'il
            # devait observer. `n` vaut le nombre d'unites de compteur, pour que la
            # reconciliation « somme des fenetres == compteur » tienne exactement.
            cibles = [int(x.get("target_wall_ms") or 0) for x in additions
                      if type(x.get("target_wall_ms")) is int]
            maintenant = self.clock_ms()
            GAPS.ajouter_fenetre(self.state, GAPS.fenetre(
                GAPS.TROU_DEBORDEMENT,
                debut_ms=min(cibles) if cibles else maintenant,
                fin_ms=max(cibles) if cibles else maintenant,
                n=len(additions)))
            return False
        pending.extend(additions)
        self.state["pending"] = pending
        return True

    def _schedule_fill(self, fill: Mapping[str, Any], *, now_ms: int) -> None:
        try:
            vault = str(fill["vault"]).lower()
            coin = preserve_native_instrument_symbol(fill["coin"])
            direction_raw = fill.get("signe") if "signe" in fill else fill.get("sens")
            direction = _strict_int(direction_raw, "direction")
            fill_ts_ms = _strict_int(fill["ts_ms"], "ts_ms")
            received_at_ms = _strict_int(fill["received_at_ms"], "received_at_ms")
        except (KeyError, TypeError, ValueError, OverflowError):
            self._record_invalid_input_rejection(fill.get("received_at_ms"))
            return
        if (
            fill.get("source") != "LIVE_WS"
            or _snapshot_marker(fill) is not False
            or not ADDRESS_RE.fullmatch(vault)
            or not coin
            or direction not in (-1, 1)
            or fill_ts_ms <= 0
            or received_at_ms < fill_ts_ms
            or received_at_ms - fill_ts_ms > MAX_TARGET_LAG_MS
        ):
            self._record_invalid_input_rejection(received_at_ms)
            return
        expected_direction = expected_open_direction(fill)
        if expected_direction is None:
            meta_state = dict(self.state.get("metaorder_state") or {})
            meta_state.pop(f"{vault}|{coin}", None)
            self.state["metaorder_state"] = meta_state
            self.state["counters"]["non_entry_rejected"] += 1
            return
        if direction != expected_direction:
            self.state["counters"]["direction_contradictions_rejected"] += 1
            return
        entry_action = classify_live_entry_action(fill)
        if entry_action is None:
            self.state["counters"]["non_entry_rejected"] += 1
            return
        if now_ms < received_at_ms or now_ms - received_at_ms > MAX_TARGET_LAG_MS:
            self._record_temporal_rejection(
                counter="stale_rejected", nature=GAPS.TROU_REJET_TARDIF,
                received_at_ms=received_at_ms, now_ms=now_ms,
            )
            return
        event_id = _event_identity(fill)
        recent = list(self.state.get("recent_event_ids") or [])
        if event_id in set(recent):
            self.state["counters"]["duplicates_rejected"] += 1
            return
        key = f"{vault}|{coin}"
        meta_state = dict(self.state.get("metaorder_state") or {})
        previous = meta_state.get(key) if isinstance(meta_state.get(key), dict) else None
        if previous is not None and fill_ts_ms < int(previous.get("last_fill_ts_ms") or 0):
            self._record_temporal_rejection(
                counter="out_of_order_rejected", nature=GAPS.TROU_REJET_ORDRE,
                received_at_ms=received_at_ms, now_ms=now_ms,
            )
            return
        recent.append(event_id)
        self.state["recent_event_ids"] = _trim(recent, MAX_EVENT_IDS)
        self.state["counters"]["valid_live_fills"] += 1
        if (
            previous is not None
            and previous.get("checkpoint_admission_blocked")
            and entry_action == "ADD"
        ):
            previous["last_fill_ts_ms"] = fill_ts_ms
            meta_state[key] = previous
            self.state["metaorder_state"] = meta_state
            self.state["counters"]["continuations"] += 1
            self.state["counters"]["blocked_metaorder_fills"] += 1
            return
        continuation = bool(
            entry_action == "ADD"
            and previous
            and int(previous.get("direction") or 0) == direction
            and fill_ts_ms - int(previous.get("last_fill_ts_ms") or 0) <= METAORDER_GAP_MS
        )
        if continuation:
            previous["last_fill_ts_ms"] = fill_ts_ms
            previous["fill_count"] = max(1, int(previous.get("fill_count") or 1)) + 1
            if (
                int(previous["fill_count"]) >= CONTINUATION_SIGNAL_FILL_COUNT
                and not previous.get("continuation_metaorder_id")
                and not previous.get("continuation_admission_blocked")
            ):
                continuation_id = canonical_metaorder_id(
                    vault=vault,
                    coin=coin,
                    direction=direction,
                    signal_ts_ms=received_at_ms,
                    first_event_id=event_id,
                )
                base = {
                    "coin": coin,
                    "vault": vault,
                    "direction": direction,
                    "signal_ts_ms": received_at_ms,
                    "signal_event_id": event_id,
                    "signal_action": entry_action,
                    "metaorder_id": continuation_id,
                    "attempts": 0,
                }
                # REFERENCE : carnet DEJA RECU avant le signal, ecrit tout de suite (bloqueur
                # P0). ENTRY/EXIT restent des observations posterieures a leur cible, ce que la
                # spec autorise explicitement.
                #
                # REPLI : si aucun carnet pre-signal n'est eligible, on programme l'ancienne
                # requete REST. Elle sera refusee par l'executeur (`REFERENCE_NOT_AVAILABLE_AT_
                # SIGNAL`) — c'est le point : le refus reste VISIBLE avec son motif, au lieu de
                # disparaitre en « aucune reference ». Un seul des deux chemins s'execute, donc
                # l'identifiant de checkpoint reste unique.
                if self._schedule_metaorder_checkpoints(base):
                    previous["continuation_metaorder_id"] = continuation_id
                    counters = self.state["counters"]
                    counters["continuation_signals_started"] = int(
                        counters.get("continuation_signals_started") or 0
                    ) + 1
                else:
                    previous["continuation_admission_blocked"] = True
            meta_state[key] = previous
            self.state["metaorder_state"] = meta_state
            self.state["counters"]["continuations"] += 1
            return

        identifier = canonical_metaorder_id(
            vault=vault,
            coin=coin,
            direction=direction,
            signal_ts_ms=received_at_ms,
            first_event_id=event_id,
        )
        base = {
            "coin": coin,
            "vault": vault,
            "direction": direction,
            "signal_ts_ms": received_at_ms,
            "signal_event_id": event_id,
            "signal_action": entry_action,
            "metaorder_id": identifier,
            "attempts": 0,
        }
        # REFERENCE liée à un carnet DEJA RECU (bloqueur P0 du 16/11), avec repli REST visible.
        if not self._schedule_metaorder_checkpoints(base):
            meta_state[key] = {
                "direction": direction,
                "last_fill_ts_ms": fill_ts_ms,
                "fill_count": 1,
                "metaorder_id": identifier,
                "checkpoint_admission_blocked": True,
            }
            self.state["metaorder_state"] = meta_state
            return
        meta_state[key] = {
            "direction": direction,
            "last_fill_ts_ms": fill_ts_ms,
            "fill_count": 1,
            "metaorder_id": identifier,
        }
        self.state["metaorder_state"] = meta_state
        self.state["counters"]["metaorders_started"] += 1

    def _schedule_metaorder_checkpoints(self, base: Mapping[str, Any]) -> bool:
        signal_ms = int(base["signal_ts_ms"])
        identifier = str(base["metaorder_id"])
        entry = {
            **base,
            "stage": "ENTRY",
            "checkpoint_id": f"{identifier}:ENTRY",
            "target_wall_ms": signal_ms + COPY_DELAY_MS,
        }
        reference_available = self._reference_available(base, signal_received_ms=signal_ms)
        if not reference_available:
            # Keep the precise rejection reason visible while still reserving both
            # the explicit REFERENCE attempt and the ENTRY target as one batch.
            self._emettre_reference_liee(base, signal_received_ms=signal_ms)
        additions = [entry] if reference_available else [
            {
                **base,
                "stage": "REFERENCE",
                "checkpoint_id": f"{identifier}:REFERENCE",
                "target_wall_ms": signal_ms,
            },
            entry,
        ]
        if len(self.state.get("pending") or []) + len(additions) > MAX_PENDING:
            self._enqueue_checkpoints(additions)
            return False
        if reference_available and self._emettre_reference_liee(
            base, signal_received_ms=signal_ms,
        ):
            return self._enqueue_checkpoints(additions)
        if reference_available:
            additions.insert(0, {
                **base,
                "stage": "REFERENCE",
                "checkpoint_id": f"{identifier}:REFERENCE",
                "target_wall_ms": signal_ms,
            })
        if len(self.state.get("pending") or []) + len(additions) > MAX_PENDING:
            self._enqueue_checkpoints(additions)
            return False
        return self._enqueue_checkpoints(additions)

    @staticmethod
    def _exit_checkpoints(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "coin": str(entry["coin"]),
                **{
                    key: entry[key]
                    for key in (
                        "vault",
                        "direction",
                        "signal_ts_ms",
                        "signal_event_id",
                        "signal_action",
                    )
                    if key in entry
                },
                "metaorder_id": str(entry["metaorder_id"]),
                "stage": f"EXIT_{horizon_ms}",
                "checkpoint_id": f"{entry['metaorder_id']}:EXIT:{horizon_ms}",
                "target_wall_ms": int(entry["captured_wall_ms"]) + horizon_ms,
                "attempts": 0,
            }
            for horizon_ms in HORIZONS_MS
        ]

    def _capture_due(self, *, now_ms: int) -> tuple[int, int]:
        self._sanitize_pending()
        captured_ids = list(self.state.get("captured_checkpoint_ids") or [])
        captured_set = set(captured_ids)
        remaining: list[dict[str, Any]] = []
        additions: list[dict[str, Any]] = []
        fetch_cache: dict[str, tuple[int, dict[str, Any] | None]] = {}
        captured_now = 0
        expired_now = 0
        for checkpoint in sorted(
            list(self.state.get("pending") or []),
            key=lambda row: (int(row.get("target_wall_ms") or 0), str(row.get("checkpoint_id") or "")),
        ):
            checkpoint_id = str(checkpoint.get("checkpoint_id") or "")
            target_ms = int(checkpoint.get("target_wall_ms") or 0)
            if not checkpoint_id or checkpoint_id in captured_set:
                continue
            if now_ms < target_ms:
                remaining.append(checkpoint)
                continue
            if now_ms - target_ms > MAX_TARGET_LAG_MS:
                expired_now += 1
                record_checkpoint_stage(
                    self.state, stage=str(checkpoint["stage"]), outcome="expired",
                )
                # Le carnet de cette cible n'a jamais ete capture. La periode entre la cible et
                # maintenant est donc sans observation pour ce metaordre : on la declare.
                GAPS.ajouter_fenetre(self.state, GAPS.fenetre(
                    GAPS.TROU_EXPIRATION, debut_ms=target_ms, fin_ms=now_ms))
                continue
            coin = preserve_native_instrument_symbol(checkpoint["coin"])
            cached = fetch_cache.get(coin)
            if cached is None:
                try:
                    raw = self.fetch_book(coin)
                except Exception:  # noqa: BLE001 - collection must remain alive on network errors
                    raw = None
                received_at_ms = self.clock_ms()
                parsed = (
                    _parse_book(raw, received_at_ms=received_at_ms, expected_coin=coin)
                    if isinstance(raw, Mapping)
                    else None
                )
                fetch_cache[coin] = (received_at_ms, parsed)
            else:
                received_at_ms, parsed = cached
            if parsed is None or not (0 <= received_at_ms - target_ms <= MAX_TARGET_LAG_MS):
                checkpoint["attempts"] = int(checkpoint.get("attempts") or 0) + 1
                self.state["counters"]["fetch_retries"] += 1
                remaining.append(checkpoint)
                continue
            row = {
                "schema_version": "hypersmart.copy_vault_l2.v1",
                "instrument_identity_schema": INSTRUMENT_IDENTITY_SCHEMA,
                "coin": preserve_native_instrument_symbol(checkpoint["coin"]),
                **{
                    key: checkpoint[key]
                    for key in (
                        "vault",
                        "direction",
                        "signal_ts_ms",
                        "signal_event_id",
                        "signal_action",
                    )
                    if key in checkpoint
                },
                "received_at_ms": received_at_ms,
                **parsed,
                "source": "HYPERLIQUID_INFO_L2BOOK_CAUSAL_CHECKPOINT",
                "data_origin": "REAL_OBSERVED",
                "causal_observation": True,
                "paper_read_only": True,
                "real_execution": False,
                "checkpoint_stage": str(checkpoint["stage"]),
                "checkpoint_target_ms": target_ms,
                "checkpoint_id": checkpoint_id,
                "metaorder_id": str(checkpoint["metaorder_id"]),
                "collector_protocol": COMPANION_PROTOCOL,
                "writer_run_id": str(self.state["writer_run_id"]),
                "clean_epoch_ms": int(self.state["clean_epoch_ms"]),
            }
            _append_jsonl(self.output_path, row)
            record_checkpoint_stage(
                self.state, stage=str(checkpoint["stage"]), outcome="captured",
            )
            captured_ids.append(checkpoint_id)
            captured_set.add(checkpoint_id)
            captured_now += 1
            if checkpoint.get("stage") == "ENTRY":
                additions.extend(self._exit_checkpoints({
                    **checkpoint,
                    "captured_wall_ms": received_at_ms,
                }))
        self.state["pending"] = remaining
        self._enqueue_checkpoints(additions)
        self.state["captured_checkpoint_ids"] = _trim(captured_ids, MAX_CHECKPOINT_IDS)
        self.state["counters"]["checkpoints_captured"] += captured_now
        self.state["counters"]["checkpoints_expired"] += expired_now
        return captured_now, expired_now

    def _declarer_un_arret(self, now_ms: int) -> None:
        """Arrete, endormi ou bloque plus de MAX_TARGET_LAG_MS, l'ecrivain n'a rien observe.

        17/11/2026 : la veille du PC n'etait visible que par les checkpoints qu'elle faisait
        expirer. Sans checkpoint en attente, aucun trou n'etait declare.
        """
        precedent = self.state.get("updated_at_ms")
        if type(precedent) is not int or precedent <= 0:
            return
        # Un fill recu a l'instant r est encore accepte a cette passe si now - r <= MAX_TARGET_LAG_MS :
        # l'intervalle reellement aveugle est donc ]precedent, now - MAX_TARGET_LAG_MS[. Le debut
        # est decale de la marge de garde pour ne pas avaler les lignes de la passe precedente.
        debut, fin = precedent + GAPS.MARGE_MS + 1, now_ms - MAX_TARGET_LAG_MS
        if fin <= debut:
            return
        counters = self.state["counters"]
        counters["writer_outages"] = int(counters.get("writer_outages") or 0) + 1
        GAPS.ajouter_fenetre(self.state, GAPS.fenetre(GAPS.TROU_ARRET, debut_ms=debut, fin_ms=fin))

    def poll_once(self) -> dict[str, Any]:
        now_ms = self.clock_ms()
        self._declarer_un_arret(now_ms)
        rows = self._read_appended_lines()
        # Read target fill times first so the same-pass WS scan can pin each newest
        # strictly pre-signal book before a later burst evicts it from the small ring.
        self._lire_carnets_du_ruban(required_signals=rows)
        for row in rows:
            self._schedule_fill(row, now_ms=now_ms)
        captured, expired = self._capture_due(now_ms=self.clock_ms())
        self.state["updated_at_ms"] = self.clock_ms()
        _atomic_write(self.state_path, self.state)
        counters = dict(self.state.get("counters") or {})
        receipt = coverage_receipt(
            counters,
            expected_lines=None,
            input_read_status=str(self.state.get("input_read_status") or "NOT_READ"),
            pending_checkpoints=self.state.get("pending") or [],
            checkpoint_stage_counts=self.state.get("checkpoint_stage_counts") or {},
            stage_accounting_complete=(
                self.state.get("checkpoint_stage_accounting_complete") is True
            ),
        )
        collector_gap_count = receipt.get("gap_count")
        if type(collector_gap_count) is not int or collector_gap_count < 0:
            collector_gap_count = None
        journal_coherent, journal_reason = GAPS.journal_coherent(self.state)
        if not journal_coherent:
            receipt["status"] = "UNMEASURABLE"
            receipt["reason"] = f"GAP_JOURNAL_INCOHERENT:{journal_reason}"
        return {
            "protocol": COMPANION_PROTOCOL,
            "identity_migration_reset": self.state.get("identity_migration_reset"),
            "lines": len(rows),
            "captured": captured,
            "expired": expired,
            "pending": len(self.state.get("pending") or []),
            "counters": counters,
            "collector_gap_count": collector_gap_count,
            "coverage_receipt_status": receipt["status"],
            "coverage_receipt_reason": receipt["reason"],
            "coverage_receipt": receipt,
            "gap_journal_status": "PROVEN" if journal_coherent else "UNMEASURABLE",
            "gap_journal_reason": journal_reason,
            "replay_evidence_complete": receipt["status"] == "PROVEN",
            "paper_read_only": True,
            "real_execution": False,
        }


__all__ = [
    "COMPANION_PROTOCOL",
    "CopyVaultCheckpointTail",
    "HORIZONS_MS",
    "INFO_URL",
    "INPUT_RELPATH",
    "MAX_TARGET_LAG_MS",
    "OUTPUT_RELPATH",
    "SCHEMA_VERSION",
    "STATE_RELPATH",
    "coverage_receipt",
    "fetch_hyperliquid_l2_book",
]
