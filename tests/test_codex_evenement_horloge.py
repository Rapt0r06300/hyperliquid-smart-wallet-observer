"""Une réception antérieure au fill ne constitue pas une observation directe."""
import pandas as pd
import pytest

from hl_observer.backtesting import copy_vault_event_study as E


def _fill(time, obs, tid):
    return {"vault": "v", "coin": "BTC", "time": time, "obs": obs, "tid": tid, "oid": tid,
            "px": 100.0, "sz": 20.0, "signe": 1, "crossed": 1.0, "is_open": True,
            "notional": 2000.0, "post": True}


def test_reception_avant_exchange_ne_devient_pas_directe():
    observes = pd.DataFrame([_fill(1000, 900, 1), _fill(2000, 2010, 2)])
    reunis = E.assembler_fills(observes, observes.iloc[:0], assumed_lag_ms=120)
    assert not bool(reunis.loc[reunis.tid == 1, "post"].iloc[0])
    assert int(reunis.loc[reunis.tid == 1, "obs"].iloc[0]) == 1120
    assert bool(reunis.loc[reunis.tid == 2, "post"].iloc[0])


def test_evenement_direct_refuse_une_horloge_inversee():
    fills = pd.DataFrame([_fill(1000, 900, 1)])
    assert E.build_events(fills, {}).empty


@pytest.mark.parametrize("retard", [-1, True, 1.5])
def test_retard_suppose_invalide_refuse(retard):
    fills = pd.DataFrame([_fill(1000, 1010, 1)])
    with pytest.raises(ValueError, match="assumed_lag_ms"):
        E.assembler_fills(fills, fills.iloc[:0], assumed_lag_ms=retard)


def test_sortie_absente_interdit_verdict_de_portefeuille():
    from dataclasses import replace

    import numpy as np

    from hl_observer.backtesting.copy_vault_copiability_entrees import PricePanel

    t = 1_700_000_000_000 // 60_000 * 60_000
    panel = PricePanel(ts=np.array([t, t + 600_000, t + 4_200_000]),
                       px=np.array([[100.0], [101.0], [102.0]]), coins=("BTC",),
                       provenance="fixture", stale_ms=60_000)
    events = pd.DataFrame([
        {"unit": "a", "coin": "BTC", "signe": 1, "segment": "TAKER_OPEN", "obs": t, "post": True},
        {"unit": "b", "coin": "BTC", "signe": 1, "segment": "TAKER_OPEN", "obs": t + 600_000, "post": True},
    ])
    config = replace(E.EventStudyConfig(), reaction_ms=0, horizons_h=(1,), segments=("TAKER_OPEN",))
    table, rejets = E.event_returns(events, panel, {"BTC": 1.0}, horizon_h=1, bar_ms=60_000, config=config)
    assert len(table) == 1 and rejets["sortie_inconnue"] == 1
    assert E.simulate_capital(table, horizon_h=1, config=config)["status"] == "UNMEASURABLE"
    selection = E.walk_forward_selection(table, horizon_h=1, niveau=0.95, config=config)
    assert selection["compte_paper"]["reason"] == "SORTIES_INCONNUES_DANS_LE_CORPUS"
    rapport = E.etudier_evenements(events, 2, {"fixture": (panel, 60_000)}, {"BTC": 1.0}, config)
    assert all(v["status"] == "UNMEASURABLE" for v in rapport["verdicts"])


def test_meme_regle_pour_historique_des_leaders():
    assert E.observations_directes([999, 1000, 301000, 301001], [1000] * 4).tolist() == [False, True, True, False]
