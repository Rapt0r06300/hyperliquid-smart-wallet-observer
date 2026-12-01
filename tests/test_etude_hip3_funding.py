"""Etude HIP-3 : sens du gain, couts et absence de regard vers le futur, sur des donnees fabriquees."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import etude_hip3_funding as E  # noqa: E402


def _horaire(jours: int, f_a: float, f_b: float, prix_a=None, prix_b=None) -> pd.DataFrame:
    heures = np.arange(24 * 1000, 24 * (1000 + jours))
    lignes = []
    for s, f, prix in (("xyz:AAPL", f_a, prix_a), ("io:AAPL", f_b, prix_b)):
        for k, h in enumerate(heures):
            lignes.append({"symbol": s, "heure": int(h), "funding": f, "mark": 100.0 if prix is None else prix(k),
                           "index": 100.0, "n": 120})
    return pd.DataFrame(lignes)


def test_l_ecart_de_funding_est_encaisse_dans_le_bon_sens_et_les_couts_comptent():
    h = _horaire(40, 0.0001, 0.0, )                    # A paie 1 bp/heure de plus que B
    j = E.journal_paire(h, "xyz:AAPL", "io:AAPL")
    assert np.allclose(j["ecart"], 24 * 0.0001)
    pnl = E.simuler(j, longueur=3, seuil_bps=2.0, cout=0.001)
    actifs = pnl[pnl != 0]
    # vendre A (funding haut), acheter B : 0,5 $ par jambe -> 12 bps/jour ; l'entree coute 2 jambes x 10 bps x 0,5 = 10 bps
    assert abs(actifs.iloc[0] - (0.5 * 24e-4 - 0.5 * 2 * 0.001)) < 1e-12
    assert np.allclose(actifs.iloc[1:], 0.5 * 24e-4)
    inverse = E.simuler(E.journal_paire(_horaire(40, 0.0, 0.0001), "xyz:AAPL", "io:AAPL"), 3, 2.0, 0.001)
    assert np.allclose(inverse.sum(), pnl.sum())       # le sens s'inverse tout seul


def test_la_decision_n_utilise_que_le_passe():
    h = _horaire(30, 0.0, 0.0)
    j = E.journal_paire(h, "xyz:AAPL", "io:AAPL")
    j.loc[j.index[-1], "ecart"] = 1.0                  # enorme ecart le DERNIER jour seulement
    pnl = E.simuler(j, longueur=3, seuil_bps=0.5, cout=0.0)
    assert (pnl.iloc[:-1] == 0).all()                  # aucune position prise avant de connaitre cet ecart
    assert pnl.iloc[-1] == 0                           # ni le jour meme (decision a 00 h sur les jours precedents)


def test_un_ecart_de_prix_entre_les_jambes_est_compte():
    h = _horaire(20, 0.0001, 0.0, prix_a=lambda k: 100.0 + 0.01 * k, prix_b=lambda k: 100.0)
    j = E.journal_paire(h, "xyz:AAPL", "io:AAPL")
    pnl = E.simuler(j, longueur=3, seuil_bps=2.0, cout=0.0)
    assert (pnl[pnl != 0] < 0.5 * 24e-4).all()         # A monte alors qu'on est vendeur de A : le gain baisse
