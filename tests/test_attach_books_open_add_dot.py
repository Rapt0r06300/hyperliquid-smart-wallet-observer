from tools import attach_books_open_add_dot as join


def test_never_takes_future_quote():
    assert join.reference([98, 101], 100, 10) == 98
    assert join.reference([101], 100, 10) is None


def test_boundary_staleness():
    assert join.reference([95], 100, 5) == 95
    assert join.reference([94], 100, 5) is None


def test_exchange_time_is_not_a_fallback():
    assert join.observed({"exchange_ts_ms": 90, "ts_ms": 90}) is None
    assert join.observed({"received_at_ms": 100, "causal_observation": True}) == 100
    assert join.observed({"received_at_ms": True, "causal_observation": True}) is None
