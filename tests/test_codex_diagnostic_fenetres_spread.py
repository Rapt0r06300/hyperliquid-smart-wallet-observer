"""Tests du diagnostic des fenetres de spread."""
from tests.test_codex_etude_variation_spread import book
from tools import codex_diagnostic_fenetres_spread as diagnostic


def test_absent_perime_et_ambigu():
    index = diagnostic.etude.indexer([book(90_000), book(99_999)])
    assert diagnostic.observation(index, 89_999, "BTC") == {"statut": "ABSENT", "age_ms": None}
    assert diagnostic.observation(index, 94_000, "BTC") == {"statut": "PERIME", "age_ms": 4000}
    assert diagnostic.observation(index, 100_000, "BTC") == {"statut": "VALIDE", "age_ms": 1}
    index = diagnostic.etude.indexer([book(99_999), book(99_999)])
    assert diagnostic.observation(index, 100_000, "BTC")["statut"] == "AMBIGU"


def test_invalidite_et_quantiles():
    row = {**book(99_999), "causal_observation": False}
    assert diagnostic.observation(diagnostic.etude.indexer([row]), 100_000, "BTC")["statut"] == "INVALIDE"
    assert diagnostic.quantiles([])["p50_ms"] is None
    assert diagnostic.quantiles([1, 2, 3, 4, 5]) == {"n": 5, "p50_ms": 3, "p90_ms": 5, "max_ms": 5}


def test_age_mesure_au_signal():
    index = diagnostic.etude.indexer([book(97_499)])
    assert diagnostic.observation(index, 99_999, "BTC", instant_mesure=100_000) == {"statut": "PERIME", "age_ms": 2501}
