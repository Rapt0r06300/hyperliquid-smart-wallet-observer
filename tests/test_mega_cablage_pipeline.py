"""[CABLAGE étage G] pipeline : orchestrateur par tick (admission→copie→netting/routing→risque→fill→ledger→PnL)."""

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.mega_cablage.pipeline import MegaCablage  # noqa: E402

TS = 1_700_000_000_000
BOOK = {"asks": [(60010.0, 5.0), (60020.0, 5.0)], "bids": [(59990.0, 5.0), (59980.0, 5.0)]}


def test_tick_simple_ouvre_et_reconcilie():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    ev = {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 0.5, "signe": 1,
          "ts_ms": TS, "vault": "A", "book": BOOK}
    tick = p.traiter_tick([ev], leader_equity_par_vault={"A": 100000.0})   # Copy-Vault sizing under $100
    assert tick["fills"][0]["execute"] is True and tick["fills"][0]["action"] == "OPEN"
    assert tick["pnl"]["reconcilie"] is True
    evidence = tick["fills"][0]["execution_evidence"]
    assert evidence["requested_notional"] > 0
    assert evidence["filled_notional"] > 0
    assert evidence["snapshot_id"] is None
    assert evidence["replay_safe"] is False


def test_trace_fill_lie_au_carnet_causal_sans_inventer_une_preuve():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    book = {**BOOK, "exchange_ts_ms": TS - 50, "received_ts_ms": TS - 25,
            "source": "fixture_bbo", "data_origin": "TEST_FIXTURE"}
    event = {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 0.5,
             "signe": 1, "ts_ms": TS, "vault": "A", "book": book}
    tick = p.traiter_tick([event], leader_equity_par_vault={"A": 100000.0})
    evidence = tick["fills"][0]["execution_evidence"]
    assert evidence["snapshot_id"]
    assert evidence["received_ts_ms"] == TS - 25
    assert evidence["book_source"] == "fixture_bbo"
    # Cost truth is absent in this fixture; a timestamped book alone cannot prove executable capacity.
    assert evidence["replay_safe"] is False


def test_evenement_carnet_croise_rejete_no_trade():
    p = MegaCablage()
    ev = {"coin": "BTC", "px": 60000.0, "sz": 0.5, "signe": 1, "ts_ms": TS, "vault": "A",
          "book": {"bids": [(60050.0, 2.0)], "asks": [(60000.0, 2.0)]}}   # croisé
    tick = p.traiter_tick([ev], leader_equity_par_vault={"A": 100000.0})
    assert any(str(r["raison"]).startswith("CARNET_") for r in tick["rejets"]) and tick["fills"] == []


def test_netting_deux_leaders_un_seul_candidat():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    evs = [
        {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 0.4, "signe": 1, "ts_ms": TS, "vault": "A", "book": BOOK},
        {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 0.4, "signe": 1, "ts_ms": TS, "vault": "B", "book": BOOK},
    ]
    tick = p.traiter_tick(evs, leader_equity_par_vault={"A": 100000.0, "B": 100000.0})
    assert tick["n_candidats"] == 1 and tick["fills"][0]["execute"] is True   # net 480 <= 500


def test_budget_global_refuse_le_second_actif_quand_100_usd_sont_mobilises():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    events = [
        {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 1.0, "signe": 1,
         "ts_ms": TS, "vault": "A", "book": BOOK},  # $60 notional
        {"coin": "ETH", "px": 10000.0, "mid": 10000.0, "sz": 6.0, "signe": 1,
         "ts_ms": TS, "vault": "B", "book": {"asks": [(10010.0, 2.0)], "bids": [(9990.0, 2.0)]}},
    ]
    tick = p.traiter_tick(events, leader_equity_par_vault={"A": 100000.0, "B": 100000.0})
    assert [fill["execute"] for fill in tick["fills"]] == [True, False]
    assert tick["fills"][1]["raison"] == "CAPITAL_PAPER_INSUFFISANT"
    assert tick["exposition_brute"] <= 100.0


def test_apres_perte_capital_restant_borne_les_nouvelles_positions():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    opening = {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 1.0, "signe": 1,
               "ts_ms": TS, "vault": "A", "book": BOOK}
    first = p.traiter_tick([opening], leader_equity_par_vault={"A": 100000.0})
    assert first["fills"][0]["execute"] is True
    second = {"coin": "ETH", "px": 10000.0, "mid": 10000.0, "sz": 5.0, "signe": 1,
              "ts_ms": TS + 1000, "vault": "B",
              "book": {"asks": [(10010.0, 2.0)], "bids": [(9990.0, 2.0)]}}
    tick = p.traiter_tick([second], leader_equity_par_vault={"B": 100000.0},
                          marks={"BTC": 50000.0, "ETH": 10000.0})
    assert tick["pnl"]["equity"] < 100.0
    assert tick["fills"][0]["execute"] is False
    assert tick["fills"][0]["raison"] == "CAPITAL_PAPER_INSUFFISANT"


def test_mark_externe_sans_timestamp_ne_modifie_pas_le_capital_paper():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    opening = {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 1.0, "signe": 1,
               "ts_ms": TS, "vault": "A", "book": BOOK}
    first = p.traiter_tick([opening], leader_equity_par_vault={"A": 100000.0})
    assert first["fills"][0]["execute"] is True
    btc = p.executeur.ledger.positions["BTC:LONG"]
    original_mark = btc.last_mark_price

    eth = {"coin": "ETH", "px": 10000.0, "mid": 10000.0, "sz": 1.0, "signe": 1,
           "ts_ms": TS + 1000, "vault": "B",
           "book": {"asks": [(10010.0, 2.0)], "bids": [(9990.0, 2.0)]}}
    p.traiter_tick([eth], leader_equity_par_vault={"B": 100000.0},
                   marks={"BTC": 30000.0})

    assert btc.last_mark_price == original_mark


def test_mark_externe_causal_avec_provenance_est_accepte():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    opening = {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 1.0, "signe": 1,
               "ts_ms": TS, "vault": "A", "book": BOOK}
    p.traiter_tick([opening], leader_equity_par_vault={"A": 100000.0})
    btc = p.executeur.ledger.positions["BTC:LONG"]

    eth = {"coin": "ETH", "px": 10000.0, "mid": 10000.0, "sz": 1.0, "signe": 1,
           "ts_ms": TS + 1000, "vault": "B",
           "book": {"asks": [(10010.0, 2.0)], "bids": [(9990.0, 2.0)]}}
    p.traiter_tick(
        [eth], leader_equity_par_vault={"B": 100000.0},
        marks={"BTC": {
            "price": 59000.0,
            "exchange_ts_ms": TS + 900,
            "received_ts_ms": TS + 950,
            "source": "recorded_bbo",
            "data_origin": "RECORDED_REAL",
        }},
    )

    assert btc.last_mark_price == 59000.0


def test_tick_mixant_des_timestamps_distincts_refuse_les_evenements_non_alignes():
    p = MegaCablage(notre_equity=100.0, notional_max=100.0)
    events = [
        {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 0.2, "signe": 1,
         "ts_ms": TS, "vault": "A", "book": BOOK},
        {"coin": "BTC", "px": 60000.0, "mid": 60000.0, "sz": 0.2, "signe": 1,
         "ts_ms": TS + 1, "vault": "B", "book": BOOK},
    ]
    tick = p.traiter_tick(events, leader_equity_par_vault={"A": 100000.0, "B": 100000.0})
    assert len(tick["rejets"]) == 1
    assert tick["rejets"][0]["raison"] == "TICK_TIMESTAMP_MISMATCH"
    assert len(tick["fills"]) <= 1
