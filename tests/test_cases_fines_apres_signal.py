"""Certains signaux portent-ils ? Cases fines, une dimension a la fois, ecrites d'avance.

MESURES DU 2/12/2026 : en moyenne le prix ne bouge pas apres l'entree d'un suiveur (0 case sur 104), et le talent d'un
leader ne persiste pas (0 couple sur 14). Reste l'idee qu'un signal vaut par ses CIRCONSTANCES : plusieurs leaders
d'accord, un ordre gros, un marche liquide (donc peu cher a traverser), un flux en direct, un prix deja parti.
Chaque circonstance a une raison economique et un seuil fixe AVANT de regarder ; elles sont testees une par une
(pas de croisement : 112 tests suffisent a fabriquer un faux positif, 1 000 en fabriqueraient dix).

Ce qui est verifie ici : le consensus ne compte que des leaders DISTINCTS deja connus a l'instant du signal ; chaque
ligne recoit exactement une classe par dimension ; les seuils sont ceux du pre-enregistrement.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import cases_fines_apres_signal as outil  # noqa: E402


def _signal(coin: str, ts: int, sens: int, vault: str, taille: float = 500.0, source: str = "LIVE_WS") -> tuple:
    return (coin, ts, sens, taille, vault, source)


def test_le_consensus_compte_les_leaders_distincts_deja_connus_dans_la_minute() -> None:
    signaux = [
        _signal("BTC", 100_000, +1, "a"),
        _signal("BTC", 120_000, +1, "b"),            # a est connu depuis 20 s : deux leaders d'accord
        _signal("BTC", 125_000, +1, "a"),            # a et b : toujours deux leaders DISTINCTS, pas trois
        _signal("BTC", 130_000, -1, "c"),            # sens oppose : seul de son avis
        _signal("ETH", 130_000, +1, "d"),            # autre coin : seul
        _signal("BTC", 200_000, +1, "e"),            # 75 s apres le dernier achat : la minute est passee
    ]
    assert outil.consensus_des_signaux(signaux, fenetre_ms=60_000) == [1, 2, 2, 1, 1, 1]


def test_un_signal_recu_plus_tard_ne_compte_pas_pour_un_signal_plus_ancien() -> None:
    """Causalite : a l'instant d'un signal, ceux qui arriveront ensuite n'existent pas encore."""
    signaux = [_signal("BTC", 100_000, +1, "a"), _signal("BTC", 100_500, +1, "b"), _signal("BTC", 101_000, +1, "c")]
    assert outil.consensus_des_signaux(signaux, fenetre_ms=60_000) == [1, 2, 3]


def test_chaque_ligne_recoit_une_classe_par_dimension_aux_seuils_ecrits() -> None:
    ligne = {"consensus": 3, "notionnel_usd": 12_000.0, "source": "LIVE_WS", "demi_ecart_entree_pb": 0.8, "delai_pb": 7.0}
    assert outil.etiquettes(ligne) == {
        "consensus": "TROIS_LEADERS_OU_PLUS", "taille": "DE_10000_USD_OU_PLUS", "source": "EN_DIRECT",
        "liquidite": "ECART_SOUS_1_PB", "elan": "PRIX_PARTI_AVEC_LE_LEADER"}
    ligne = {"consensus": 1, "notionnel_usd": 999.9, "source": "REST_BACKFILL", "demi_ecart_entree_pb": 3.01, "delai_pb": -5.0}
    assert outil.etiquettes(ligne) == {
        "consensus": "UN_LEADER", "taille": "SOUS_1000_USD", "source": "AUTRE",
        "liquidite": "ECART_AU_DESSUS_DE_3_PB", "elan": "PRIX_PARTI_CONTRE_LE_LEADER"}
    ligne = {"consensus": 2, "notionnel_usd": 1_000.0, "source": "LIVE_WS", "demi_ecart_entree_pb": 1.0, "delai_pb": 4.9}
    assert outil.etiquettes(ligne) == {
        "consensus": "DEUX_LEADERS", "taille": "DE_1000_A_10000_USD", "source": "EN_DIRECT",
        "liquidite": "ECART_SOUS_1_PB", "elan": "PRIX_IMMOBILE"}
    ligne = {"consensus": 1, "notionnel_usd": float("nan"), "source": "", "demi_ecart_entree_pb": 2.0, "delai_pb": 0.0}
    assert outil.etiquettes(ligne)["taille"] == "TAILLE_INCONNUE" and outil.etiquettes(ligne)["liquidite"] == "ECART_DE_1_A_3_PB"


def test_le_protocole_fixe_les_seuils_et_reprend_la_regle_de_la_mesure_de_fond() -> None:
    p = outil.PROTOCOLE
    assert p["fenetre_du_consensus_ms"] == 60_000
    assert p["seuils"] == {"taille_usd": [1_000.0, 10_000.0], "demi_ecart_pb": [1.0, 3.0], "elan_pb": 5.0,
                           "consensus": [2, 3]}
    assert p["dimensions"] == ["consensus", "taille", "source", "liquidite", "elan"]
    assert p["mesure_de_base"] == outil.base.PROTOCOLE, "memes durees, memes jours, meme regle, memes couts"


def test_la_mesure_de_base_porte_ce_que_les_cases_fines_lisent() -> None:
    """La ligne d'un signal mesure garde son instant, son sens, sa taille, sa source, l'ecart a l'entree et le
    mouvement pendant le delai : sans eux il faudrait remesurer a cote, donc risquer de mesurer autre chose."""
    from array import array  # noqa: F401  (le module de base construit ses colonnes ainsi)

    carnets = outil.base.CarnetsCompacts()
    for ts, milieu in ((999_000, 100.0), (1_060_000, 100.10), (1_360_000, 100.30)):
        carnets.ajouter({"ts_ms": ts, "received_at_ms": ts, "exchange_ts_ms": ts - 1,
                         "bid": milieu - 0.01, "ask": milieu + 0.01, "connection_id": "c", "l2_gap_epoch": 0,
                         "causal_observation": True, "bids5": [[milieu - 0.01, 1.0]], "asks5": [[milieu + 0.01, 1.0]]})
    carnets.trier()
    lignes, _comptes, _delais = outil.base._mesurer_tout(
        [("BTC", 1_000_000, +1, 2_500.0, "0xa", "LIVE_WS")], {"BTC": carnets}, horizons_s=[300])
    ligne = lignes[300_000][0]
    assert (ligne["signal_ms"], ligne["sens"], ligne["notionnel_usd"], ligne["source"]) == (1_000_000, 1, 2_500.0, "LIVE_WS")
    assert abs(ligne["delai_pb"] - 10.0) < 1e-6 and abs(ligne["demi_ecart_entree_pb"] - 0.01 / 100.10 * 1e4) < 1e-9


def test_la_variante_des_durees_longues_ne_regarde_que_la_taille_et_le_consensus() -> None:
    """Indice du 2/12/2026 (04:37) : apres un ordre de 10 000 USD ou plus, le prix va dans le sens du leader de
    +2,3 / +4,3 / +9,8 / +14,6 pb a 5 / 15 / 30 / 60 minutes -- il grandit avec la duree et atteint le cout d'un
    aller-retour ; apres trois leaders d'accord, +5,7 et +8,2 pb a 15 et 30 minutes. La suite se teste A PART :
    2 et 4 heures, ces deux dimensions seulement (24 tests au lieu de 112), meme regle."""
    longue = outil.PROTOCOLES["durees_longues"]
    assert longue["horizons_s"] == [7200, 14400] and longue["dimensions"] == ["consensus", "taille"]
    assert longue["seuils"] == outil.PROTOCOLE["seuils"] and longue["mesure_de_base"] == outil.PROTOCOLE["mesure_de_base"]
    assert outil.PROTOCOLES["fines"] is outil.PROTOCOLE and "horizons_s" not in outil.PROTOCOLE
    assert outil.fichiers("fines") == ("CASES_FINES_PREENREGISTREMENT.json", "CASES_FINES_RESULTAT.json")
    assert outil.fichiers("durees_longues") == ("CASES_FINES_DUREES_LONGUES_PREENREGISTREMENT.json",
                                                "CASES_FINES_DUREES_LONGUES_RESULTAT.json")
