"""Tests de tools/meilleur_prix_carnet.py (tâche AG) : petits fichiers parquet écrits ici, aucun réseau."""
from __future__ import annotations

from decimal import Decimal as D

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from tools import meilleur_prix_carnet as M

SCHEMA = pa.schema([("received_time", pa.int64()), ("event_time", pa.int64()), ("transaction_time", pa.int64()),
                    ("symbol", pa.string()), ("event_type", pa.string()), ("first_update_id", pa.int64()),
                    ("final_update_id", pa.int64()), ("prev_final_update_id", pa.int64()),
                    ("last_update_id", pa.int64()), ("side", pa.string()), ("price", pa.string()),
                    ("quantity", pa.string()), ("order_count", pa.int64())])


def _ecrire(tmp_path, messages, nom="c.parquet"):
    """messages : (type, premier, final, precedent, last, t, [(side, prix, qte), ...])."""
    lignes = []
    for typ, premier, final, prec, last, t, niveaux in messages:
        for side, prix, qte in niveaux:
            lignes.append({"received_time": t * 1_000_000, "event_time": t, "transaction_time": t, "symbol": "BTCUSDT",
                           "event_type": typ, "first_update_id": premier, "final_update_id": final,
                           "prev_final_update_id": prec, "last_update_id": last, "side": side, "price": prix,
                           "quantity": qte, "order_count": None})
    chemin = tmp_path / nom
    pq.write_table(pa.Table.from_pylist(lignes, schema=SCHEMA), chemin)
    return chemin


PHOTO = [("bid", "100.0", "1"), ("bid", "99.0", "2"), ("ask", "101.0", "3"), ("ask", "102.0", "4")]


def _etats(tmp_path, messages, place, taille_lot=65_536):
    b = M.Bilan()
    return list(M.etats_meilleur_prix(M.messages_du_fichier(_ecrire(tmp_path, messages), place,
                                                             taille_lot=taille_lot), place, b)), b


# ------------------------------------------------------------------ binance_futures
def test_binance_chaine_normale_un_etat_par_message_et_quantite_zero(tmp_path):
    e, b = _etats(tmp_path, [
        ("snapshot", None, 10, None, 10, 1, PHOTO),
        ("update", 9, 12, 10, None, 2, [("bid", "100.0", "0")]),          # le meilleur achat disparaît
        ("update", 13, 15, 12, None, 3, [("ask", "100.50", "7"), ("bid", "99.00", "5")]),
    ], "binance_futures")
    assert [x.numero for x in e] == [10, 12, 15]
    assert (e[0].achat, e[0].vente) == (D("100.0"), D("101.0"))
    assert (e[1].achat, e[1].taille_achat) == (D("99.0"), D(2))
    assert (e[2].achat, e[2].taille_achat, e[2].vente, e[2].taille_vente) == (D(99), D(5), D("100.5"), D(7))
    assert (b.messages, b.photos, b.appliques, b.etats, b.trous) == (3, 1, 3, 3, 0)


def test_binance_pu_faux_est_un_trou_meme_si_U_inferieur_ou_egal_L_plus_1(tmp_path):
    """Laxisme du script preuve_bbo_v2.py ligne 39 : pu cassé accepté si U <= L+1. Ici ce doit être un trou."""
    e, b = _etats(tmp_path, [
        ("snapshot", None, 10, None, 10, 1, PHOTO),
        ("update", 11, 12, 10, None, 2, [("bid", "100.5", "1")]),
        ("update", 13, 15, 11, None, 3, [("bid", "100.7", "1")]),          # pu 11 != 12, U 13 <= 12+1
        ("update", 16, 17, 15, None, 4, [("bid", "100.8", "1")]),          # carnet jeté : en attente
    ], "binance_futures")
    assert [x.numero for x in e] == [10, 12]
    assert (b.trous, b.en_attente) == (1, 2)
    assert b.details_trous[0] == {"tenu": 12, "numero": 15, "precedent": 11, "premier": 13, "event_time": 3}


def test_binance_apres_trou_on_repart_a_la_photo_suivante(tmp_path):
    e, b = _etats(tmp_path, [
        ("snapshot", None, 10, None, 10, 1, PHOTO),
        ("update", 20, 22, 19, None, 2, [("bid", "100.5", "1")]),          # trou
        ("snapshot", None, 30, None, 30, 3, [("bid", "50", "1"), ("ask", "60", "1")]),
        ("update", 31, 31, 30, None, 4, [("ask", "59", "2")]),
    ], "binance_futures")
    assert [(x.numero, x.achat, x.vente) for x in e] == [(10, D(100), D(101)), (30, D(50), D(60)), (31, D(50), D(59))]
    assert (b.trous, b.en_attente, b.photos) == (1, 1, 2)


def test_binance_premier_apres_photo_accepte_par_U_le_L_le_u(tmp_path):
    e, b = _etats(tmp_path, [
        ("snapshot", None, 10, None, 10, 1, PHOTO),
        ("update", 8, 12, 7, None, 2, [("bid", "100.5", "1")]),            # pu 7 != 10 mais 8 <= 10 <= 12
        ("update", 13, 14, 13, None, 3, [("bid", "100.6", "1")]),          # plus juste après la photo : trou
    ], "binance_futures")
    assert [x.numero for x in e] == [10, 12]
    assert b.trous == 1


def test_messages_anciens_et_avant_photo(tmp_path):
    e, b = _etats(tmp_path, [
        ("update", 1, 5, 4, None, 0, [("bid", "1", "1")]),                 # pas encore de carnet
        ("snapshot", None, 10, None, 10, 1, PHOTO),
        ("update", 6, 9, 5, None, 2, [("bid", "1", "1")]),                 # numéro <= 10 : ancien
        ("update", 7, 10, 9, None, 2, [("bid", "1", "1")]),                # numéro == 10 : ancien
        ("update", 11, 12, 10, None, 3, [("bid", "100.5", "1")]),
        ("snapshot", None, 11, None, 11, 4, [("bid", "1", "1"), ("ask", "2", "1")]),   # photo plus vieille
        ("update", 13, 13, 12, None, 5, [("ask", "100.9", "1")]),
    ], "binance_futures")
    assert [x.numero for x in e] == [10, 12, 13]
    assert (b.en_attente, b.anciens, b.trous) == (1, 3, 0)


def test_un_cote_vide_et_carnet_croise(tmp_path):
    e, b = _etats(tmp_path, [
        ("snapshot", None, 10, None, 10, 1, [("bid", "100", "1")]),       # pas de vente : pas d'état
        ("update", 11, 11, 10, None, 2, [("ask", "99", "1")]),              # croisé : rendu et signalé
    ], "binance_futures")
    assert len(e) == 1 and e[0].croise and (b.un_cote_vide, b.croises, b.etats) == (1, 1, 1)


def test_un_message_coupe_entre_deux_lots_reste_un_seul_message(tmp_path):
    msgs = [("snapshot", None, 10, None, 10, 1, PHOTO),
            ("update", 11, 12, 10, None, 2, [("bid", "100.1", "1"), ("bid", "100.2", "1"), ("ask", "100.9", "1")])]
    e, b = _etats(tmp_path, msgs, "binance_futures", taille_lot=3)
    assert (b.messages, len(e)) == (2, 2) and (e[1].achat, e[1].vente) == (D("100.2"), D("100.9"))


def test_deux_photos_de_suite_au_meme_final_mais_last_different_restent_separees(tmp_path):
    _, b = _etats(tmp_path, [("snapshot", None, 10, None, 10, 1, PHOTO),
                             ("snapshot", None, 10, None, 11, 2, PHOTO)], "binance_futures")
    assert b.photos == 2


# ------------------------------------------------------------------ bitget_futures
def test_bitget_precedent_egal_numero_tenu_et_premier_absent(tmp_path):
    e, b = _etats(tmp_path, [
        ("snapshot", None, 100, None, None, 1, PHOTO),
        ("update", None, 105, 100, None, 2, [("ask", "100.8", "1")]),
        ("update", None, 109, 104, None, 3, [("ask", "100.7", "1")]),      # pseq 104 != 105 : trou
    ], "bitget_futures")
    assert [x.numero for x in e] == [100, 105] and b.trous == 1


# ------------------------------------------------------------------ bybit
def test_bybit_numero_un_par_un_photo_par_final_pas_par_last(tmp_path):
    e, b = _etats(tmp_path, [
        ("snapshot", None, 50, None, 999_999, 1, PHOTO),                    # last = cross-sequence, ignoré
        ("update", 51, 51, None, 1_000_100, 2, [("bid", "100.5", "1")]),
        ("update", 52, 52, None, 1_000_200, 3, [("bid", "100.6", "1")]),
        ("update", 54, 54, None, 1_000_300, 4, [("bid", "100.7", "1")]),    # 53 manque : trou
    ], "bybit")
    assert [x.numero for x in e] == [50, 51, 52] and b.trous == 1
    assert e[-1].achat == D("100.6")


def test_place_inconnue_refusee(tmp_path):
    with pytest.raises(ValueError, match="place inconnue"):
        list(M.messages_du_fichier(_ecrire(tmp_path, [("snapshot", None, 1, None, 1, 1, PHOTO)]), "okx"))


# ------------------------------------------------------------------ 4 classes
def _etat(n, a="100", ta="1", v="101", tv="1", croise=False):
    return M.Etat(n, n, n, D(a), D(ta), D(v), D(tv), croise)


def _ref(n, a="100", ta="1", v="101", tv="1", session=1):
    return M.Reference(n, D(a), D(ta), D(v), D(tv), session)


def test_classer_quatre_classes():
    refs = [_ref(10), _ref(20, a="99"), _ref(30, session=2), _ref(40, session=2)]
    etats = [_etat(5),                    # avant notre premier relevé : absent
             _etat(10), _etat(15),        # relevé 10 : égal (pas d'interpolation, on garde 10 jusqu'à 20)
             _etat(20),                   # relevé 20 dit 99 : écart ; mais 20 -> 30 change de session
             _etat(30, ta="2"),           # taille différente : écart
             _etat(35, croise=True),      # croisé : non comparable
             _etat(40), _etat(41)]        # 40 égal ; 41 après notre dernier relevé : absent
    assert M.classer(etats, refs) == {"egal": 3, "ecart": 1, "non_comparable": 2, "absent": 2}


def test_classer_prix_texte_differents_mais_egaux():
    assert M.classer([_etat(10, a="48879.30")], [_ref(10, a="48879.3")])["egal"] == 1


def test_classer_refuse_des_releves_non_tries():
    with pytest.raises(ValueError):
        M.classer([], [_ref(20), _ref(10)])
    assert M.classer([_etat(1)], [])["absent"] == 1
