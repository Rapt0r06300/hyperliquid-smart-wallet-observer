"""Causalité du contexte funding, distincte des règlements historiques."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hl_observer.backtesting import copy_vault_decouverte as D
from hl_observer.backtesting.copy_vault_copiability_entrees import build_candle_panel

H = D.HEURE_MS
T = 20_000 * D.JOUR_MS


def _contexte(ts, recu, taux, **extra):
    return {"coin": "BTC", "ts_ms": ts, "received_at_ms": recu, "funding": taux,
            "source": "metaAndAssetCtxs", "read_only": True, "real_execution": False, **extra}


def _enrichir(contextes):
    panel = build_candle_panel([("BTC", T + k * H, 100.) for k in range(80)], interval_ms=H)
    decisions = pd.DataFrame({"unit": ["u", "u"], "coin": ["BTC", "BTC"], "signe": [1, -1],
                              "action": ["OPEN", "OPEN"], "t0": [T + 30 * H, T + 30 * H],
                              "notional": [5000., 5000.], "n_fills": [1, 1]})
    # Le règlement de l'heure précédant l'entrée est postérieur à la décision.
    funding = {("BTC", T // H + k): 0.0001 for k in range(80)}
    return D.enrichir(decisions, panel, bar_ms=H, funding=funding, demi_ecarts={"BTC": 1.},
                      config=D.DecouverteConfig(horizons_h=(4,)), contextes_funding=contextes)[0]


def test_funding_historique_ne_devient_pas_un_signal():
    out = _enrichir([])
    assert out["funding"].tolist() == ["inconnu", "inconnu"]
    assert out["funding_statut_pre_entree"].tolist() == ["observe", "observe"]
    assert np.isfinite(out["net_suivre_4h"]).all()


def test_funding_recu_avant_decision_et_non_avant_entree():
    disponibilite = T + 30 * H + D.DecouverteConfig().gap_ms + D.DecouverteConfig().retard_observation_ms
    avant = _contexte(disponibilite - 1000, disponibilite - 500, 0.0002)
    tardif = _contexte(disponibilite - 100, disponibilite + 1000, -0.0002)
    futur = _contexte(disponibilite + 100, disponibilite + 200, -0.0003)
    out = _enrichir([futur, tardif, avant])
    assert out["funding"].tolist() == ["paie", "recoit"]
    assert out["funding_taux_contexte"].tolist() == [0.0002, 0.0002]


def test_funding_sans_reception_perime_ou_contradictoire_est_inconnu():
    d = T + 30 * H + D.DecouverteConfig().gap_ms + D.DecouverteConfig().retard_observation_ms
    cas = [
        [_contexte(d - 1000, None, 0.1)],
        [_contexte(d - 1000, d - 2000, 0.1)],
        [_contexte(d - 3 * H, d - 3 * H, 0.1)],
        [_contexte(d - 1000, d - 500, 0.1, source="funding_history")],
        [_contexte(d - 1000, d - 500, 0.1), _contexte(d - 1000, d - 500, -0.1)],
        [_contexte(d - 1000, d - 500, float("nan"))],
    ]
    for contextes in cas:
        assert _enrichir(contextes)["funding"].tolist() == ["inconnu", "inconnu"]


def test_funding_neutre_observe_et_reception_retardee_ne_remplace_pas_un_evenement_plus_recent():
    d = T + 30 * H + D.DecouverteConfig().gap_ms + D.DecouverteConfig().retard_observation_ms
    out = _enrichir([_contexte(d - 3000, d - 2000, 0.0), _contexte(d - 5000, d - 1000, 0.1)])
    assert out["funding"].tolist() == ["neutre", "neutre"]


def test_contexte_funding_lacune_ne_contamine_que_sa_fenetre():
    from hl_observer.backtesting.copy_vault_decouverte_causal_features import _contexte_funding_asof

    contexte = _contexte(T - 1000, T - 500, 0.0002)
    coins = np.array(["BTC", "BTC"])
    decisions = np.array([T, T + 3 * H])
    contexte2 = _contexte(T + 3 * H - 1000, T + 3 * H - 500, -0.0001)
    taux, _, _ = _contexte_funding_asof([contexte, contexte2], coins, decisions, 2 * H, [(T - 200, T + 100)])
    assert np.isnan(taux[0]) and taux[1] == -0.0001
    taux, _, _ = _contexte_funding_asof([contexte, contexte2], coins, decisions, 2 * H, [(None, None)])
    assert np.isnan(taux).all()


def test_reception_a_la_meme_milliseconde_ne_prouve_pas_la_causalite():
    from hl_observer.backtesting.copy_vault_decouverte_causal_features import _contexte_funding_asof

    contexte = _contexte(T - 1000, T, 0.0002)
    taux, _, _ = _contexte_funding_asof([contexte], np.array(["BTC", "BTC"]), np.array([T, T + 1]), 2 * H)
    assert np.isnan(taux[0]) and taux[1] == 0.0002
