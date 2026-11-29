"""Exécution passive : servie seulement si le prix traverse le niveau, sinon rattrapage au prix du marché."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import execution_passive as X  # noqa: E402


def _serie(prix):
    ts = np.arange(len(prix), dtype=np.int64) * 1000
    milieu = np.array(prix, dtype=float)
    return ts, milieu - 0.05, milieu + 0.05                       # écart de 0,10 autour de 100 : demi-écart 5 bps


def test_un_prix_qui_monte_ne_sert_pas_l_achat_passif_et_coute_le_rattrapage():
    ts, bid, ask = _serie(np.linspace(100.0, 101.0, 400))         # hausse régulière : l'achat passif n'est jamais servi
    s = X.simuler_passif(ts, bid, ask, pas_s=60, horizon_s=60)
    achats, ventes = slice(0, None, 2), slice(1, None, 2)
    assert not s["servi"][achats].any() and s["servi"][ventes].all()
    np.testing.assert_allclose(s["agressif"][achats], 5.0 + X.FRAIS_AGRESSIF_BPS, atol=0.1)
    assert (s["passif"][achats] > s["agressif"][achats] + 10).all()          # le prix a filé de ~15 bps
    np.testing.assert_allclose(s["passif"][ventes], -5.0 + X.FRAIS_PASSIF_BPS, atol=0.1)   # servi : on GAGNE le demi-écart


def test_un_prix_immobile_ne_sert_personne_et_le_passif_coute_alors_autant():
    ts, bid, ask = _serie(np.full(400, 100.0))
    s = X.simuler_passif(ts, bid, ask, pas_s=60, horizon_s=60)
    assert not s["servi"].any()                                   # règle prudente : toucher le niveau ne suffit pas
    np.testing.assert_allclose(s["passif"], s["agressif"])


def test_une_cotation_trop_ancienne_ecarte_la_decision():
    ts, bid, ask = _serie(np.full(400, 100.0))
    ts = ts.copy()
    ts[200:] += 10 * 60_000                                       # trou de dix minutes
    avec_trou = X.simuler_passif(ts, bid, ask, pas_s=60, horizon_s=60)["agressif"].size
    sans_trou = X.simuler_passif(_serie(np.full(400, 100.0))[0], bid, ask, pas_s=60, horizon_s=60)["agressif"].size
    assert 0 < avec_trou and avec_trou < sans_trou + 20 and avec_trou != sans_trou + 20
