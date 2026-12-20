"""Le pont TÉLÉCHARGEMENTS -> LABO : fills SQD + heure de réception OBSERVÉE (CryptoHFTData), carnets CryptoHFTData.

Règles testées (14/12/2026, « on ne doit pas dégrader les résultats », « on invente pas on rattrape ») :
* un fill n'entre que si un collecteur en direct a VU son trade (même tid, même coin, même instant) ;
* l'heure de réception = celle de ce collecteur + une marge mesurée, jamais avant l'événement ;
* un carnet reconstruit a la forme exacte d'un carnet du coffre ; un trou du flux ouvre une nouvelle époque ;
* rien n'est inventé : un niveau invalide, un carnet croisé ou trop vieux est écarté et COMPTÉ.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL
from hl_observer.collection.forward_poll_fills import is_causal_replay_source, is_local_forward_source

NS = 1_000_000
T0 = 1_795_608_000_000  # 25/11/2026 12:00 UTC


def _fill(**kw):
    base = {"user": "0xABCdef0000000000000000000000000000000001", "coin": "BTC", "px": Decimal("58594.5"),
            "sz": Decimal("0.01"), "side": "B", "time": T0 + 1_000, "startPosition": Decimal("0.02"),
            "dir": "Open Long", "closedPnl": Decimal("0"), "hash": "0x" + "ab" * 32, "oid": 7, "crossed": True,
            "fee": Decimal("0.1"), "tid": 42, "feeToken": "USDC", "twapId": None, "block_number": 1, "fillIndex": 0}
    base.update(kw)
    return base


def test_la_reception_est_celle_du_collecteur_plus_la_marge_arrondie_vers_le_haut():
    assert TL.reception_ms(T0 * NS + 1, 7) == T0 + 1 + 7
    assert TL.reception_ms(T0 * NS, 7) == T0 + 7


def test_les_marges_mesurees_protegent_chacune_dans_le_sens_prudent():
    # signal : au-delà du p99,9 mesuré de notre retard WS sur le collecteur externe (+38,7 s). 15/12/2026, contre-audit
    # de Grok Bot : avec 20 s (au-delà du seul p99), le labo voyait 0,1 à 1 % des signaux avant notre propre collecte.
    assert TL.MARGE_FILL_MS >= 38_700
    # prix : au-delà de son plus grand avantage sur nous (0,9 s), mais un carnet vieilli flatterait l'entrée
    assert 901 <= TL.MARGE_CARNET_MS <= 2_000


def test_un_fill_vu_par_le_collecteur_devient_une_ligne_du_coffre():
    recu = (T0 + 1_370) * NS
    ligne, motif = TL.ligne_de_fill(_fill(), {42: ("BTC", T0 + 1_000, recu)})
    assert motif is None
    assert ligne["vault"] == "0xabcdef0000000000000000000000000000000001"
    assert ligne["ts_ms"] == T0 + 1_000
    assert ligne["received_at_ms"] == ligne["observed_at_ms"] == T0 + 1_370 + TL.MARGE_FILL_MS
    assert ligne["px"] == 58594.5 and ligne["sz"] == 0.01 and ligne["signe"] == 1
    assert ligne["start_position"] == 0.02 and ligne["dir"] == "Open Long"
    assert ligne["source"] == TL.SOURCE_FILL and ligne["is_snapshot"] is False and ligne["isSnapshot"] is False
    assert ligne["data_origin"] == "REAL_OBSERVED_EXTERNAL"
    assert is_causal_replay_source(ligne["source"])
    assert not is_local_forward_source(ligne["source"])


def test_une_vente_a_le_signe_negatif():
    ligne, _ = TL.ligne_de_fill(_fill(side="A", dir="Open Short", startPosition=Decimal("-1")),
                                {42: ("BTC", T0 + 1_000, (T0 + 1_400) * NS)})
    assert ligne["signe"] == -1 and ligne["start_position"] == -1.0


@pytest.mark.parametrize("trades, motif", [
    ({}, "SANS_RECEPTION_OBSERVEE"),
    ({42: ("ETH", T0 + 1_000, (T0 + 1_400) * NS)}, "RECEPTION_D_UN_AUTRE_TRADE"),
    ({42: ("BTC", T0 + 2_000, (T0 + 2_400) * NS)}, "RECEPTION_D_UN_AUTRE_TRADE"),
    ({42: ("BTC", T0 + 1_000, (T0 + 900) * NS)}, "RECEPTION_AVANT_L_EVENEMENT"),
])
def test_un_fill_sans_reception_prouvee_est_ecarte_avec_son_motif(trades, motif):
    ligne, raison = TL.ligne_de_fill(_fill(), trades)
    assert ligne is None and raison == motif


def test_un_fill_aux_champs_invalides_est_ecarte():
    trades = {42: ("BTC", T0 + 1_000, (T0 + 1_400) * NS)}
    for mauvais in ({"px": Decimal("0")}, {"sz": None}, {"side": "X"}, {"user": ""}, {"tid": None}):
        ligne, raison = TL.ligne_de_fill(_fill(**mauvais), trades)
        assert ligne is None and raison == "CHAMP_INVALIDE", mauvais


def _niveaux(recu_ms, evt, bids, asks, coin="BTC"):
    lignes = []
    for cote, niveaux in (("bid", bids), ("ask", asks)):
        for px, q in niveaux:
            lignes.append({"received_time": recu_ms * NS, "event_time": evt, "symbol": coin, "event_type": "snapshot",
                           "side": cote, "price": str(px), "quantity": str(q)})
    return lignes


BIDS = [(100.0, 1.0), (99.0, 2.0), (98.0, 1.0), (97.0, 1.0), (96.0, 1.0), (95.0, 9.0)]
ASKS = [(101.0, 1.0), (102.0, 1.0), (103.0, 1.0), (104.0, 1.0), (105.0, 1.0), (106.0, 9.0)]


def test_un_instantane_devient_un_carnet_du_coffre():
    carnets, audit = TL.carnets_depuis_instantanes(_niveaux(T0 + 900, T0, BIDS, ASKS), coin="BTC")
    assert audit["carnets"] == 1
    c = carnets[0]
    assert c["coin"] == "BTC" and c["exchange_ts_ms"] == T0 and c["ts_ms"] == T0
    assert c["received_at_ms"] == T0 + 900 + TL.MARGE_CARNET_MS
    assert c["bid"] == 100.0 and c["ask"] == 101.0
    assert c["bids5"] == [[100.0, 1.0], [99.0, 2.0], [98.0, 1.0], [97.0, 1.0], [96.0, 1.0]]
    assert c["asks5"] == [[101.0, 1.0], [102.0, 1.0], [103.0, 1.0], [104.0, 1.0], [105.0, 1.0]]
    assert c["capacity_usd"] == pytest.approx(min(100 + 198 + 98 + 97 + 96, 101 + 102 + 103 + 104 + 105))
    assert c["causal_observation"] is True and c["source"] == TL.SOURCE_L2
    assert c["connection_id"] == "cryptohftdata-l2:BTC" and c["l2_gap_epoch"] == 0
    assert c["data_origin"] == "REAL_OBSERVED_EXTERNAL" and c["schema_version"] == "hypersmart.copy_vault_l2.v1"


def test_le_meme_instantane_vu_dans_deux_fichiers_garde_la_premiere_reception():
    lignes = _niveaux(T0 + 3_600_000, T0 + 100, BIDS, ASKS) + _niveaux(T0 + 900, T0 + 100, BIDS, ASKS)
    carnets, audit = TL.carnets_depuis_instantanes(lignes, coin="BTC")
    assert len(carnets) == 1 and carnets[0]["received_at_ms"] == T0 + 900 + TL.MARGE_CARNET_MS
    assert audit["doublons"] == 1


def test_un_trou_dans_le_flux_ouvre_une_nouvelle_epoque():
    lignes = []
    for evt in (T0, T0 + 12_400, T0 + 12_400 + TL.TROU_MAX_MS + 1, T0 + 2 * 12_400 + TL.TROU_MAX_MS + 1):
        lignes += _niveaux(evt + 900, evt, BIDS, ASKS)
    carnets, audit = TL.carnets_depuis_instantanes(lignes, coin="BTC")
    assert [c["l2_gap_epoch"] for c in carnets] == [0, 0, 1, 1]
    assert audit["epoques"] == 2


@pytest.mark.parametrize("bids, asks, recu, motif", [
    ([(101.0, 1.0)], [(100.0, 1.0)], T0 + 900, "carnet_croise"),
    ([], ASKS, T0 + 900, "cote_vide"),
    ([(100.0, 0.0)], ASKS, T0 + 900, "niveau_invalide"),
    (BIDS, ASKS, T0 + 29_500, "reception_trop_tardive"),
])
def test_un_carnet_invalide_est_ecarte_et_compte(bids, asks, recu, motif):
    carnets, audit = TL.carnets_depuis_instantanes(_niveaux(recu, T0, bids, asks), coin="BTC")
    assert carnets == [] and audit["ecartes"][motif] == 1


def test_un_carnet_ecarte_ouvre_une_nouvelle_epoque():
    lignes = (_niveaux(T0 + 900, T0, BIDS, ASKS) + _niveaux(T0 + 13_300, T0 + 12_400, [(101.0, 1.0)], [(100.0, 1.0)])
              + _niveaux(T0 + 25_700, T0 + 24_800, BIDS, ASKS))
    carnets, _ = TL.carnets_depuis_instantanes(lignes, coin="BTC")
    assert [c["l2_gap_epoch"] for c in carnets] == [0, 1]


def test_une_ligne_d_un_autre_coin_est_refusee():
    with pytest.raises(ValueError):
        TL.carnets_depuis_instantanes(_niveaux(T0 + 900, T0, BIDS, ASKS, coin="ETH"), coin="BTC")


def test_apres_un_trou_les_carnets_suivants_restent_dans_la_meme_nouvelle_epoque():
    lignes = (_niveaux(T0 + 900, T0, BIDS, ASKS) + _niveaux(T0 + 13_300, T0 + 12_400, [(101.0, 1.0)], [(100.0, 1.0)])
              + _niveaux(T0 + 25_700, T0 + 24_800, BIDS, ASKS) + _niveaux(T0 + 38_100, T0 + 37_200, BIDS, ASKS))
    carnets, audit = TL.carnets_depuis_instantanes(lignes, coin="BTC")
    assert [c["l2_gap_epoch"] for c in carnets] == [0, 1, 1] and audit["epoques"] == 2


def test_le_nom_du_site_en_majuscules_est_le_meme_coin():
    carnets, _ = TL.carnets_depuis_instantanes(_niveaux(T0 + 900, T0, BIDS, ASKS, coin="KPEPE"), coin="kPEPE")
    assert [c["coin"] for c in carnets] == ["kPEPE"] and carnets[0]["connection_id"] == "cryptohftdata-l2:kPEPE"


def test_les_regles_du_pont_sont_publiees_pour_qu_un_corpus_ne_les_melange_jamais():
    """Un corpus préparé avec d'autres marges ne doit jamais être repris ni complété avec les nouvelles."""
    assert TL.REGLES_DU_PONT["marge_fill_ms"] == TL.MARGE_FILL_MS
    assert TL.REGLES_DU_PONT["marge_carnet_ms"] == TL.MARGE_CARNET_MS
    assert TL.REGLES_DU_PONT["version"].startswith("pont.")
