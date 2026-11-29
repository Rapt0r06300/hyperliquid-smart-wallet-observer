"""HyperLab PAPER reste dans le contrat 100 USD et la famille Copy-Vault seule."""
import pytest

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD
from hl_observer.hyperlab.moteur_paper_unique import MoteurPaper, PaperIntent
from hl_observer.hyperlab.strategies import CopyVault, CrossVenue, LeadLag


def test_fill_frais_et_ledger():
    m = MoteurPaper()
    r = m.soumettre(PaperIntent("copy_vault", "bybit", "BTCUSDT", "buy", 80.0, 60000.0, 1.0),
                    cout_bps=5.0, slippage_bps=2.0)
    assert r["accepte"] and len(m.fills) == 1
    assert abs(m.frais_cumules - 80.0 * 5 / 1e4) < 1e-9
    assert abs(m.slippage_cumule - 80.0 * 2 / 1e4) < 1e-9
    assert r["fill"]["prix_exec"] > 60000.0   # buy -> slippage positif


def test_contrat_capital_et_exposition_100_usd():
    assert MAX_GROSS_EXPOSURE_USD == 100.0
    for capital in (50.0, 1000.0):
        with pytest.raises(ValueError, match="100.00 USD"):
            MoteurPaper(capital)
    with pytest.raises(ValueError, match="notionnel PAPER"):
        PaperIntent("copy_vault", "v", "S", "buy", 100.01, 100.0, 1.0)
    m = MoteurPaper()
    assert m.soumettre(PaperIntent("copy_vault", "v", "S", "buy", 40.0, 100.0, 1.0))["accepte"]
    assert m.soumettre(PaperIntent("copy_vault", "v", "T", "buy", 40.0, 100.0, 1.0))["accepte"]
    refused = m.soumettre(PaperIntent("copy_vault", "v", "U", "buy", 20.1, 100.0, 1.0))
    assert refused["accepte"] is False and refused["raison"] == "CAPITAL_PAPER_INSUFFISANT"
    assert m.exposition_brute() <= MAX_GROSS_EXPOSURE_USD


def test_copyvault_miroir():
    intents = CopyVault().generer_intents(
        {"venue": "bybit", "symbole": "BTCUSDT", "side": "sell", "prix_ref": 60000.0, "poids": 0.5},
        notionnel_usd=200.0, ts=1.0)
    assert len(intents) == 1 and intents[0].side == "sell" and intents[0].notionnel_usd == 100.0


def test_leadlag_refuse_par_le_scope_canonique_avant_calcul():
    prev = {"bid": 100, "bid_sz": 5, "ask": 101, "ask_sz": 5}
    cur = {"bid": 100, "bid_sz": 9, "ask": 101, "ask_sz": 5}   # pression bid en hausse -> buy
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        LeadLag().generer_intents(prev, cur, venue="bybit", symbole="BTCUSDT",
                                  notionnel_usd=100.0, ts=1.0)


def test_crossvenue_refuse_par_le_scope_canonique_avant_calcul():
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        CrossVenue().generer_intents(60000.0, 60100.0, venue_a="bybit", venue_b="okx",
                                     symbole="BTCUSDT", notionnel_usd=100.0, ts=1.0)


@pytest.mark.parametrize("family", ["lead_lag", "cross_venue", "carry"])
def test_intent_refuse_familles_hors_scope(family):
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        PaperIntent(family, "bybit", "BTCUSDT", "buy", 1.0, 100.0, 1.0)


def test_mark_absent_ne_produit_pas_une_equity_faussement_mesuree():
    m = MoteurPaper()
    assert m.soumettre(PaperIntent("copy_vault", "bybit", "BTCUSDT", "buy", 10.0, 100.0, 1.0))["accepte"]
    equity = m.equity({})
    assert equity["status"] == "UNMEASURABLE"
    assert equity["equity"] is None and equity["non_realise"] is None


def test_position_opposee_refusee_car_les_clotures_ne_sont_pas_modelisees():
    m = MoteurPaper()
    assert m.soumettre(PaperIntent("copy_vault", "v", "S", "buy", 10.0, 100.0, 1.0))["accepte"]
    r = m.soumettre(PaperIntent("copy_vault", "v", "S", "sell", 10.0, 101.0, 2.0))
    assert r["accepte"] is False and r["raison"] == "CLOTURE_NON_MODELISEE"
