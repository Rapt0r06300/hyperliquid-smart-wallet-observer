"""19/12/2026 — une image de qualité de flux trie chaque série UNE fois (au lieu de 8 tris de 512 valeurs).

Chaque événement reçu par une porte de qualité produit une image (``snapshot``) : la fenêtre des latences était triée
4 fois, celles des gigues et des trous 2 fois chacune. Mesuré dans le BBO vivant : ~4 % de son calcul dans ces tris.
Mêmes chiffres qu'avant : chaque centile est comparé à l'ancien calcul (``_percentile`` sur la série) et le score à
l'ancien ``_score`` (gardé mot pour mot ci-dessous).
"""
from __future__ import annotations

import random

import pytest

from hl_observer.realtime import feed_quality as fq
from hl_observer.realtime import feed_quality_primitives as prim
from hl_observer.realtime.feed_quality import FeedMode, FeedQualityConfig, FeedQualityGate
from hl_observer.realtime.feed_quality_primitives import _percentile


def _ancien_score(gate: FeedQualityGate) -> float:
    self = gate
    denominator = max(1, self.total_events)
    score = 100.0
    score -= 30.0 * self.stale_events / denominator
    score -= 12.0 * self.duplicates / denominator
    score -= 22.0 * self.gaps / denominator
    score -= 22.0 * self.non_monotonic / denominator
    score -= 20.0 * (self.invalid_bbo + self.crossed_books) / denominator
    score -= 18.0 * self.outliers / denominator
    latency_p95 = _percentile(tuple(self._latencies), 0.95)
    if latency_p95 is not None and self.config.max_latency_ms > 0:
        score -= min(12.0, 12.0 * latency_p95 / self.config.max_latency_ms)
    jitter_p95 = _percentile(tuple(self._jitters), 0.95)
    if jitter_p95 is not None and self.config.max_jitter_ms > 0:
        score -= min(10.0, 10.0 * jitter_p95 / self.config.max_jitter_ms)
    score -= min(8.0, self.reconnects * 0.5)
    if not self._synchronized:
        score -= 25.0
    if self._unresolved_gap:
        score -= 15.0
    return round(max(0.0, min(100.0, score)), 3)


def _porte(graine: int) -> tuple[FeedQualityGate, int]:
    alea = random.Random(graine)
    gate = FeedQualityGate(
        source_id="hyperliquid_mainnet_readonly", channel="l2Book", instrument="BTC",
        mode=FeedMode.FULL_SNAPSHOT,
        config=FeedQualityConfig(max_age_ms=500, heartbeat_max_age_ms=1_000, max_gap_ms=300, max_latency_ms=500,
                                 max_jitter_ms=500, min_coherent_events=2, min_score=70, sample_window=64),
    )
    t = 1_000
    for _ in range(alea.randint(0, 300)):
        t += alea.choice([1, 5, 20, 100, 400, 2_500])
        gate.mark_heartbeat(received_ts_ms=t + 3)
        gate.ingest_book_snapshot(
            bids=[{"px": str(100 + alea.random()), "sz": "2"}], asks=[{"px": str(101 + alea.random()), "sz": "3"}],
            exchange_ts_ms=t, received_ts_ms=t + alea.randint(0, 900), event_id=f"e{alea.randint(0, 10 ** 6)}",
        )
    return gate, t + 10


@pytest.mark.parametrize("graine", range(25))
def test_l_image_rend_les_memes_centiles_et_le_meme_score_qu_avant(graine: int) -> None:
    gate, maintenant = _porte(graine)
    image = gate.snapshot(now_ms=maintenant)
    assert image.latency_p50_ms == _percentile(tuple(gate._latencies), 0.50)
    assert image.latency_p95_ms == _percentile(tuple(gate._latencies), 0.95)
    assert image.latency_p99_ms == _percentile(tuple(gate._latencies), 0.99)
    assert image.jitter_p95_ms == _percentile(tuple(gate._jitters), 0.95)
    assert image.gap_p50_ms == _percentile(tuple(gate._gap_durations), 0.50)
    assert image.gap_p95_ms == _percentile(tuple(gate._gap_durations), 0.95)
    assert image.feed_quality_score == _ancien_score(gate)
    assert gate._score() == _ancien_score(gate)


def test_une_image_trie_chaque_serie_une_seule_fois(monkeypatch: pytest.MonkeyPatch) -> None:
    gate, maintenant = _porte(3)
    assert len(gate._latencies) > 1 and len(gate._jitters) > 1 and len(gate._gap_durations) > 1
    tris = []

    def sorted_compte(*args, **kwargs):  # noqa: ANN002, ANN003
        tris.append(1)
        return sorted(*args, **kwargs)

    monkeypatch.setattr(prim, "sorted", sorted_compte, raising=False)
    monkeypatch.setattr(fq, "sorted", sorted_compte, raising=False)
    gate.snapshot(now_ms=maintenant)
    assert len(tris) == 3


def test_le_centile_d_une_serie_vide_ou_d_un_seul_point_ne_change_pas() -> None:
    assert _percentile((), 0.5) is None
    assert _percentile((7,), 0.95) == 7.0
    assert _percentile([3, 1, 2], 0.5) == 2.0
    assert _percentile([1, 2], 0.25) == 1.25
