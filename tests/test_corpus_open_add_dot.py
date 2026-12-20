from tools import corpus_open_add_dot as corpus


def test_keeps_both_first_actions_within_window():
    rows = [{"coin": "BTC", "signal_ts_ms": 100, "member_events": [{"action": a}]}
            for a in ("OPEN", "ADD", "CLOSE")]
    rows += [{"coin": "BTC", "signal_ts_ms": 200, "action": "OPEN"},
             {"coin": "BTC", "signal_ts_ms": True, "action": "OPEN"}]
    accepted, counts = corpus.select(rows, 100, 199)
    assert accepted == rows[:2]
    assert counts == {"OPEN": 1, "ADD": 1}


def test_missing_source_data_does_not_yield_corpus(tmp_path):
    p = tmp_path / "corpus.ndjson"
    try:
        corpus.write_result(p, [], {"OPEN": 0, "ADD": 0}, 100, 199)
    except ValueError:
        pass
    assert not p.exists()
