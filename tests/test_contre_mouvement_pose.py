"""Contre-mouvement posé, file observée (13/12/2026) : la règle de décision, écrite avant toute mesure."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]


def _outil():
    spec = importlib.util.spec_from_file_location("contre_mouvement_pose", RACINE / "tools" / "contre_mouvement_pose.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _carnet(F, instants, milieux, ecart_pb=1.0):
    t = np.array(instants, dtype=np.int64)
    m = np.array(milieux, dtype=np.float64)
    demi = m * ecart_pb / 2e4
    bid = np.full((len(t), 5), np.nan)
    ask = np.full((len(t), 5), np.nan)
    bid[:, 0], ask[:, 0] = m - demi, m + demi
    taille = np.full((len(t), 5), np.nan)
    taille[:, 0] = 1_000.0
    return F.Carnet(t, bid, taille.copy(), ask, taille.copy())


def _transactions(F, instants, prix=100.0, taille=50.0):
    n = len(instants)
    return F.Transactions(np.array(instants, dtype=np.int64), np.full(n, prix), np.full(n, taille),
                          np.ones(n, dtype=np.int8))


def test_achat_apres_une_baisse_de_20_pb_puis_rien_pendant_la_tenue():
    o = _outil()
    F = o.F
    minute = 60_000
    instants = list(range(0, 60 * minute, 10_000))
    # 100 jusqu'à la minute 10, puis 99,7 (−30 pb) à partir de la minute 12 et jusqu'au bout.
    milieux = [100.0 if t < 10 * minute else 99.7 for t in instants]
    carnet = _carnet(F, instants, milieux)
    transactions = _transactions(F, instants)
    d = o.decisions_du_marche(carnet, transactions, 0, 60 * minute)
    assert d[0][:2] == (10 * minute, 1), d                # le carnet de 10:00 (≤ décision) montre la baisse : achat
    assert d[0][2] <= -20.0
    assert all(t >= d[0][0] + o.PROTOCOLE["tenue_s"] * 1000 for t, _, _ in d[1:]), "jamais pendant la tenue"


def test_ecart_trop_large_ou_marche_sans_echange_aucune_decision():
    o = _outil()
    F = o.F
    minute = 60_000
    instants = list(range(0, 30 * minute, 10_000))
    milieux = [100.0 if t < 10 * minute else 99.0 for t in instants]
    large = _carnet(F, instants, milieux, ecart_pb=5.0)          # au-delà des 3 pb de la loi
    assert o.decisions_du_marche(large, _transactions(F, instants), 0, 30 * minute) == []
    etroit = _carnet(F, instants, milieux)
    calme = _transactions(F, instants, taille=1.0)               # 100 USD par minute : sous les 1 000 USD de la loi
    assert o.decisions_du_marche(etroit, calme, 0, 30 * minute) == []


def test_vente_apres_une_hausse_et_le_protocole_reprend_la_loi():
    o = _outil()
    F = o.F
    minute = 60_000
    instants = list(range(0, 20 * minute, 10_000))
    milieux = [100.0 if t < 5 * minute else 100.25 for t in instants]
    d = o.decisions_du_marche(_carnet(F, instants, milieux), _transactions(F, instants), 0, 20 * minute)
    assert d and d[0][1] == -1 and d[0][2] >= 20.0
    p = o.PROTOCOLE
    assert (p["seuil_pb"], p["recul_min"], p["ecart_max_avant_pb"], p["dollars_min_par_minute"]) == (20.0, 5, 3.0, 1_000.0)
    assert (p["tenue_s"], p["attente_s"], p["latence_ms"], p["multiplicateur_max"]) == (1800, 60, 300, 0.25)
