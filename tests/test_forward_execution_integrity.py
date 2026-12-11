from __future__ import annotations

import json

import pytest

from tools import forward_portefeuille as FPF
from tools import moteur_execution_prod as MEP
from tools.portefeuille_global import PortefeuilleGlobal
from tools.portefeuille_paper import PortefeuillePaper


def _episode(**overrides):
    episode = {
        "episode_id": "episode-one",
        "coin": "HYPE",
        "ts_ms": 1_800_000_000_000,
        "latence_ms": 0.0,
        "bid": 99.0,
        "ask": 100.0,
        "asks": ((100.0, 1.0),),
        "fwd_bid": {1000: 101.0},
        "fwd_ask": {1000: 102.0},
    }
    episode.update(overrides)
    return episode


@pytest.mark.parametrize(
    "overrides",
    [
        {"fwd_bid": {1000: 105.0}, "fwd_ask": {1000: 102.0}, "fwd_mid": {1000: 104.0}},
        {"fwd_bid": {1000: -1.0}, "fwd_ask": {1000: 102.0}, "fwd_mid": {1000: 104.0}},
        {"fwd_bid": {1000: 101.0}, "fwd_ask": None, "fwd_mid": {1000: 104.0}},
    ],
)
def test_invalid_or_one_sided_future_book_is_not_replaced_by_mid(overrides):
    episode = _episode(**overrides)
    exit_price, source = MEP.prix_exit_executable(episode, sens=1, horizon_ms=1000)
    result = MEP.evaluer_episode(episode, sens=1, horizon_ms=1000)

    assert exit_price is None
    assert source == "INVALID_FWD_BOOK"
    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "INVALID_FWD_BOOK"
    assert result["net_bps"] is None


def test_taker_fill_under_minimum_is_rejected_with_available_depth_reported():
    result = MEP.evaluer_episode(
        _episode(asks=((100.0, 0.01),)),
        sens=1,
        horizon_ms=1000,
        notional_usd=100.0,
    )

    assert result["status"] == "NO_FILL"
    assert result["reason"] == "BELOW_MIN_FILL_RATIO"
    assert result["available_fill_frac"] == pytest.approx(0.01)
    assert result["available_notional_usd"] == pytest.approx(1.0)
    assert result["filled_notional_usd"] == 0.0
    assert result["filled_quantity"] == 0.0


def test_forward_portfolio_opens_only_the_verified_partial_quantity():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    episode = _episode(asks=((100.0, 0.9),))
    candidate = {
        "trial_id": "candidate-one",
        "coin": "HYPE",
        "regime": None,
        "direction": 1,
        "horizon_ms": 1000,
    }
    result = FPF.simuler(
        [candidate],
        [episode],
        filtrer=lambda corpus, coin=None, regime=None: corpus,
        evaluer=lambda ep, sens, horizon_ms, notional_usd=100.0: MEP.evaluer_episode(
            ep, sens=sens, horizon_ms=horizon_ms, notional_usd=notional_usd
        ),
        notional_par_trade=100.0,
        levier=1.0,
        portefeuille=portfolio,
        maintenant_ms=episode["ts_ms"],
    )

    assert result["n_signaux"] == 1
    assert result["n_ouverts"] == 1
    position = next(iter(portfolio.positions.values()))
    assert position["notional"] == pytest.approx(90.0)
    assert position["quantity"] == pytest.approx(0.9)
    assert position["entry_px"] == pytest.approx(100.0)
    assert portfolio.ledger[0]["quantity"] == pytest.approx(0.9)


def test_taker_without_entry_depth_is_unmeasurable():
    result = MEP.evaluer_episode(
        _episode().copy() | {"asks": ()},
        sens=1,
        horizon_ms=1000,
    )

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "ENTRY_DEPTH_MISSING"
    assert result["filled_notional_usd"] == 0.0


def test_positive_latency_cannot_reuse_event_time_entry_or_old_horizon_exit():
    episode = _episode(
        latence_ms=80.0,
        fwd_bid={1000: 101.0, 1080: 80.0},
        fwd_ask={1000: 102.0, 1080: 81.0},
    )

    result = MEP.evaluer_episode(episode, sens=1, horizon_ms=1000)

    assert result["entry_ts"] == episode["ts_ms"] + 80.0
    assert result["exit_ts"] == episode["ts_ms"] + 1080.0
    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "LATENCY_ALIGNED_OBSERVATIONS_MISSING"
    assert result.get("net_bps") is None
    assert result.get("promotable") is False


def test_missing_latency_is_not_assumed_to_be_zero():
    episode = _episode()
    episode.pop("latence_ms")

    result = MEP.evaluer_episode(episode, sens=1, horizon_ms=1000)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "LATENCY_UNKNOWN"
    assert result.get("net_bps") is None
    assert result["entry_ts"] is None and result["exit_ts"] is None


@pytest.mark.parametrize("latency", [-1.0, "not-a-number", True])
def test_invalid_latency_is_not_accepted_as_zero(latency):
    result = MEP.evaluer_episode(_episode(latence_ms=latency), sens=1, horizon_ms=1000)

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "LATENCY_INVALID"
    assert result.get("net_bps") is None
    assert result["entry_ts"] is None and result["exit_ts"] is None


def test_explicit_zero_latency_uses_event_and_horizon_snapshots():
    result = MEP.evaluer_episode(_episode(latence_ms=0.0), sens=1, horizon_ms=1000)

    assert result["status"] == "OK"
    assert result["entry_ts"] == 1_800_000_000_000
    assert result["exit_ts"] == 1_800_000_001_000
    assert result["exit_px"] == pytest.approx(101.0)


def test_forward_signal_after_as_of_time_waits_then_opens_at_boundary():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    candidate = {
        "trial_id": "candidate-future",
        "coin": "HYPE",
        "regime": None,
        "direction": 1,
        "horizon_ms": 10,
    }
    episode = {"coin": "HYPE", "ts_ms": 10}

    def evaluate(_episode, *, sens, horizon_ms, notional_usd):
        return {
            "status": "OK",
            "promotable": True,
            "exit_source": "FWD_BOOK",
            "entry_ts": 10,
            "exit_ts": 20,
            "entry_px": 100.0,
            "exit_px": 101.0,
            "filled_notional_usd": notional_usd,
            "filled_quantity": notional_usd / 100.0,
            "quantity_verified": True,
            "requested_notional_usd": notional_usd,
            "fees_bps": 0.0,
            "slippage_bps": 0.0,
            "impact_bps": 0.0,
            "funding_bps": 0.0,
            "latency_bps": 0.0,
        }

    kwargs = {
        "filtrer": lambda corpus, coin=None, regime=None: corpus,
        "evaluer": evaluate,
        "notional_par_trade": 100.0,
        "levier": 1.0,
        "portefeuille": portfolio,
    }
    before_boundary = FPF.simuler([candidate], [episode], maintenant_ms=5, **kwargs)

    assert before_boundary["n_ouverts"] == 0
    assert before_boundary["n_refuses"] == 0
    assert before_boundary["n_signaux_en_attente"] == 1
    assert portfolio.positions == {}

    at_boundary = FPF.simuler([candidate], [episode], maintenant_ms=10, **kwargs)

    assert at_boundary["n_ouverts"] == 1
    assert at_boundary["n_refuses"] == 0
    assert at_boundary["n_signaux_en_attente"] == 0
    assert len(portfolio.positions) == 1


def test_global_forward_candidate_keeps_each_episode_market_identity():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    episodes = [
        {"coin": "BTC", "ts_ms": 10, "price": 100.0},
        {"coin": "ETH", "ts_ms": 11, "price": 50.0},
    ]
    candidate = {
        "trial_id": "global-candidate",
        "coin": None,
        "regime": None,
        "direction": 1,
        "horizon_ms": 10,
    }

    def evaluate(episode, *, sens, horizon_ms, notional_usd):
        price = episode["price"]
        return {
            "status": "OK",
            "promotable": True,
            "exit_source": "FWD_BOOK",
            "entry_ts": episode["ts_ms"],
            "exit_ts": episode["ts_ms"] + horizon_ms,
            "entry_px": price,
            "exit_px": price + 1.0,
            "filled_notional_usd": notional_usd,
            "filled_quantity": notional_usd / price,
            "quantity_verified": True,
            "requested_notional_usd": notional_usd,
            "fees_bps": 0.0,
            "slippage_bps": 0.0,
            "impact_bps": 0.0,
            "funding_bps": 0.0,
            "latency_bps": 0.0,
        }

    result = FPF.simuler(
        [candidate],
        episodes,
        filtrer=lambda corpus, coin=None, regime=None: corpus,
        evaluer=evaluate,
        notional_par_trade=50.0,
        levier=1.0,
        portefeuille=portfolio,
        maintenant_ms=11,
    )

    assert result["n_ouverts"] == 2
    assert {position["coin"] for position in portfolio.positions.values()} == {"BTC", "ETH"}


def test_market_specific_candidate_rejects_mismatched_episode_coin():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    candidate = {
        "trial_id": "btc-only",
        "coin": "BTC",
        "regime": None,
        "direction": 1,
        "horizon_ms": 10,
    }
    episode = {"coin": "ETH", "ts_ms": 10, "price": 100.0}

    def evaluate(_episode, *, sens, horizon_ms, notional_usd):
        return {
            "status": "OK",
            "promotable": True,
            "exit_source": "FWD_BOOK",
            "entry_ts": 10,
            "exit_ts": 20,
            "entry_px": 100.0,
            "exit_px": 101.0,
            "filled_notional_usd": notional_usd,
            "filled_quantity": notional_usd / 100.0,
            "quantity_verified": True,
            "requested_notional_usd": notional_usd,
        }

    result = FPF.simuler(
        [candidate],
        [episode],
        filtrer=lambda corpus, coin=None, regime=None: corpus,
        evaluer=evaluate,
        notional_par_trade=100.0,
        levier=1.0,
        portefeuille=portfolio,
        maintenant_ms=10,
    )

    assert result["n_signaux"] == 0
    assert result["n_ouverts"] == 0
    assert portfolio.positions == {}


def test_forward_replay_does_not_reopen_closed_signal_after_portfolio_restart(tmp_path):
    candidate = {
        "trial_id": "candidate-replay-safe",
        "coin": "BTC",
        "regime": None,
        "direction": 1,
        "horizon_ms": 10,
    }
    episode = {"episode_id": "native-event-1", "coin": "BTC", "ts_ms": 10, "price": 100.0}

    def evaluate(ep, *, sens, horizon_ms, notional_usd):
        return {
            "status": "OK",
            "promotable": True,
            "exit_source": "FWD_BOOK",
            "entry_ts": ep["ts_ms"],
            "exit_ts": ep["ts_ms"] + horizon_ms,
            "entry_px": ep["price"],
            "exit_px": ep["price"] + 1.0,
            "filled_notional_usd": notional_usd,
            "filled_quantity": notional_usd / ep["price"],
            "quantity_verified": True,
            "requested_notional_usd": notional_usd,
            "fees_bps": 0.0,
            "slippage_bps": 0.0,
            "impact_bps": 0.0,
            "funding_bps": 0.0,
            "latency_bps": 0.0,
        }

    kwargs = {
        "filtrer": lambda corpus, coin=None, regime=None: corpus,
        "evaluer": evaluate,
        "notional_par_trade": 100.0,
        "levier": 1.0,
    }
    portfolio_dir = tmp_path / "portfolio"
    first = FPF.simuler(
        [candidate], [episode], portefeuille=PortefeuilleGlobal(
            portfolio_dir, capital_initial=100.0, levier=1.0, max_expo_coin_frac=1.0
        ), maintenant_ms=20, **kwargs
    )
    assert first["n_ouverts"] == 1
    ledger_path = portfolio_dir / "ledger.jsonl"
    events_after_first_run = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert [event["type"] for event in events_after_first_run] == ["OPEN", "CLOSE"]

    second = FPF.simuler(
        [candidate], [episode], portefeuille=PortefeuilleGlobal(
            portfolio_dir, capital_initial=100.0, levier=1.0, max_expo_coin_frac=1.0
        ), maintenant_ms=20, **kwargs
    )

    assert second["n_ouverts"] == 0
    assert second["n_signaux_dedoublonnes"] == 1
    events_after_replay = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert events_after_replay == events_after_first_run


def test_distinct_native_events_at_same_timestamp_have_distinct_admissions():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    episodes = [
        {"episode_id": "native-a", "coin": "BTC", "ts_ms": 10, "price": 100.0},
        {"episode_id": "native-b", "coin": "BTC", "ts_ms": 10, "price": 101.0},
    ]
    candidate = {
        "trial_id": "candidate-same-clock",
        "coin": "BTC",
        "regime": None,
        "direction": 1,
        "horizon_ms": 10,
    }

    def evaluate(ep, *, sens, horizon_ms, notional_usd):
        return {
            "status": "OK",
            "promotable": True,
            "exit_source": "FWD_BOOK",
            "entry_ts": ep["ts_ms"],
            "exit_ts": ep["ts_ms"] + horizon_ms,
            "entry_px": ep["price"],
            "exit_px": ep["price"] + 1.0,
            "filled_notional_usd": notional_usd,
            "filled_quantity": notional_usd / ep["price"],
            "quantity_verified": True,
            "requested_notional_usd": notional_usd,
                "fees_bps": 0.0,
                "slippage_bps": 0.0,
                "impact_bps": 0.0,
                "funding_bps": 0.0,
                "latency_bps": 0.0,
        }

    result = FPF.simuler(
        [candidate],
        episodes,
        filtrer=lambda corpus, coin=None, regime=None: corpus,
        evaluer=evaluate,
        notional_par_trade=40.0,
        levier=1.0,
        portefeuille=portfolio,
        maintenant_ms=10,
    )

    assert result["n_ouverts"] == 2
    assert len({event["signal_id"] for event in portfolio.ledger}) == 2
    assert len(portfolio.positions) == 2


def test_zero_candidate_budget_skips_filter_and_evaluation():
    calls = {"filter": 0, "evaluate": 0}

    def filter_corpus(corpus, coin=None, regime=None):
        calls["filter"] += 1
        return corpus

    def evaluate(*_args, **_kwargs):
        calls["evaluate"] += 1
        raise AssertionError("a disabled candidate must not evaluate episodes")

    signals = FPF._signaux(
        [{"trial_id": "disabled", "coin": "BTC", "regime": None, "direction": 1, "horizon_ms": 10}],
        [{"episode_id": "event", "coin": "BTC", "ts_ms": 1}],
        filtrer=filter_corpus,
        evaluer=evaluate,
        max_par_candidat=0,
    )

    assert signals == []
    assert calls == {"filter": 0, "evaluate": 0}


def test_negative_candidate_budget_is_rejected():
    with pytest.raises(ValueError, match="max_par_candidat"):
        FPF._signaux(
            [], [], filtrer=lambda corpus, coin=None, regime=None: corpus,
            evaluer=lambda *_args, **_kwargs: {}, max_par_candidat=-1,
        )
