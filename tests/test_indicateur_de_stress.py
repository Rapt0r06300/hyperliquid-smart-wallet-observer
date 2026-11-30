"""Indicateur de stress : écarts relatifs à l'habitude de chaque coin ; on regarde l'heure SUIVANTE seulement."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import indicateur_de_stress as S  # noqa: E402


def _carnet(heures: int, stress_heures: set[int], coins: int = 25):
    rng = np.random.default_rng(0)
    lignes = []
    for h in range(heures):
        large = h in stress_heures
        agite = (h - 1) in stress_heures                                    # l'heure APRÈS un stress est agitée
        for c in range(coins):
            prix = 100.0 * (1 + np.cumsum(rng.normal(0, 0.004 if agite else 0.0005, 60)))
            for k in range(60):
                lignes.append((f"C{c}", h * 60 + k, prix[k] - 0.01, prix[k] + 0.01, (4.0 if large else 2.0) * (1 + 0.1 * c)))
    return pd.DataFrame(lignes, columns=["coin", "minute", "bid_fin", "ask_fin", "ecart_bps"])


def test_le_stress_est_relatif_et_annonce_l_heure_suivante():
    stress = {h for h in range(0, 24 * 8, 10)}
    h = S.stress_et_agitation(_carnet(24 * 8, stress))
    assert h.loc[h["heure"] == 10, "stress"].iloc[0] > 1.8 and h.loc[h["heure"] == 11, "stress"].iloc[0] < 1.2
    r = S.comparer(h)
    assert r["stress"]["ecart_moyen_bps"] > 0 and r["stress"]["agitation_suivante_si_haut_bps"] > r["stress"]["agitation_suivante_sinon_bps"]


def test_le_chargement_fichier_par_fichier_donne_le_meme_stress():
    stress = {h for h in range(0, 24 * 4, 10)}
    c = _carnet(24 * 4, stress)
    direct = S.stress_et_agitation(c)
    a = c.assign(heure=c["minute"] // 60, milieu=(c["bid_fin"] + c["ask_fin"]) / 2).sort_values("minute")
    agr = a.groupby(["coin", "heure"]).agg(ecart=("ecart_bps", "mean"), debut=("milieu", "first"), fin=("milieu", "last"),
                                           debut_min=("minute", "min"), fin_min=("minute", "max"), n=("milieu", "size")).reset_index()
    leger = S.stress_depuis_les_heures(agr)
    assert np.allclose(leger["agitation"].to_numpy(), direct["agitation"].to_numpy())
    assert np.corrcoef(leger["stress"].to_numpy(), direct["stress"].to_numpy())[0, 1] > 0.99
