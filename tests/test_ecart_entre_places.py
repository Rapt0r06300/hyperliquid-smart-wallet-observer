"""Écart entre places : la prime habituelle est retirée, la suite se compte dans le sens qui referme l'écart."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import ecart_entre_places as X  # noqa: E402


def test_une_place_en_retard_d_une_minute_referme_son_ecart():
    rng = np.random.default_rng(12)
    n = 600
    binance = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.0005, n)))
    hl = np.concatenate([[binance[0]], binance[:-1]]) * 1.0003             # Hyperliquid suit avec une minute de retard, prime fixe de 3 bps
    r = X.ecart_et_suite(np.arange(n), hl, binance)
    assert abs(np.nanmedian(r["ecart_anormal"])) < 1.0                      # la prime fixe est retirée
    gros = np.abs(r["ecart_anormal"]) >= 3.0
    assert np.nanmean(r["suite_1"][gros]) > 2.0                             # l'écart se referme à la minute suivante
    assert np.isnan(r["ecart_anormal"][:30]).all()                          # pas de médiane sans passé


def test_un_trou_de_minutes_rend_la_suite_inconnue_et_deux_places_identiques_ne_montrent_rien():
    n = 200
    minutes = np.arange(n)
    minutes[100:] += 30                                                     # trou de trente minutes
    prix = 100.0 + np.sin(np.arange(n) / 7.0)
    r = X.ecart_et_suite(minutes, prix, prix)
    assert np.isnan(r["suite_5"][96:100]).all() and np.isfinite(r["suite_5"][60:90]).all()
    assert np.nanmax(np.abs(r["ecart_anormal"])) == 0.0
