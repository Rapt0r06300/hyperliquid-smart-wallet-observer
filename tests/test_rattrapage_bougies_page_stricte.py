import json
import copy
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import backfill_candles_vaults as backfill
import rattrapage_trous as rattrapage
import candle_coverage_dot as coverage
from hl_observer.datasets.coffre_certifie import PASS, QUARANTAINE, REPARE, certifier_candle

HOUR = 3_600_000


def candle(**changes):
    return dict({"s": "BTC", "i": "1h", "t": HOUR, "T": 2 * HOUR - 1,
                 "o": "10", "h": "12", "l": "9", "c": "11", "v": "2"}, **changes)


def task():
    return {"famille": "candle", "coin": "BTC", "intervalle": "1h",
            "debut_ms": HOUR, "fin_ms": 2 * HOUR - 1}


@pytest.mark.parametrize("page", [
    [candle(s="ETH")], [candle(i="4h")], [candle(T=2 * HOUR)],
    [candle(v=None)], [candle(v="NaN")], [candle(v="-1")],
    [candle(v="1e999")], [candle(v="1e-999")],
    [candle(o="NaN", open="10")],
    [candle(h="8")], [candle(), candle()],
    [{k: v for k, v in candle().items() if k != "v"}],
    [candle(t=True)], [candle(t=HOUR + 1)],
])
def test_invalid_native_page_never_published(tmp_path, monkeypatch, page):
    monkeypatch.setattr(backfill, "_post_candles", lambda *args: page)
    assert rattrapage.reboucher_bougies(task(), tmp_path, now_ms=3 * HOUR) == ("ECHEC", 0)
    assert not (tmp_path / rattrapage.SORTIES_BOUGIES["1h"]).exists()


def test_valid_page_records_actual_retrieval_and_historical_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "_post_candles", lambda *args: [candle()])
    monkeypatch.setattr(rattrapage.time, "time_ns", lambda: 5 * HOUR * 1_000_000)
    assert rattrapage.reboucher_bougies(task(), tmp_path, now_ms=3 * HOUR) == ("COMBLE", 1)
    row = json.loads((tmp_path / rattrapage.SORTIES_BOUGIES["1h"]).read_text(encoding="utf-8"))
    assert "recv_ms" not in row
    assert row["fetched_at_ms"] == 5 * HOUR
    assert row["data_origin"] == "EXTERNAL_HISTORICAL"
    assert row["causal_observation"] is row["causal_forward_eligible"] is False
    assert row["source_native"] == candle()
    assert row["source_native_sha256"] == coverage.empreinte_native(candle())
    report = coverage.plan([json.dumps(row)], market="BTC", interval="1h",
                           begin_ms=HOUR, end_ms=2 * HOUR, as_of_ms=5 * HOUR)
    assert report["coverage_verified"]

    for field in ("source_native", "source_native_sha256", "data_origin", "c"):
        changed = copy.deepcopy(row)
        changed[field] = {"t": HOUR} if field == "source_native" else "altered"
        report = coverage.plan([json.dumps(changed)], market="BTC", interval="1h",
                               begin_ms=HOUR, end_ms=2 * HOUR, as_of_ms=5 * HOUR)
        assert not report["coverage_verified"], field


def test_unclosed_or_incomplete_page_is_not_repaired(tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "_post_candles", lambda *args: [candle()])
    assert rattrapage._tirer_bougies_verifiees("BTC", "1h", HOUR, HOUR,
                                              now_ms=2 * HOUR - 1)[2] == "ECHEC"
    monkeypatch.setattr(backfill, "_post_candles", lambda *args: [])
    assert rattrapage.reboucher_bougies(task(), tmp_path, now_ms=3 * HOUR) == ("PARTIEL_SOURCE", 0)


def test_native_proof_is_checked_again_by_certificateur(tmp_path, monkeypatch):
    native = candle(o="10.12345678901234567", v="2.12345678901234567")
    monkeypatch.setattr(backfill, "_post_candles", lambda *args: [native])
    monkeypatch.setattr(rattrapage.time, "time_ns", lambda: 5 * HOUR * 1_000_000)
    assert rattrapage.reboucher_bougies(task(), tmp_path, now_ms=3 * HOUR) == ("COMBLE", 1)
    row = json.loads((tmp_path / rattrapage.SORTIES_BOUGIES["1h"]).read_text(encoding="utf-8"))
    assert coverage.plan([json.dumps(row)], market="BTC", interval="1h", begin_ms=HOUR,
                         end_ms=2 * HOUR, as_of_ms=5 * HOUR)["coverage_verified"]
    assert certifier_candle(row, source="test", now_ms=5 * HOUR)[1] in (PASS, REPARE)
    for field, value in (("source_native_sha256", "0" * 64), ("source_native_endpoint", "elsewhere"),
                         ("causal_observation", True), ("fetched_at_ms", HOUR), ("recv_ms", 5 * HOUR),
                         ("interval", []), ("v", 99)):
        altered = copy.deepcopy(row)
        altered[field] = value
        assert certifier_candle(altered, source="test", now_ms=5 * HOUR)[1] == QUARANTAINE, field
    altered = copy.deepcopy(row)
    altered["source_native"]["s"] = "ETH"
    altered["source_native_sha256"] = coverage.empreinte_native(altered["source_native"])
    assert certifier_candle(altered, source="test", now_ms=5 * HOUR)[1] == QUARANTAINE
