"""Admission contract shared by the paper cohorts and their diagnostic."""
import json
from pathlib import Path
import tempfile

from hl_observer.experimental.table_paper import TABLE_MAX_AGE_MS, charger_table_paper, lire_table_paper

NOW = 1_800_000_000_000
LIVE = "copy_prelim_edge.json"
FROZEN = "copy_prelim_gele_v1.json"
ENTRY = {"edge_brut_bps": 11.0, "net_bps": 2.0, "horizon_ms": 900_000}


def _live(table):
    return {"source_prix": "candles_1m", "maj_ms": NOW - 100, "table": table}


def _write(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_only_absent_frozen_table_permits_live_fallback():
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        frozen, live = root / FROZEN, root / LIVE
        _write(live, _live({"ETH": ENTRY}))
        assert charger_table_paper((frozen, live), maintenant_ms=NOW) == {"ETH": ENTRY}
        payload = {"source_prix": "candles_1m", "source_maj_ms": NOW - 100,
                   "version": "v1", "gele_le_ms": NOW - 10, "table": {}}
        _write(frozen, payload)
        assert charger_table_paper((frozen, live), maintenant_ms=NOW) == {}
        frozen.write_text("[", encoding="utf-8")
        assert charger_table_paper((frozen, live), maintenant_ms=NOW) == {}
        _write(frozen, {**payload, "table": {"BTC": ENTRY}})
        assert charger_table_paper((frozen, live), maintenant_ms=NOW) == {"BTC": ENTRY}


def test_freezing_does_not_refresh_source_data():
    with tempfile.TemporaryDirectory() as path:
        frozen = Path(path) / FROZEN
        data = {"source_prix": "allmids", "version": "v1", "gele_le_ms": NOW,
                "table": {"BTC": ENTRY}}
        _write(frozen, data)
        assert lire_table_paper(frozen, maintenant_ms=NOW)[1] == "PROVENANCE_GEL_INCOMPLETE"
        _write(frozen, {**data, "source_maj_ms": NOW - TABLE_MAX_AGE_MS - 1})
        assert lire_table_paper(frozen, maintenant_ms=NOW)[1] == "PERIMEE"


def test_rejects_case_collision_duplicate_keys_and_invalid_values():
    with tempfile.TemporaryDirectory() as path:
        live = Path(path) / LIVE
        _write(live, _live({"kPEPE": ENTRY, "KPEPE": ENTRY}))
        assert lire_table_paper(live, maintenant_ms=NOW)[1] == "IDENTITES_AMBIGUES"
        live.write_text('{"table":{},"table":{}}', encoding="utf-8")
        assert lire_table_paper(live, maintenant_ms=NOW)[1] == "ILLISIBLE"
        for value in (True, "11", float("inf"), 10 ** 400):
            _write(live, _live({"BTC": {**ENTRY, "edge_brut_bps": value}}))
            assert lire_table_paper(live, maintenant_ms=NOW)[0] == {}
        _write(live, _live({"ETH": ENTRY}))
        assert lire_table_paper(live, maintenant_ms=NOW)[1] == "ADMIS"


def test_open_admission_and_diagnostic_share_the_rule():
    root = Path(__file__).resolve().parents[1]
    for name in ("cohortes.py", "exploratoire.py"):
        f = root / "src/hl_observer/experimental" / name
        assert "return charger_table_paper(" in f.read_text(encoding="utf-8") or (
            "t = charger_table_paper(" in f.read_text(encoding="utf-8")
        )
    diagnostic = (root / "tools/diagnostic_paper_direct.py").read_text(encoding="utf-8")
    assert "lire_table_paper(d / nom," in diagnostic
