"""Signaux Copy-Vault ÉVALUABLES : ceux qui disposent d'un carnet causal au moment du signal.

Un signal sans carnet observé juste avant lui ne peut produire aucun trade en replay (pas de prix
exécutable, donc refus). Deux conséquences mesurées le 2026-11-10 quand on l'ignorait :

* la découpe TRAIN / VALIDATION / OOS était faite sur TOUS les jours de signal (768 jours
  d'historique sans carnet + quelques jours avec) : TRAIN tombait entièrement dans la période
  sans carnet, et 133 676 jeux de paramètres ont été essayés sur une entrée structurellement vide ;
* le contrôle d'alignement reconstruisait la liste des horodatages de carnet pour chaque signal
  (coût quadratique, impraticable sur des centaines de milliers de signaux).

Ce module pur calcule l'alignement une fois, en temps quasi linéaire, et rend les horodatages des
signaux évaluables : c'est sur eux que la découpe temporelle doit porter. La règle ne dépend que
de la DISPONIBILITÉ des données (carnet reçu au plus tard au signal), jamais d'un résultat.
"""
from __future__ import annotations

import bisect
import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

#: âge maximal du dernier carnet connu au moment du signal (même borne que le contrôle historique)
MAX_BOOK_AGE_MS = 30_000
DAY_MS = 86_400_000
AVAILABILITY_CLOCK_SCHEMA = "hypersmart.copy_vault_availability_clock.v1"
#: Un jour ne sert de base à la découpe que s'il porte au moins ce nombre de signaux évaluables.
#: Mesuré le 2026-11-11 : une quinzaine de signaux isolés, étalés sur des jours d'octobre, suffisaient
#: à franchir le minimum de jours ; TRAIN ne contenait alors que ces signaux isolés et tous les
#: jours denses tombaient en VALIDATION / OOS (recherche de nouveau quasi vide, très lente).
MIN_SIGNALS_PER_DAY = 10


class AvailabilityClocks(dict[str, Sequence[int]]):
    """Compact clock map carrying the loader's explicit availability-time contract."""

    def __init__(self, values=None, *, basis: str = "") -> None:
        if basis != "RECEIVED_OR_OBSERVED_AT_MS":
            raise ValueError("AVAILABILITY_CLOCK_UNVERIFIED")
        super().__init__(values or {})
        self.availability_clock_attestation = {
            "schema_version": AVAILABILITY_CLOCK_SCHEMA,
            "verified": True,
            "basis": basis,
        }


def _signal_identity(
    row: Mapping[str, Any],
) -> tuple[tuple[str, str, str], str] | None:
    """Return a stable signal key and payload fingerprint.

    Prefer the producer's native metaorder/event identity. If none exists, exact
    canonical content is only a conservative duplicate detector; it cannot prove
    two non-identical rows are different economic events.
    """
    try:
        payload = json.dumps(
            dict(row), ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError):
        return None
    fingerprint = hashlib.sha256(payload).hexdigest()
    for field in ("metaorder_id", "signal_id", "native_event_id", "event_id", "trade_id"):
        value = row.get(field)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (str, int)) and str(value).strip():
            return ("native", field, str(value)), fingerprint
    return ("content_sha256", "canonical_row", fingerprint), fingerprint


def evaluable_signals(
    metaorders: Sequence[Mapping[str, Any]],
    books: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    *,
    horloges: Mapping[str, Sequence[int]] | None = None,
    max_book_age_ms: int = MAX_BOOK_AGE_MS,
    min_signals_per_day: int | None = None,
) -> dict[str, Any]:
    """Horodatages des signaux ayant un carnet causal récent, et décomptes d'audit.

    ``timestamps`` : instants de signal évaluables des jours DENSES (au moins
    ``min_signals_per_day`` signaux évaluables) : c'est la base de la découpe temporelle.
    ``aligned_adds`` : nombre de signaux ``ADD`` évaluables, tous jours confondus (contrat
    historique du labo). ``summary`` : décomptes par action et par jour UTC, pour les rapports.
    """
    if min_signals_per_day is None:
        min_signals_per_day = MIN_SIGNALS_PER_DAY          # lu à l'appel : règle unique du module
    if type(min_signals_per_day) is not int or min_signals_per_day <= 0:
        raise ValueError("MIN_SIGNALS_PER_DAY_INVALIDE")
    if type(max_book_age_ms) is not int or max_book_age_ms < 0:
        raise ValueError("MAX_BOOK_AGE_MS_INVALIDE")
    # 22/11/2026 — DEUX ENTREES, JAMAIS DEVINEES. Cette fonction ne lit qu'un champ de chaque
    # carnet (`ts_ms`), mais le chargeur gardait la ligne entiere : 32,7 M dicts x ~700 o =
    # 23 Go, ce qui explique le RSS de 24,2 Go mesure sur 8 jours (RAM libre a 0,6 Go). Les
    # memes instants en `array("q")` tiennent dans 0,26 Go, et la sonde a mesure que le split
    # SE FORME ainsi (7 journees denses pour 0,084 Go).
    #
    # On EXIGE l'un ou l'autre, explicitement. Renifler le type ferait silencieusement autre
    # chose que ce que l'appelant croit — et ici << autre chose >> voudrait dire des signaux
    # declares evaluables sans carnet, donc de l'executabilite fabriquee.
    if (books is None) == (horloges is None):
        raise ValueError(
            "FOURNIR_BOOKS_OU_HORLOGES: exactement l'un des deux, jamais les deux ni aucun"
        )
    availability_clock_missing_rows = 0
    availability_clock_conflicting_rows = 0
    if horloges is None:
        construites: dict[str, list[int]] = {}
        for coin, rows in (books or {}).items():
            stamps = []
            for row in rows:
                clocks = [row[key] for key in ("availability_ts_ms", "received_at_ms", "observed_at_ms")
                          if row.get(key) is not None]
                if not clocks or any(type(clock) is not int or clock <= 0 for clock in clocks):
                    availability_clock_missing_rows += 1
                    continue
                declared = row.get("availability_ts_ms")
                if declared is not None and declared < max(clocks):
                    availability_clock_conflicting_rows += 1
                    continue
                stamps.append(max(clocks))
            if any(stamps[i] > stamps[i + 1] for i in range(len(stamps) - 1)):
                stamps.sort()
            construites[str(coin)] = stamps
        horloges = construites
    else:
        attestation = getattr(horloges, "availability_clock_attestation", None)
        if (
            not isinstance(attestation, Mapping)
            or attestation.get("schema_version") != AVAILABILITY_CLOCK_SCHEMA
            or attestation.get("verified") is not True
            or attestation.get("basis") != "RECEIVED_OR_OBSERVED_AT_MS"
        ):
            raise ValueError("AVAILABILITY_CLOCK_UNVERIFIED")
    raw_count = len(metaorders)
    identities: dict[tuple[str, str, str], tuple[Mapping[str, Any], str]] = {}
    conflicted: set[tuple[str, str, str]] = set()
    duplicate_rows = 0
    identity_unavailable = 0
    for row in metaorders:
        if not isinstance(row, Mapping):
            identity_unavailable += 1
            continue
        identity = _signal_identity(row)
        if identity is None:
            identity_unavailable += 1
            continue
        key, fingerprint = identity
        previous = identities.get(key)
        if previous is None:
            identities[key] = (row, fingerprint)
        elif previous[1] == fingerprint:
            duplicate_rows += 1
        else:
            conflicted.add(key)
    unique_rows = [
        row for key, (row, _fingerprint) in identities.items()
        if key not in conflicted
    ]

    timestamps: list[int] = []
    par_action: dict[str, int] = {}
    par_jour: dict[int, int] = {}
    aligned_adds = 0
    invalid_signal_timestamps = 0
    horloges_verifiees: set[str] = set()
    for row in unique_rows:
        signal_ms = row.get("signal_ts_ms")
        if type(signal_ms) is not int or signal_ms <= 0:
            invalid_signal_timestamps += 1
            continue
        coin = str(row.get("coin"))
        stamps = horloges.get(coin)
        if not stamps:
            continue
        if coin not in horloges_verifiees:
            precedent = 0
            for stamp in stamps:
                if type(stamp) is not int or stamp <= 0 or stamp < precedent:
                    raise ValueError("AVAILABILITY_CLOCK_INVALID_OR_UNSORTED")
                precedent = stamp
            horloges_verifiees.add(coin)
        index = bisect.bisect_right(stamps, signal_ms) - 1
        if index < 0 or signal_ms - stamps[index] > max_book_age_ms:
            continue
        action = str(row.get("action") or "").upper()
        timestamps.append(signal_ms)
        par_action[action] = par_action.get(action, 0) + 1
        par_jour[signal_ms // DAY_MS] = par_jour.get(signal_ms // DAY_MS, 0) + 1
        if action == "ADD":
            aligned_adds += 1
    denses = {day for day, count in par_jour.items() if count >= int(min_signals_per_day)}
    return {
        "timestamps": [ts for ts in timestamps if ts // DAY_MS in denses],
        "aligned_adds": aligned_adds,
        "summary": {
            "signals": raw_count,
            "availability_clock_missing_rows": availability_clock_missing_rows,
            "availability_clock_conflicting_rows": availability_clock_conflicting_rows,
            "invalid_signal_timestamps": invalid_signal_timestamps,
            "unique_signal_count": len(unique_rows),
            "duplicate_signal_rows": duplicate_rows,
            "identity_conflict_count": len(conflicted),
            "identity_unavailable_rows": identity_unavailable,
            "identity_basis": "NATIVE_ID_OR_EXACT_CANONICAL_CONTENT_SHA256",
            "evaluable_signals": len(timestamps),
            "evaluable_by_action": dict(sorted(par_action.items())),
            "evaluable_utc_days": len(denses),
            "sparse_utc_days_excluded_from_split": len(par_jour) - len(denses),
            "evaluable_signals_per_utc_day": {str(day): count for day, count in sorted(par_jour.items())},
            "min_signals_per_day": int(min_signals_per_day),
            "max_book_age_ms": int(max_book_age_ms),
            "rule": "CAUSAL_BOOK_AT_OR_BEFORE_SIGNAL_WITHIN_MAX_AGE_ON_DENSE_DAYS",
        },
    }


__all__ = [
    "MAX_BOOK_AGE_MS", "MIN_SIGNALS_PER_DAY", "AVAILABILITY_CLOCK_SCHEMA",
    "AvailabilityClocks", "evaluable_signals",
]
