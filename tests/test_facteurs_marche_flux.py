"""Signaux des données nouvelles (liquidations, intérêt ouvert, prime) : agrégation exacte, rien après le verrou."""
from __future__ import annotations

import numpy as np

from hl_observer.backtesting import facteurs_marche as F
from hl_observer.backtesting import facteurs_marche_flux as X

J = F.JOUR_MS
JOURS = np.arange(100, 110, dtype=np.int64)
COINS = ("AAA", "BBB")


def test_les_liquidations_sont_sommees_par_jour_et_rien_ne_passe_le_verrou():
    evenements = [
        {"coin": "AAA", "ts_ms": 101 * J + 5, "side": "long", "notional_usd": 100.0},
        {"coin": "AAA", "ts_ms": 101 * J + 9, "side": "long", "notional_usd": 50.0},
        {"coin": "AAA", "ts_ms": 101 * J + 9, "side": "short", "notional_usd": 20.0},
        {"coin": "BBB", "ts_ms": 104 * J, "side": "short", "notional_usd": 7.0},
        {"coin": "BBB", "ts_ms": 106 * J, "side": "long", "notional_usd": 999.0},       # après le verrou (jour 105)
        {"coin": "ZZZ", "ts_ms": 101 * J, "side": "long", "notional_usd": 1.0},         # coin inconnu
        {"coin": "AAA", "ts_ms": 102 * J, "side": "long", "notional_usd": float("nan")},
        {"coin": "AAA", "ts_ms": 99 * J, "side": "long", "notional_usd": 5.0},          # avant le panel
    ]
    longs, courts = X.liquidations_par_jour(evenements, JOURS, COINS, dernier_jour=105)
    assert longs[1, 0] == 150.0 and courts[1, 0] == 20.0 and courts[4, 1] == 7.0
    assert longs.sum() == 150.0 and courts.sum() == 27.0


def test_le_contexte_garde_le_dernier_releve_du_jour_et_la_prime_moyenne():
    releves = [
        {"coin": "AAA", "ts_ms": 101 * J + 10, "oi": 5.0, "premium_bps": 2.0},
        {"coin": "AAA", "ts_ms": 101 * J + 90, "oi": 8.0, "premium_bps": 4.0},          # dernier relevé du jour
        {"coin": "AAA", "ts_ms": 101 * J + 50, "oi": 6.0, "premium_bps": 6.0},
        {"coin": "BBB", "ts_ms": 107 * J, "oi": 3.0, "premium_bps": 1.0},               # après le verrou
        {"coin": "BBB", "ts_ms": 103 * J, "open_interest": 40.0, "mark": 101.0, "oracle": 100.0},   # format externe
    ]
    oi, prime = X.contexte_par_jour(releves, JOURS, COINS, dernier_jour=105)
    assert oi[1, 0] == 8.0 and prime[1, 0] == 4.0
    assert oi[3, 1] == 40.0 and abs(prime[3, 1] - 100.0) < 1e-9          # prime recalculée : mark / oracle - 1
    assert np.isnan(oi[7, 1]) and np.isnan(prime[7, 1]) and np.isnan(oi[2, 0])           # absent = inconnu, jamais zéro


def test_les_signaux_nouveaux_ne_lisent_pas_le_futur():
    rng = np.random.default_rng(1)
    n_j, n_c = 120, 30
    close = 100.0 * np.cumprod(1.0 + rng.normal(0, 0.02, (n_j, n_c)), axis=0)
    panel = F.Panel(np.arange(200, 200 + n_j, dtype=np.int64), tuple(f"C{i:02d}" for i in range(n_c)), close,
                    np.full((n_j, n_c), 5e6), np.zeros((n_j, n_c)), {})
    longs, courts = rng.random((n_j, n_c)) * 1e4, rng.random((n_j, n_c)) * 1e4
    oi, prime = 1e3 * (1 + rng.random((n_j, n_c))), rng.normal(0, 3, (n_j, n_c))
    a = X.signaux_nouveaux(panel, longs, courts, oi, prime)
    futur = F.Panel(panel.jours, panel.coins, close.copy(), panel.volume_usd, panel.funding, {})
    futur.close[91:] *= 1.5
    l2, c2, o2, p2 = longs.copy(), courts.copy(), oi.copy(), prime.copy()
    for m in (l2, c2, o2, p2):
        m[91:] *= 2.0
    b = X.signaux_nouveaux(futur, l2, c2, o2, p2)
    for nom in X.SIGNAUX_NOUVEAUX:
        np.testing.assert_array_equal(a[nom][:91], b[nom][:91])
