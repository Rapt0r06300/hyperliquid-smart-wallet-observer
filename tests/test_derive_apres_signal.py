"""Mouvement du prix apres un signal Copy-Vault : la mesure qui dit si la famille peut gagner au preneur.

MESURE DU 2/12/2026 : les trois candidats refutes hors echantillon perdent leurs couts (12 a 16 points de base
d'aller-retour) et rien de plus sur 287 trades ; sur 30 et 45 trades le prix semble revenir contre le leader. Trente
trades ne tranchent rien : il faut regarder TOUS les signaux, par cases ecrites d'avance.

Ce qui est verifie ici : la mesure d'un signal reprend les regles de l'evaluateur (reference au plus tard au signal,
entree au premier carnet apres le delai de copie, sortie apres la duree, meme connexion de bout en bout) ; les cases
sont celles du pre-enregistrement ; l'intervalle se calcule sur des grappes et pas sur des signaux qui se repetent.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import derive_apres_signal as outil  # noqa: E402

SIGNAL = 10_000_000


def _carnet(ts: int, milieu: float, *, ecart: float = 0.02, connexion: str = "c1", bids_usd: float = 100.0,
            asks_usd: float = 100.0, causal: bool = True, epoque: int = 0) -> dict:
    bid, ask = milieu - ecart / 2, milieu + ecart / 2
    return {"ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
            "bid": bid, "ask": ask, "connection_id": connexion, "causal_observation": causal,
            "l2_gap_epoch": epoque, "bids5": [[bid, bids_usd / bid]], "asks5": [[ask, asks_usd / ask]]}


def _coin(carnets: list[dict]) -> outil.CarnetsCompacts:
    compacts = outil.CarnetsCompacts()
    for carnet in carnets:
        compacts.ajouter(carnet)
    compacts.trier()
    return compacts


def test_la_mesure_suit_reference_entree_et_sortie_comme_l_evaluateur() -> None:
    carnets = _coin([
        _carnet(SIGNAL - 5_000, 100.00, bids_usd=300.0, asks_usd=100.0),      # reference : carnet penche a l'achat
        _carnet(SIGNAL + 61_000, 100.10),                                     # entree : premier carnet apres 60 s
        _carnet(SIGNAL + 61_000 + 300_000 + 2_000, 100.40),                   # sortie a 5 minutes
        _carnet(SIGNAL + 61_000 + 900_000 + 1_000, 99.90),                    # sortie a 15 minutes
    ])
    m = outil.mesurer_un_signal(carnets, SIGNAL, +1, horizons_ms=(300_000, 900_000, 1_800_000))

    assert m["penche"] == pytest.approx(0.5), "(300 - 100) / 400, dans le sens d'un achat"
    assert m["delai_pb"] == pytest.approx(10.0), "le prix a pris 10 pb pendant le delai de copie"
    assert m["entree_ms"] == SIGNAL + 61_000
    assert m["horizons"][300_000]["mouvement_pb"] == pytest.approx((100.40 - 100.10) / 100.10 * 1e4)
    assert m["horizons"][300_000]["ecart_pb"] == pytest.approx(0.01 / 100.10 * 1e4 + 0.01 / 100.40 * 1e4)
    assert m["horizons"][900_000]["mouvement_pb"] == pytest.approx((99.90 - 100.10) / 100.10 * 1e4)
    assert m["horizons"][1_800_000] is None, "pas de carnet de sortie a 30 minutes : non mesurable, pas zero"


def test_une_vente_compte_le_mouvement_et_le_penchant_dans_son_sens() -> None:
    carnets = _coin([
        _carnet(SIGNAL - 1_000, 100.00, bids_usd=300.0, asks_usd=100.0),
        _carnet(SIGNAL + 60_000, 100.00),
        _carnet(SIGNAL + 60_000 + 300_000, 99.50),
    ])
    m = outil.mesurer_un_signal(carnets, SIGNAL, -1, horizons_ms=(300_000,))
    assert m["penche"] == pytest.approx(-0.5), "carnet penche a l'achat = contre une vente"
    assert m["horizons"][300_000]["mouvement_pb"] == pytest.approx(50.0), "le prix baisse : la vente gagne"


@pytest.mark.parametrize("carnets, motif", [
    ([_carnet(SIGNAL - 31_000, 100.0), _carnet(SIGNAL + 60_000, 100.0)], "REFERENCE_ABSENTE_OU_PERIMEE"),
    ([_carnet(SIGNAL - 1_000, 100.0, causal=False), _carnet(SIGNAL + 60_000, 100.0)], "REFERENCE_NON_CAUSALE"),
    ([_carnet(SIGNAL - 1_000, 100.0), _carnet(SIGNAL + 91_000, 100.0)], "ENTREE_ABSENTE_OU_PERIMEE"),
    ([_carnet(SIGNAL - 1_000, 100.0), _carnet(SIGNAL + 60_000, 100.0, connexion="c2")], "CONNEXION_CHANGEE_AVANT_L_ENTREE"),
    ([_carnet(SIGNAL - 1_000, 100.0), _carnet(SIGNAL + 60_000, 100.0, epoque=1)], "CONNEXION_CHANGEE_AVANT_L_ENTREE"),
])
def test_un_signal_sans_reference_ou_sans_entree_valable_n_est_pas_mesure(carnets: list[dict], motif: str) -> None:
    assert outil.mesurer_un_signal(_coin(carnets), SIGNAL, +1, horizons_ms=(300_000,)) == {"refus": motif}


def test_une_sortie_sur_une_autre_connexion_n_est_pas_une_sortie() -> None:
    carnets = _coin([_carnet(SIGNAL - 1_000, 100.0), _carnet(SIGNAL + 60_000, 100.0),
                     _carnet(SIGNAL + 60_000 + 300_000, 101.0, connexion="c2")])
    assert outil.mesurer_un_signal(carnets, SIGNAL, +1, horizons_ms=(300_000,))["horizons"][300_000] is None


def test_les_cases_sont_celles_ecrites_d_avance() -> None:
    assert outil.case_de(0.25, "BTC", 150.0) == ("DANS_LE_SENS", "MAJEUR", "GROS")
    assert outil.case_de(-0.2, "DOGE", 99.9) == ("CONTRE", "AUTRE", "PETIT")
    assert outil.case_de(0.19, "HYPE", 100.0) == ("NEUTRE", "MAJEUR", "GROS")
    assert outil.PROTOCOLE["seuil_penche"] == 0.2 and outil.PROTOCOLE["seuil_notionnel_usd"] == 100.0
    assert outil.PROTOCOLE["majeurs"] == ["BTC", "ETH", "SOL", "HYPE"]
    assert outil.PROTOCOLE["horizons_s"] == [300, 900, 1800, 3600]


def test_les_signaux_d_une_meme_grappe_ne_comptent_que_pour_une_observation() -> None:
    """Dix vaults qui signalent le meme coin dans la meme fenetre voient le MEME mouvement de prix : dix lignes,
    une seule information. La grappe = (coin, fenetre de la duree) ; sa valeur = la moyenne de ses signaux."""
    lignes = [{"coin": "BTC", "entree_ms": 1_000 + i, "net_suivi_pb": 10.0, "net_inverse_pb": -30.0} for i in range(10)]
    lignes.append({"coin": "BTC", "entree_ms": 400_000, "net_suivi_pb": -20.0, "net_inverse_pb": 0.0})
    lignes.append({"coin": "ETH", "entree_ms": 1_500, "net_suivi_pb": 40.0, "net_inverse_pb": -60.0})
    suivi, inverse = outil.grappes(lignes, horizon_ms=300_000)
    assert sorted(suivi) == [-20.0, 10.0, 40.0] and sorted(inverse) == [-60.0, -30.0, 0.0]


def test_l_intervalle_est_reproductible_et_encadre_la_moyenne() -> None:
    valeurs = [float(v) for v in range(-50, 51)]
    a = outil.intervalle(valeurs, niveau=0.99, tirages=500, graine=7)
    assert a == outil.intervalle(valeurs, niveau=0.99, tirages=500, graine=7), "meme graine, meme intervalle"
    assert a["n"] == 101 and a["moyenne"] == pytest.approx(0.0)
    assert a["bas"] < 0.0 < a["haut"]
    assert outil.intervalle([], niveau=0.99) == {"n": 0, "moyenne": None, "bas": None, "haut": None}


def test_une_case_n_est_retenue_que_si_la_borne_basse_est_positive_puis_confirmee() -> None:
    regle = outil.PROTOCOLE["regle"]
    assez = regle["grappes_min_decouverte"]
    bonne = {"n": assez, "moyenne": 8.0, "bas": 1.0, "haut": 15.0}
    floue = {"n": assez, "moyenne": 8.0, "bas": -1.0, "haut": 17.0}
    petite = {"n": assez - 1, "moyenne": 8.0, "bas": 1.0, "haut": 15.0}
    confirmee = {"n": regle["grappes_min_confirmation"], "moyenne": 2.0, "bas": -5.0, "haut": 9.0}
    dementie = {"n": regle["grappes_min_confirmation"], "moyenne": -2.0, "bas": -9.0, "haut": 5.0}

    assert outil.juger_case(bonne, confirmee) == "A_TESTER_SUR_DES_JOURS_NEUFS"
    assert outil.juger_case(bonne, dementie) == "NON_CONFIRMEE"
    assert outil.juger_case(floue, confirmee) == "RIEN"
    assert outil.juger_case(petite, confirmee) == "TROP_PEU_DE_GRAPPES"


def test_la_mesure_de_tout_un_corpus_accepte_d_autres_durees_que_celles_du_protocole() -> None:
    """Le talent des leaders se regarde aussi a 1, 2 et 3 minutes (mesure a part, pre-enregistree a part) : la
    boucle de mesure prend ses durees en argument au lieu de les lire dans le protocole de la mesure de fond."""
    carnets = _coin([_carnet(SIGNAL - 1_000, 100.0), _carnet(SIGNAL + 60_000, 100.0),
                     _carnet(SIGNAL + 60_000 + 120_000, 100.5)])
    signaux = [("BTC", SIGNAL, +1, 150.0, "0xleader")]
    lignes, comptes, delais = outil._mesurer_tout(signaux, {"BTC": carnets}, horizons_s=[120, 180])
    assert sorted(lignes) == [120_000, 180_000]
    assert [ligne["vault"] for ligne in lignes[120_000]] == ["0xleader"]
    assert lignes[120_000][0]["mouvement_pb"] == pytest.approx(50.0) and lignes[180_000] == []
    assert comptes["MESURE"] == 1 and comptes["SORTIE_ABSENTE_180S"] == 1 and delais == [pytest.approx(0.0)]


def test_la_taille_au_signal_se_reconstruit_quand_le_corpus_ne_la_porte_pas() -> None:
    """Le corpus du 13 au 18/11 a ete prepare avant que le champ `leader_notional_usd_at_signal` existe. Il se
    reconstruit a l'identique : c'est le cumul du PREMIER evenement membre observe a l'instant du signal (verifie le
    2/12/2026 sur le corpus neuf : 17 333 metaordres sur 17 333). Les evenements recus plus tard ne comptent pas."""
    membres = [
        {"observed_at_ms": 1_000, "local_receipt_at_ms": 1_000, "ts_ms": 900, "source": "LIVE_WS",
         "causal_forward_eligible": True, "cumulative_leader_notional_usd": 12_500.0},
        {"observed_at_ms": 1_000, "local_receipt_at_ms": 1_000, "ts_ms": 950, "source": "LIVE_WS",
         "causal_forward_eligible": True, "cumulative_leader_notional_usd": 30_000.0},
        {"observed_at_ms": 9_000, "local_receipt_at_ms": 9_000, "ts_ms": 8_000, "source": "LIVE_WS",
         "causal_forward_eligible": True, "cumulative_leader_notional_usd": 80_000.0},
    ]
    assert outil.taille_au_signal({"signal_ts_ms": 1_000, "member_events": membres}) == 12_500.0
    assert outil.taille_au_signal({"signal_ts_ms": 1_000, "member_events": membres,
                                   "leader_notional_usd_at_signal": 111.3}) == 111.3, "le champ, quand il existe"
    import math
    assert math.isnan(outil.taille_au_signal({"signal_ts_ms": 5_000, "member_events": membres})), "aucun membre a cet instant"
    assert math.isnan(outil.taille_au_signal({"signal_ts_ms": 1_000}))
    assert math.isnan(outil.taille_au_signal({"signal_ts_ms": 1_000, "member_events": [
        {"observed_at_ms": 1_000, "cumulative_leader_notional_usd": 12_500.0}]}))


def test_entree_et_sortie_non_causales_ne_sont_pas_mesurees() -> None:
    entree = SIGNAL + 60_000
    sortie = entree + 300_000
    reference = _carnet(SIGNAL - 1_000, 100)
    mauvais = _coin([reference, _carnet(entree, 100, causal=False), _carnet(sortie, 101)])
    assert outil.mesurer_un_signal(mauvais, SIGNAL, 1, horizons_ms=[300_000]) == {"refus": "ENTREE_NON_CAUSALE"}
    mauvais = _coin([reference, _carnet(entree, 100), _carnet(sortie, 101, causal=False)])
    assert outil.mesurer_un_signal(mauvais, SIGNAL, 1, horizons_ms=[300_000])["horizons"][300_000] is None


def test_reception_et_identite_manquantes_ferment_la_reference() -> None:
    for champ in ("received_at_ms", "exchange_ts_ms", "connection_id", "l2_gap_epoch"):
        reference = _carnet(SIGNAL - 1_000, 100)
        reference.pop(champ)
        resultat = outil.mesurer_un_signal(_coin([reference, _carnet(SIGNAL + 60_000, 100)]),
                                          SIGNAL, 1, horizons_ms=[300_000])
        assert resultat == {"refus": "REFERENCE_NON_CAUSALE"}


def test_taille_inconnue_ne_devient_pas_un_petit_signal() -> None:
    for taille in (float("nan"), float("inf"), 0, -1, None):
        assert outil.case_de(0.25, "BTC", taille)[2] == "TAILLE_INCONNUE"
    carnets = _coin([_carnet(SIGNAL - 1_000, 100), _carnet(SIGNAL + 60_000, 100),
                     _carnet(SIGNAL + 360_000, 101)])
    lignes, comptes, _ = outil._mesurer_tout([("BTC", SIGNAL, 1, float("nan"), "leader")],
                                            {"BTC": carnets}, horizons_s=[300])
    assert comptes["TAILLE_INCONNUE"] == 1
    assert lignes[300_000][0]["case"][2] == "TAILLE_INCONNUE"
    assert lignes[300_000][0]["notionnel_usd"] is None
