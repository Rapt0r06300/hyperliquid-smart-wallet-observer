"""Flux d'ordres entre coins : corrélation de rang et écart entre cinquièmes, sans rien deviner."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import flux_ordres_facteur as X  # noqa: E402


def test_la_correlation_de_rang_et_l_ecart_retrouvent_un_lien_plante():
    rng = np.random.default_rng(6)
    s = rng.normal(0, 1, 50)
    ic, ecart = X.ic_et_ecart(s, 0.01 * s + rng.normal(0, 0.001, 50))
    assert ic > 0.9 and ecart > 0.015
    ic_nul, _ = X.ic_et_ecart(s, rng.normal(0, 1, 50))
    assert abs(ic_nul) < 0.4
    troue = s.copy()
    troue[:35] = np.nan
    assert np.isnan(X.ic_et_ecart(troue, s)[0])                      # moins de 20 coins lisibles : pas de chiffre
    assert np.isnan(X.ic_et_ecart(np.ones(50), s)[0])                # signal constant : pas de classement


def test_la_statistique_se_fait_par_jour():
    heures = np.arange(24 * 10)
    valeurs = np.where(heures // 24 < 5, 0.1, -0.1).astype(float)
    s = X._par_jour(valeurs, heures)
    assert s["jours"] == 10 and abs(s["moyenne"]) < 1e-12
    assert X._par_jour(valeurs[:10], heures[:10]) == {"heures": 10}
