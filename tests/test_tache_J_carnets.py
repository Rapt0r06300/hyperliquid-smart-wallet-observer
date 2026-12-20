"""Tâche J (15/12/2026) : ``carnets_depuis_table(t)`` rend EXACTEMENT ``carnets_depuis_instantanes(t.to_pylist())``.

L'ancienne fonction est gardée telle quelle dans le module : c'est l'oracle. On compare ``repr()`` (valeurs, types,
ordre des clés et des listes) ou, si l'ancienne lève, le type et le message de l'exception.
Tous systèmes (Windows compris) : aucun fichier, aucun lien, aucune heure locale.
"""
from __future__ import annotations

import random

import pyarrow as pa
import pytest

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

COLONNES = ("symbol", "event_time", "received_time", "price", "quantity", "side")
T0 = 1_765_000_000_000  # ms, synthétique


def _issue(f, arg, coin="BTC"):
    try:
        return repr(f(arg, coin=coin))
    except Exception as exc:  # noqa: BLE001 - on compare aussi les erreurs
        return f"ERREUR {type(exc).__name__}: {exc}"


def _pareil(table: pa.Table, coin: str = "BTC") -> str:
    ancien = _issue(TL.carnets_depuis_instantanes, table.to_pylist(), coin)
    nouveau = _issue(TL.carnets_depuis_table, table, coin)
    assert nouveau == ancien
    return ancien


def _niveaux(evt, recu_ns, bids, asks, coin="BTC"):
    rows = [{"symbol": coin, "event_time": evt, "received_time": recu_ns, "price": p, "quantity": q, "side": "bid"}
            for p, q in bids]
    rows += [{"symbol": coin, "event_time": evt, "received_time": recu_ns, "price": p, "quantity": q, "side": "ask"}
             for p, q in asks]
    return rows


def _recu(evt):
    return evt * 1_000_000 + 5_000_000


# ------------------------------------------------------------------ cas nommés
def test_carnet_ordinaire_en_texte():
    rows = _niveaux(T0, _recu(T0), [("97000.5", "0.25"), ("97001.0", "1.5"), ("96999.9", "2")],
                    [("97002.0", "0.1"), ("97003.25", "3"), ("97002.5", "0.75")])
    sortie = _pareil(pa.Table.from_pylist(rows))
    assert "'bid': 97001.0" in sortie and "'ask': 97002.0" in sortie


def test_seize_chiffres_qui_se_confondent_en_float_ne_sont_pas_lus_en_float():
    # Decimal : bid < ask ; float : 9007199254740992.0 des deux côtés, donc « croisé » si on passait par float.
    rows = _niveaux(T0, _recu(T0), [("9007199254740992", "1")], [("9007199254740993", "1")])
    sortie = _pareil(pa.Table.from_pylist(rows))
    assert "carnet_croise" not in sortie


def test_un_texte_non_strict_dans_un_carnet_strict_fait_passer_tout_le_carnet_par_decimal():
    rows = _niveaux(T0, _recu(T0), [("1.5", "1"), ("9007199254740992", "1")],
                    [("9007199254740993", "1"), ("9007199254741000", "2")])
    _pareil(pa.Table.from_pylist(rows))


@pytest.mark.parametrize("bizarre", ["NaN", "Infinity", "-1.5", "abc", "", " 2.5", "1e2", "1_000", ".5", "5.", "+3",
                                     "0", "00.000", "٣", None])
@pytest.mark.parametrize("champ", ["price", "quantity"])
def test_valeurs_limites(bizarre, champ):
    rows = _niveaux(T0, _recu(T0), [("100.5", "1"), ("100.4", "2")], [("100.6", "1"), ("100.7", "2")])
    rows[1][champ] = bizarre
    rows += _niveaux(T0 + 12_400, _recu(T0 + 12_400), [("100.5", "1")], [("100.6", "1")])
    _pareil(pa.Table.from_pylist(rows))


def test_prix_en_float_et_none():
    rows = _niveaux(T0, _recu(T0), [(100.5, 1.0), (100.4, None)], [(100.6, 1.0)])
    rows += _niveaux(T0 + 12_400, _recu(T0 + 12_400), [(100.5, 1.0)], [(100.6, float("nan"))])
    rows += _niveaux(T0 + 24_800, _recu(T0 + 24_800), [(100.5, 1.0)], [(100.6, 2.0)])
    _pareil(pa.Table.from_pylist(rows))


def test_mauvais_cote_et_doublon_de_reception_et_reception_tardive():
    rows = _niveaux(T0, _recu(T0), [("1.5", "1")], [("1.6", "1")])
    rows[0]["side"] = "BID"
    rows += _niveaux(T0 + 12_400, _recu(T0 + 12_400), [("1.5", "1")], [("1.6", "1")])
    rows += _niveaux(T0 + 12_400, _recu(T0 + 12_400) + 7, [("1.4", "1")], [("1.7", "1")])
    rows += _niveaux(T0 + 24_800, (T0 + 24_800 + 40_000) * 1_000_000, [("1.5", "1")], [("1.6", "1")])
    rows += _niveaux(T0 + 37_200, _recu(T0 + 37_200), [("1.5", "1")], [])
    _pareil(pa.Table.from_pylist(rows))


def test_symbole_etranger_ou_casse_differente():
    rows = _niveaux(T0, _recu(T0), [("1.5", "1")], [("1.6", "1")])
    _pareil(pa.Table.from_pylist([dict(r, symbol="btc") for r in rows]))
    _pareil(pa.Table.from_pylist(rows + _niveaux(T0 + 1, _recu(T0 + 1), [("1.5", "1")], [("1.6", "1")], coin="ETH")))


@pytest.mark.parametrize("retiree", COLONNES)
def test_colonne_manquante(retiree):
    rows = _niveaux(T0, _recu(T0), [("1.5", "1")], [("1.6", "1")])
    _pareil(pa.Table.from_pylist([{k: v for k, v in r.items() if k != retiree} for r in rows]))


def test_table_vide_et_types_large_string():
    vide = pa.table({c: pa.array([], pa.string() if c in ("symbol", "price", "quantity", "side") else pa.int64())
                     for c in COLONNES})
    _pareil(vide)
    rows = _niveaux(T0, _recu(T0), [("1.5", "1"), ("1.4", "3")], [("1.6", "1")])
    t = pa.Table.from_pylist(rows)
    t = t.set_column(3, "price", t.column("price").cast(pa.large_string()))
    _pareil(t)


def test_table_en_plusieurs_morceaux_comme_concat_tables():
    a = pa.Table.from_pylist(_niveaux(T0, _recu(T0), [("1.5", "1")], [("1.6", "1")]))
    b = pa.Table.from_pylist(_niveaux(T0 + 12_400, _recu(T0 + 12_400), [("1.55", "1")], [("1.65", "1")]))
    t = pa.concat_tables([a, b])
    assert t.column("price").num_chunks == 2
    _pareil(t)


# ------------------------------------------------------------------ tirage au hasard (graine écrite)
BIZARRES = ["0", "0.0", "1e2", " 2.5", "NaN", "Infinity", "-1.5", "abc", "1234567890123456", "0.00000000000001",
            "99999.9999999999", "1.50", "100000.000000000", "+3", None]


def _table_tiree(r: random.Random) -> pa.Table:
    taux = r.choice([0.0, 0.0, 0.002, 0.04])
    typ = r.choice(["str", "str", "float"])

    def prix(centre, sens):
        v = centre + sens * r.choice([0.1, 0.01, 0.5, 1.0, 0.001]) * r.randint(1, 30)
        if r.random() < taux:
            return r.choice(BIZARRES) if typ == "str" else r.choice([0.0, None, float("nan")])
        return v if typ == "float" else r.choice(["%.1f", "%.2f", "%.3f", "%.6f", "%.10f", "%.12f", "%.13f"]) % v

    rows, evt = [], T0
    for _ in range(r.randint(1, 25)):
        evt += r.choice([12_400, 12_400, 60_000, 0])
        centre = r.choice([0.0123, 1.5, 97_000.0, 3_456.7])
        for _k in range(r.choice([1, 1, 1, 2])):
            recu = evt * 1_000_000 + r.choice([5_000_000, 200_000_000, 30_000_000_000, -1])
            for cote, sens in (("bid", -1), ("ask", 1)):
                for _n in range(r.choice([0, 3, 20, 20])):
                    rows.append({"symbol": "BTC", "event_time": evt, "received_time": recu,
                                 "price": prix(centre, sens), "quantity": prix(5.0, 1),
                                 "side": cote if r.random() > taux / 4 else "x"})
    if r.random() < 0.3:
        r.shuffle(rows)
    return pa.Table.from_pylist(rows) if rows else pa.Table.from_pylist(
        _niveaux(T0, _recu(T0), [("1.5", "1")], [("1.6", "1")]))


def test_tirage_de_600_tables_identiques_a_l_ancien():
    r = random.Random(20261215)
    carnets = 0
    for _ in range(600):
        carnets += _pareil(_table_tiree(r)).count("schema_version")
    assert carnets > 200  # le tirage produit bien des carnets, pas seulement des rejets
