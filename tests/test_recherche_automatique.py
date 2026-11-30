"""Recherche automatique : un signal planté est trouvé puis confirmé ; du bruit n'est presque jamais candidat."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import recherche_automatique as R  # noqa: E402


def _etats(planter: bool, graine: int):
    rng = np.random.default_rng(graine)
    coins, heures = 30, 24 * 15
    prime = rng.normal(0, 5, (heures, coins))
    retours = rng.normal(0, 0.01, (heures, coins))
    if planter:                                                      # la prime de l'heure t annonce les 4 heures suivantes
        for k in range(1, 5):
            retours[k:] += -0.0008 * prime[:-k] / 4
    mark = 100 * np.exp(np.cumsum(retours, axis=0))
    lignes = [(f"C{c}", h, mark[h, c], 1e6, 1e-5, prime[h, c], mark[h, c] * 0.999, mark[h, c] * 1.001, 1e7)
              for h in range(heures) for c in range(coins)]
    return pd.DataFrame(lignes, columns=["coin", "periode", "mark", "oi", "funding", "premium_bps", "impact_bid", "impact_ask", "vol24h"])


def test_signal_plante_trouve_et_bruit_rejete():
    r = R.procedure(_etats(True, 1))
    assert "s_prime" in r["candidats"] and r["signaux"]["s_prime"]["t_choix"] < -3
    bruit = R.procedure(_etats(False, 2))
    assert "s_prime" not in bruit["candidats"]
    assert R.procedure(_etats(False, 3).query("periode < 24 * 5"))["verdict"] == "TROP_COURT"
