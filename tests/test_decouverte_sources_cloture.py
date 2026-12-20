"""Marqueur de cloture produit par les sources du moteur (30/11/2026, tache Labo 28).

Une decision (fills rapproches de moins de ``gap_ms``) n'est CLOSE qu'une fois prouve qu'aucun fill du leader n'est
arrive dans les ``gap_ms`` qui suivent son dernier fill. La preuve : un releve REST COMPLET du meme leader dont la
fenetre couvre [dernier fill, dernier fill + gap_ms]. La cloture est observee a la FIN de cette fenetre (instant du
releve), jamais avant. Sans releve couvrant : pas de cloture (la decision reste exploratoire, jamais une preuve).
"""
from __future__ import annotations

import numpy as np

from hl_observer.backtesting import copy_vault_decouverte as D
from hl_observer.backtesting import copy_vault_decouverte_sources as S

GAP = D.DecouverteConfig().gap_ms
V = "0xabc"
T = 1_796_000_000_000


def test_les_fenetres_viennent_des_seuls_releves_complets_et_sont_triees():
    lignes = [
        {"vault": "0xABC", "poll_window_start_ms": "100", "poll_window_end_ms": "900", "poll_pagination_complete": "True"},
        {"vault": "0xabc", "poll_window_start_ms": 100, "poll_window_end_ms": 900, "poll_pagination_complete": True},
        {"vault": "0xabc", "poll_window_start_ms": 50, "poll_window_end_ms": 400, "poll_pagination_complete": True},
        {"vault": "0xabc", "poll_window_start_ms": 10, "poll_window_end_ms": 5000, "poll_pagination_complete": False},
        {"vault": "0xabc", "poll_window_start_ms": 700, "poll_window_end_ms": 600, "poll_pagination_complete": True},
        {"vault": "0xabc", "time": 5},                                              # fill sans fenetre (WebSocket)
    ]
    f = S.fenetres_depuis_lignes(lignes)
    assert list(f) == ["0xabc"]
    debut, fin = f["0xabc"]
    assert fin.tolist() == [400, 900] and debut.tolist() == [50, 100]        # doublon fusionne, incomplete et absurde exclues


def test_la_cloture_est_la_fin_du_premier_releve_qui_couvre_la_fenetre_de_regroupement():
    debut = np.array([T - 60_000, T + 10_000, T - 1_000, T - 5_000], dtype=np.int64)
    fin = np.array([T + 100_000, T + GAP + 20_000, T + GAP + 50_000, T + GAP + 90_000], dtype=np.int64)
    ordre = np.argsort(fin, kind="stable")
    fenetres = {0: (debut[ordre], fin[ordre])}
    t_last = np.array([T, T, T + 10 * GAP], dtype=np.int64)
    unite = np.array([0, 1, 0], dtype=np.int64)
    c = S.clotures_observees(unite, t_last, fenetres, GAP)
    # 1re : la fenetre qui finit trop tot ne prouve rien ; celle qui commence APRES le dernier fill non plus ;
    # la premiere qui couvre tout [T, T + gap] est la 3e (fin T + gap + 50 s)
    assert c[0] == T + GAP + 50_000
    assert c[1] == -1                                                          # autre leader : aucun releve
    assert c[2] == -1                                                          # aucun releve apres : pas de cloture


def _colonnes(obs_delai_ms):
    t = np.array([T, T + 30_000], dtype=np.int64)
    return {"unit": np.zeros(2, dtype=np.int64), "tid": np.array([1, 2], dtype=np.int64), "t": t,
            "signe": np.ones(2, dtype=np.int64), "obs": t + obs_delai_ms, "coin": np.zeros(2, dtype=np.int64),
            "action": np.full(2, S.CODE_ACTION["OPEN"], dtype=np.int64), "usd": np.full(2, 5_000.0),
            "crossed": np.ones(2, dtype=np.int8)}


def test_une_decision_close_par_un_releve_devient_une_observation_directe():
    codes = S.Codes([V])
    codes.coin("BTC")
    t_last = T + 30_000
    fin = t_last + GAP + 40_000
    fenetres = {V: (np.array([T - 1_000], dtype=np.int64), np.array([fin], dtype=np.int64))}
    dec, _ = S.decisions_depuis_colonnes(_colonnes(2_000), codes, entree_suivi_ms={V: 1}, fenetres=fenetres)
    assert len(dec) == 1
    assert int(dec["aggregation_closed_at_ms"].iloc[0]) == fin
    assert int(dec["t_available"].iloc[0]) == fin                            # disponible a la cloture, pas avant
    assert bool(D.masque_observation_directe(dec)[0])


def test_sans_releve_couvrant_rien_ne_change_et_aucune_preuve_directe():
    codes = S.Codes([V])
    codes.coin("BTC")
    dec, _ = S.decisions_depuis_colonnes(_colonnes(2_000), codes, entree_suivi_ms={V: 1})
    assert int(dec["aggregation_closed_at_ms"].iloc[0]) == -1
    assert int(dec["t_available"].iloc[0]) == T + 30_000 + GAP + D.DecouverteConfig().retard_observation_ms
    assert not bool(D.masque_observation_directe(dec)[0])
    # un releve qui couvre mais des fills recus trop tard (sondage a 9 min) : close, mais pas « directe »
    fenetres = {V: (np.array([T - 1_000], dtype=np.int64), np.array([T + 30_000 + GAP + 40_000], dtype=np.int64))}
    dec, _ = S.decisions_depuis_colonnes(_colonnes(9 * 60_000), codes, entree_suivi_ms={V: 1}, fenetres=fenetres)
    assert not bool(D.masque_observation_directe(dec)[0])


def test_l_entree_simulee_attend_la_cloture_observee_plus_la_reaction():
    """Survie 30 : chaque decision simulee porte le delai reseau et de traitement (``reaction_ms``) APRES la cloture."""
    import pandas as pd

    from hl_observer.backtesting.copy_vault_copiability_entrees import build_candle_panel

    heure = D.HEURE_MS
    base = 20_000 * D.JOUR_MS
    t_last = base + heure + 30_000
    cloture = t_last + GAP + 50_000
    frame = pd.DataFrame({
        "unit": ["leader"], "coin": ["BTC"], "signe": [1], "action": ["OPEN"], "t0": [base + heure],
        "t_last": [t_last], "obs": [t_last + 2_000], "t_available": [cloture], "aggregation_closed_at_ms": [cloture],
        "observe_en_direct": [True], "notional": [1_500.0], "n_fills": [2], "entree_suivi": [-1],
    })
    panel = build_candle_panel([("BTC", base - 24 * heure + i * 60_000, 100.0) for i in range(40 * 60)], interval_ms=60_000)
    table, _ = D.enrichir(frame, panel, bar_ms=60_000, funding={}, demi_ecarts={},
                          config=D.DecouverteConfig(horizons_h=(4,), reaction_ms=60_000))
    assert int(table.iloc[0]["t_available"]) == cloture
    assert int(table.iloc[0]["entree"]) >= cloture + 60_000
    assert bool(D.masque_observation_directe(table)[0])

def test_fusion_refuse_une_fenetre_incomplete():
    import pytest

    with pytest.raises(ValueError):
        S.fusionner_fenetres([{V: (np.array([T, T + 1]), np.array([T + GAP]))}])
