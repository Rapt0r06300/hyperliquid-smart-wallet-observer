"""VALIDER UN CARNET AVANT DE L'ADMETTRE AU REPLAY, et refuser un carnet venu du futur.

POURQUOI CE MODULE EXISTE. Ces trois fonctions vivaient dans `copy_vault_book_loader.py`, que la
borne basse `depuis_ms` du 18/11/2026 a porté de 790 à 820 lignes — au-dessus du plafond de 800 que
`test_invariants_architecture.py` défend. Son message dit la bonne chose : « corriger le câblage au
lieu de relever le plafond ». Elles forment un ensemble cohérent et autonome, donc elles partent
ensemble ; le chargeur les réimporte et les réexporte sous leurs noms d'origine.

CE QU'ELLES GARANTISSENT, et qui n'est pas négociable :

* un carnet dont l'horodatage dépasse la coupure causale est **REJETÉ**, jamais corrigé ni décalé.
  C'est la frontière qui empêche de lire l'avenir pour décider du passé ;
* un carnet incomplet est **UNMEASURABLE**, pas « nul ». Les deux états ne se confondent pas : l'un
  dit « cette donnée dit non », l'autre « cette donnée ne dit rien » ;
* les cinq niveaux de chaque côté sont validés ensemble ou refusés ensemble (`L2_SIDE_MISSING`) :
  un carnet qui n'aurait qu'un côté donnerait un spread inventé.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from hl_observer.backtesting.copy_vault_epoch_parsing import _required_epoch_ms
from hl_observer.normalization.l2_book import validate_l2_book_sides


def _unique_json_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate field in book record")
    return value


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant in book record: {value}")


_BOOK_DECODER = json.JSONDecoder(
    object_pairs_hook=_unique_json_fields, parse_constant=_reject_json_constant,
)
_DECIMAL_BOOK_DECODER = json.JSONDecoder(
    parse_float=Decimal, object_pairs_hook=_unique_json_fields, parse_constant=_reject_json_constant,
)


def decode_book_json_object(line: bytes, *, decimal: bool = False) -> dict[str, Any]:
    """Decode one source line strictly; malformed records must remain visible as errors."""
    text = line.decode("utf-8")
    value = (_DECIMAL_BOOK_DECODER if decimal else _BOOK_DECODER).decode(text)
    if not isinstance(value, dict):
        raise ValueError("book record must be a JSON object")
    return value


def causal_l2_clock_valid(
    received_ms: int, exchange_ms: int, as_of_ms: int, *, ts_ms: int | None = None
) -> bool:
    """Check already parsed epoch clocks against the observation cutoff."""
    return (
        0 < exchange_ms <= received_ms <= as_of_ms
        and (ts_ms is None or 0 < ts_ms <= received_ms)
    )


def validated_recorded_levels(
    raw: dict[str, Any], *, bid: float, ask: float
) -> tuple[tuple[list[list[float]] | None, list[list[float]] | None] | None, str | None]:
    """Les cinq niveaux enregistrés, validés ensemble — ou refusés ensemble.

    Un carnet sans aucun niveau est accepté (il reste utilisable pour le meilleur prix), mais un
    carnet qui n'aurait QU'UN côté est refusé : son spread serait inventé.
    """
    has_bids, has_asks = "bids5" in raw, "asks5" in raw
    if not has_bids and not has_asks:
        return (None, None), None
    if has_bids != has_asks:
        return None, "L2_SIDE_MISSING"
    return validate_l2_book_sides(raw.get("bids5"), raw.get("asks5"), bid=bid, ask=ask)


def validate_complete_causal_l2(row: Mapping[str, Any], *, as_of_ms: object) -> dict[str, object]:
    """Validate a complete point-in-time L2 row before replay admission.

    Les trois états sont distincts et le restent : `UNMEASURABLE` quand la donnée ne dit rien
    (coupure invalide, carnet incomplet), `REJECTED` quand elle dit non (horodatage postérieur à la
    coupure, prix absurdes), `PROVEN` quand elle est admissible.
    """
    if type(as_of_ms) is not int or as_of_ms <= 0:
        return {"status": "UNMEASURABLE", "reason": "CUTOFF_INVALID"}
    try:
        ts = _required_epoch_ms(row.get("ts_ms"), "ts_ms")
        if ts > as_of_ms:
            return {"status": "REJECTED", "reason": "L2_NOT_CAUSAL"}
        received = _required_epoch_ms(row.get("received_at_ms"), "received_at_ms")
        exchange = _required_epoch_ms(row.get("exchange_ts_ms"), "exchange_ts_ms")
        if isinstance(row["bid"], bool) or isinstance(row["ask"], bool):
            return {"status": "REJECTED", "reason": "L2_BBO_INVALID"}
        bid, ask = float(row["bid"]), float(row["ask"])
        bids, asks = row["bids5"], row["asks5"]
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"status": "UNMEASURABLE", "reason": "L2_INCOMPLETE"}
    if (
        not causal_l2_clock_valid(received, exchange, as_of_ms, ts_ms=ts)
        or not all(math.isfinite(value) for value in (bid, ask))
        or bid <= 0.0
        or ask <= bid
    ):
        return {"status": "REJECTED", "reason": "L2_NOT_CAUSAL"}
    if row.get("causal_observation") is not True:
        return {"status": "UNMEASURABLE", "reason": "L2_OBSERVATION_UNPROVEN"}
    validated, reason = validate_l2_book_sides(bids, asks, bid=bid, ask=ask)
    if validated is None:
        return {"status": "REJECTED", "reason": reason or "L2_INVALID"}
    return {
        "status": "PROVEN", "reason": "OK", "ts_ms": ts, "received_at_ms": received,
        "exchange_ts_ms": exchange,
        "levels": len(validated[0]) + len(validated[1]),
    }


def future_book_access_receipt(
    row: Mapping[str, Any], *, as_of_ms: object,
) -> dict[str, object]:
    """Reject a book snapshot that was received after the replay cutoff.

    Le reçu porte `future_snapshot_never_admitted` : c'est la trace qu'un carnet postérieur à la
    coupure n'a pas pu entrer, et elle est publiée même quand le verdict est positif.
    """
    result = validate_complete_causal_l2(row, as_of_ms=as_of_ms)
    verdict = str(result["status"])
    return {
        **result,
        "verdict": verdict,
        "future_snapshot_never_admitted": (
            verdict != "PROVEN" or result.get("received_at_ms", 0) <= int(as_of_ms)
            if type(as_of_ms) is int
            else True
        ),
        "paper_read_only": True,
        "real_execution": False,
    }


__all__ = [
    "decode_book_json_object",
    "causal_l2_clock_valid",
    "validated_recorded_levels",
    "validate_complete_causal_l2",
    "future_book_access_receipt",
]
