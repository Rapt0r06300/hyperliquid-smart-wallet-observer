"""État durable de l'écrivain des points de contrôle Copy-Vault : état neuf, reprise, nouvelle époque.

10/12/2026 : extrait tel quel de ``copy_vault_checkpoint_tail`` (le fichier dépassait 800 lignes) ; tous ces
noms restent importables depuis ce module-là (ré-export). Lecture seule, PAPER, aucun ordre.
"""
from __future__ import annotations

import json
import secrets
import time
from pathlib import Path
from typing import Any

from hl_observer.backtesting.copy_vault_executable import CHECKPOINT_COLLECTOR_PROTOCOL
from hl_observer.backtesting.copy_vault_protocol import (
    CHECKPOINT_WRITER_STATE_SCHEMA,
    INSTRUMENT_IDENTITY_SCHEMA,
)
from hl_observer.collection import copy_vault_gap_windows as GAPS
from hl_observer.collection.copy_vault_checkpoint_contracts import (
    _atomic_write,
    _valid_state_nonnegative_int,
)
from hl_observer.collection.copy_vault_checkpoint_socle import _file_identity

SCHEMA_VERSION = CHECKPOINT_WRITER_STATE_SCHEMA
COMPANION_PROTOCOL = CHECKPOINT_COLLECTOR_PROTOCOL
INPUT_RELPATH = Path("runtime") / "data" / "vault_fills_live.jsonl"
OUTPUT_RELPATH = Path("runtime") / "data" / "copy_vault_l2_tape.jsonl"
STATE_RELPATH = Path("runtime") / "data" / "copy_vault_checkpoint_tail_state.json"


def _default_state(*, offset: int, output_offset: int, now_ms: int) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "instrument_identity_schema": INSTRUMENT_IDENTITY_SCHEMA,
        "paper_read_only": True,
        "real_execution": False,
        "protocol": COMPANION_PROTOCOL,
        "initialized_at_ms": int(now_ms),
        "writer_run_id": "copy-writer-" + secrets.token_hex(8),
        "clean_epoch_ms": int(now_ms),
        "input_offset": max(0, int(offset)),
        "output_start_offset": max(0, int(output_offset)),
        # 16/11/2026 — JOURNAL DES FENETRES DE TROU. Les compteurs ci-dessous sont cumulatifs
        # sur tout le run : un seul incident fermait l'epoque entiere cote lecteur. On publie
        # desormais OU se situe chaque trou, pour que le lecteur segmente au lieu de tout refuser.
        # Les compteurs ne sont JAMAIS remis a zero : un trou historique reste un trou historique.
        "gap_windows_schema": GAPS.SCHEMA_FENETRES,
        "gap_windows": [],
        "gap_windows_dropped": 0,
        "last_input_received_ms": 0,
        "lane_offset": 0,
        "lane_file_identity": None,
        "recent_event_ids": [],
        "captured_checkpoint_ids": [],
        "metaorder_state": {},
        "pending": [],
        "input_read_status": "NOT_READ",
        "checkpoint_stage_counts": {},
        "checkpoint_stage_accounting_complete": True,
        "counters": {
            "complete_lines": 0,
            "valid_live_fills": 0,
            "duplicates_rejected": 0,
            "invalid_rejected": 0,
            "non_entry_rejected": 0,
            "direction_contradictions_rejected": 0,
            "stale_rejected": 0,
            "out_of_order_rejected": 0,
            "input_read_errors": 0,
            "blocked_metaorder_fills": 0,
            "metaorders_started": 0,
            "continuations": 0,
            "continuation_signals_started": 0,
            "checkpoints_captured": 0,
            "checkpoints_expired": 0,
            "fetch_retries": 0,
            "input_rotations": 0,
            "reconnect_backfill_blocked": 0,
            "writer_outages": 0,
            "pending_overflow_rejected": 0,
            "identity_migration_resets": 0,
            # 16/11/2026 — liaison du carnet de REFERENCE pré-signal (bloqueur P0).
            "reference_bound_presignal": 0,
            "reference_no_presignal_book": 0,
            "reference_presignal_too_old": 0,
        },
    }


class EtatDeLEcrivain:
    """Chargement et renouvellement de l'état de l'écrivain (mixin de ``CopyVaultCheckpointTail``).

    Attend sur ``self`` : ``root``, ``input_path``, ``output_path``, ``state_path`` et ``clock_ms``.
    """

    def _load_or_initialize(self) -> dict[str, Any]:
        try:
            loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError, TypeError):
            loaded = None
        preserved_loaded = loaded
        if (
            isinstance(loaded, dict)
            and loaded.get("schema_version") == SCHEMA_VERSION
            and loaded.get("instrument_identity_schema") == INSTRUMENT_IDENTITY_SCHEMA
            and loaded.get("paper_read_only") is True
            and loaded.get("real_execution") is False
            and loaded.get("protocol") == COMPANION_PROTOCOL
        ):
            critical_state_fields = ("input_offset", "output_start_offset", "clean_epoch_ms")
            if (
                any(
                    not _valid_state_nonnegative_int(loaded.get(field))
                    for field in critical_state_fields
                )
                or not isinstance(loaded.get("pending"), list)
                or not isinstance(loaded.get("recent_event_ids"), list)
                or not isinstance(loaded.get("captured_checkpoint_ids"), list)
                or not isinstance(loaded.get("metaorder_state"), dict)
                or not isinstance(loaded.get("writer_run_id"), str)
            ):
                loaded = None
        if (
            isinstance(loaded, dict)
            and loaded.get("schema_version") == SCHEMA_VERSION
            and loaded.get("instrument_identity_schema") == INSTRUMENT_IDENTITY_SCHEMA
            and loaded.get("paper_read_only") is True
            and loaded.get("real_execution") is False
            and loaded.get("protocol") == COMPANION_PROTOCOL
        ):
            counters = loaded.get("counters")
            if not isinstance(counters, dict):
                counters = {}
                loaded["counters"] = counters
            defaults = _default_state(
                offset=0, output_offset=0, now_ms=self.clock_ms()
            )["counters"]
            for name, value in defaults.items():
                counters.setdefault(name, value)
            if "checkpoint_stage_counts" not in loaded:
                loaded["checkpoint_stage_counts"] = {}
                loaded["checkpoint_stage_accounting_complete"] = (
                    int(counters.get("checkpoints_captured") or 0) == 0
                    and not loaded.get("pending")
                )
            elif not isinstance(loaded.get("checkpoint_stage_counts"), dict):
                loaded["checkpoint_stage_counts"] = {}
                loaded["checkpoint_stage_accounting_complete"] = False
            else:
                loaded.setdefault("checkpoint_stage_accounting_complete", True)
            if "input_file_identity" not in loaded:
                try:
                    loaded["input_file_identity"] = _file_identity(self.input_path.stat(), self.input_path)
                except OSError:
                    loaded["input_file_identity"] = None
            # 16/11/2026 — MIGRATION HONNETE VERS LE JOURNAL DE FENETRES. Un etat ecrit par
            # l'ancien code n'a pas de journal. Deux cas, et un seul est certifiable :
            #  * les trois compteurs de trou sont EXACTEMENT a zero -> il n'y a rien a expliquer,
            #    on peut ouvrir le journal vide sans mentir ;
            #  * un compteur est non nul -> les trous existent mais leur POSITION est perdue. On
            #    n'ouvre PAS le journal : le lecteur restera ferme, et la raison le dira. Aucune
            #    reparation retroactive : c'est exactement le cas du run du 16/11 (43 expirations,
            #    1 rotation) et il doit rester non certifiable.
            rollover_reason: str | None = None
            if loaded.get("gap_windows_schema") != GAPS.SCHEMA_FENETRES:
                anciens = [loaded["counters"].get(nom) for nom in GAPS.COMPTEUR_PAR_NATURE.values()]
                if all(type(v) is int and v == 0 for v in anciens):
                    loaded["gap_windows_schema"] = GAPS.SCHEMA_FENETRES
                    loaded["gap_windows"] = []
                    loaded["gap_windows_dropped"] = 0
                else:
                    rollover_reason = (
                        "TROUS_ANTERIEURS_SANS_FENETRE:" + ",".join(
                            f"{nom}={loaded['counters'].get(nom)}"
                            for nom in GAPS.COMPTEUR_PAR_NATURE.values()))
            else:
                coherent, reason = GAPS.journal_coherent(loaded)
                if not coherent:
                    rollover_reason = reason
            if rollover_reason is not None:
                return self._start_clean_gap_epoch(loaded, reason=rollover_reason)
            loaded.setdefault("last_input_received_ms", 0)
            if isinstance(loaded.get("gap_windows"), list):
                # Un incident = un intervalle (union et sommes conservees) : voir GAPS.compacter.
                loaded["gap_windows"] = GAPS.compacter(loaded["gap_windows"])
            return loaded
        try:
            offset = self.input_path.stat().st_size
        except OSError:
            offset = 0
        try:
            output_offset = self.output_path.stat().st_size
        except OSError:
            output_offset = 0
        state = _default_state(
            offset=offset, output_offset=output_offset, now_ms=self.clock_ms()
        )
        if isinstance(preserved_loaded, dict):
            archived_state_path = self.state_path.with_name(
                f"{self.state_path.name}.identity-migration-{time.time_ns()}.json"
            )
            _atomic_write(archived_state_path, preserved_loaded)
            state["identity_migration_reset"] = {
                "reason": "INSTRUMENT_IDENTITY_SCHEMA_CHANGED_OR_UNVERIFIED",
                "previous_schema_version": preserved_loaded.get("schema_version"),
                "previous_instrument_identity_schema": preserved_loaded.get(
                    "instrument_identity_schema"
                ),
                "preserved_state_path": str(archived_state_path.relative_to(self.root)),
            }
            state["counters"]["identity_migration_resets"] = 1
        try:
            state["input_file_identity"] = _file_identity(self.input_path.stat(), self.input_path)
        except OSError:
            state["input_file_identity"] = None
        _atomic_write(self.state_path, state)
        return state

    def _start_clean_gap_epoch(self, previous: dict[str, Any], *, reason: str) -> dict[str, Any]:
        """Archive an unprovable writer receipt and start a fresh, forward-only epoch.

        Historical lines and counters stay in the archived state.  The new epoch starts at the
        current ends of the live-fill and L2 tapes, so no old event can be silently recertified.
        """

        try:
            offset = self.input_path.stat().st_size
        except OSError:
            offset = 0
        try:
            output_offset = self.output_path.stat().st_size
        except OSError:
            output_offset = 0
        now_ms = self.clock_ms()
        archived_state_path = self.state_path.with_name(
            f"{self.state_path.name}.gap-epoch-{time.time_ns()}.json"
        )
        _atomic_write(archived_state_path, previous)
        state = _default_state(
            offset=offset,
            output_offset=output_offset,
            now_ms=now_ms,
        )
        try:
            state["input_file_identity"] = _file_identity(
                self.input_path.stat(), self.input_path
            )
        except OSError:
            state["input_file_identity"] = None
        state["gap_epoch_rollover"] = {
            "reason": str(reason),
            "previous_writer_run_id": previous.get("writer_run_id"),
            "previous_clean_epoch_ms": previous.get("clean_epoch_ms"),
            "preserved_state_path": str(archived_state_path.relative_to(self.root)),
            "input_start_offset": offset,
            "output_start_offset": output_offset,
        }
        _atomic_write(self.state_path, state)
        return state
