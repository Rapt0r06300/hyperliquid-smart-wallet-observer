import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from candle_coverage_dot import plan
from candle_repair_dot import repair
sys.path.pop(0)
S = 60_000


def gap():
    return plan([], market="BTC", interval="1m", begin_ms=S, end_ms=3*S, as_of_ms=4*S)


def fake(payload):
    req = payload["req"]
    assert payload["type"] == "candleSnapshot"
    assert req == {"coin": "BTC", "interval": "1m", "startTime": S, "endTime": 3*S-1}
    return [dict(s="BTC", i="1m", t=t, T=t + S - 1, o="1", h="2", l="1", c="2", v="3")
            for t in (S, 2*S)]


def test_atomic_complement_and_second_write_refused(tmp_path):
    output = tmp_path / "c.json"
    result = repair(gap(), output, fetch=fake, clock_ms=lambda: 4*S)
    saved = output.read_bytes()
    assert result["bars_read_back"] == len(json.loads(saved)["rows"]) == 2
    with pytest.raises(FileExistsError):
        repair(gap(), output, fetch=lambda payload: pytest.fail("unexpected fetch"), clock_ms=lambda: 4*S)
    assert output.read_bytes() == saved
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("mutate", [
    lambda rows: rows[:1],
    lambda rows: rows + [rows[0]],
    lambda rows: [dict(rows[0], T=2*S-2), rows[1]],
    lambda rows: [dict(rows[0], v="-1"), rows[1]],
    lambda rows: [dict(rows[0], s="ETH"), rows[1]],
])
def test_bad_official_response_never_written(tmp_path, mutate):
    with pytest.raises(ValueError):
        repair(gap(), tmp_path / "c.json", fetch=lambda payload: mutate(fake(payload)), clock_ms=lambda: 4*S)
    assert not list(tmp_path.iterdir())


def test_scan_conflicts_and_unproven_scan_refused_before_fetch(tmp_path):
    for bad in (dict(gap(), input_scan_complete=False), dict(gap(), refusals={"CONFLICT": 1}),
                dict(gap(), repair_plan=[*gap()["repair_plan"], *gap()["repair_plan"]])):
        with pytest.raises(ValueError):
            repair(bad, tmp_path / "c.json", fetch=lambda payload: pytest.fail("unexpected fetch"),
                   clock_ms=lambda: 4*S)
