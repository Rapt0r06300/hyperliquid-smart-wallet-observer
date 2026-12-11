from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import scellement_parallele as parallel  # noqa: E402


class _Future:
    def __init__(self, value: Any) -> None:
        self._value = value

    def result(self) -> Any:
        return self._value


class _Pool:
    _max_workers = 2

    def __init__(self) -> None:
        self.batches: list[list[str]] = []

    def submit(self, function: Any, argument: tuple[Any, ...]) -> _Future:
        self.batches.append(list(argument[-1]))
        return _Future(function(argument))


def _arguments(rows: list[str]) -> tuple[str, str, int, bool, str, list[str]]:
    return "fills_forward", "test", 1, False, "fixture", rows


def test_utf8_bytes_bound_batches_without_changing_order_or_content(monkeypatch) -> None:
    pool = _Pool()
    monkeypatch.setattr(parallel, "preparer", lambda argument: [("row", line) for line in argument[-1]])

    result = list(parallel.evenements(
        pool, ["é", "a"], famille="fills_forward", source_tag="test", now_ms=1,
        rattrapage=False, nom_source="fixture", lot=10, lot_octets=2, en_vol=4,
    ))

    assert pool.batches == [["é"], ["a"]]
    assert result == [("row", "é"), ("row", "a")]
    assert all(sum(len(line.encode("utf-8")) for line in batch) <= 2 for batch in pool.batches)


def test_ligne_plus_grande_que_budget_est_traitee_en_ordre_hors_pool(monkeypatch) -> None:
    pool = _Pool()
    prepared: list[list[str]] = []

    def prepare(argument: tuple[Any, ...]) -> list[tuple[str, str]]:
        lines = list(argument[-1])
        prepared.append(lines)
        return [("row", line) for line in lines]

    monkeypatch.setattr(parallel, "preparer", prepare)
    oversized = "é" * 3

    result = list(parallel.evenements(
        pool, ["a", oversized, "b"], famille="fills_forward", source_tag="test", now_ms=1,
        rattrapage=False, nom_source="fixture", lot=10, lot_octets=3, en_vol=4,
    ))

    assert pool.batches == [["a"], ["b"]]
    assert prepared == [["a"], [oversized], ["b"]]
    assert result == [("row", "a"), ("row", oversized), ("row", "b")]

