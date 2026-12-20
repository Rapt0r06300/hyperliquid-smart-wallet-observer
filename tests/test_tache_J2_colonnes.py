"""Tâche J2 (16/12/2026) : ``carnets_depuis_table`` en colonnes rend EXACTEMENT ce que rendait J (gardé sous le nom
``_carnets_depuis_table_j1``) et donc ``carnets_depuis_instantanes``. On compare ``repr()``.
Tous systèmes (Windows compris) : aucun fichier, aucune heure locale."""
from __future__ import annotations

import random

import pyarrow as pa
import pytest

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

T0 = 1_765_000_000_000


def _r(evt):
    return evt * 1_000_000 + 5_000_000


def _lignes(evt, recu, bids, asks, coin="BTC"):
    return ([{"symbol": coin, "event_time": evt, "received_time": recu, "price": p, "quantity": q, "side": "bid"} for p, q in bids]
            + [{"symbol": coin, "event_time": evt, "received_time": recu, "price": p, "quantity": q, "side": "ask"} for p, q in asks])


def _table(rows):
    return pa.table({"symbol": pa.array([r["symbol"] for r in rows], pa.string()),
                     "event_time": pa.array([r["event_time"] for r in rows], pa.int64()),
                     "received_time": pa.array([r["received_time"] for r in rows], pa.int64()),
                     "price": pa.array([r["price"] for r in rows], pa.string()),
                     "quantity": pa.array([r["quantity"] for r in rows], pa.string()),
                     "side": pa.array([r["side"] for r in rows], pa.string())})


def _pareil(t, coin="BTC"):
    def issue(f, a):
        try:
            return repr(f(a, coin=coin))
        except Exception as exc:  # noqa: BLE001
            return f"ERREUR {type(exc).__name__}: {exc}"
    oracle = issue(TL.carnets_depuis_instantanes, t.to_pylist())
    assert issue(TL._carnets_depuis_table_j1, t) == oracle
    assert issue(TL.carnets_depuis_table, t) == oracle
    return oracle


@pytest.fixture
def sans_repli(monkeypatch):
    """Le chemin en colonnes doit servir SEUL sur une table propre : tout appel au chemin J fait échouer le test."""
    def interdit(*a, **k):
        raise AssertionError("repli sur le chemin J")
    monkeypatch.setattr(TL, "_carnets_depuis_table_j1", interdit)


def _sortie(t):
    return repr(TL.carnets_depuis_table(t, coin="BTC"))


def test_table_propre_sans_repli_et_valeurs(sans_repli):
    rows = _lignes(T0, _r(T0), [("100.5", "1"), ("100.7", "2"), ("100.6", "3")], [("100.9", "1"), ("100.8", "4")])
    sortie = _sortie(_table(rows))
    assert "'bid': 100.7" in sortie and "'ask': 100.8" in sortie and "'bids5': [[100.7, 2.0], [100.6, 3.0], [100.5, 1.0]]" in sortie


def test_prix_egaux_gardent_l_ordre_des_lignes(sans_repli):
    rows = _lignes(T0, _r(T0), [("100.50", "1"), ("100.5", "2"), ("100.500", "3")] + [(f"99.{k}", "1") for k in range(1, 9)],
                   [("101", "7"), ("101.0", "8")])
    attendu = repr(TL.carnets_depuis_instantanes(_table(rows).to_pylist(), coin="BTC"))
    assert _sortie(_table(rows)) == attendu
    assert "[[100.5, 1.0], [100.5, 2.0], [100.5, 3.0]" in attendu


def test_niveau_nul_au_dela_des_cinq_premiers_ecarte_l_instant(sans_repli):
    bids = [(f"100.{9 - k}", "1") for k in range(8)] + [("0", "1")]
    rows = _lignes(T0, _r(T0), bids, [("101", "1")])
    rows += _lignes(T0 + 12_400, _r(T0 + 12_400), [("100", "1")], [("101", "0.0")] + [(f"10{k}", "1") for k in range(2, 9)])
    rows += _lignes(T0 + 24_800, _r(T0 + 24_800), [("100", "1")], [("101", "1")])
    sortie = _sortie(_table(rows))
    assert "'niveau_invalide': 2" in sortie
    assert sortie == repr(TL.carnets_depuis_instantanes(_table(rows).to_pylist(), coin="BTC"))


def test_premiere_reception_et_doublons(sans_repli):
    rows = _lignes(T0, _r(T0) + 9, [("1.4", "1")], [("1.7", "1")])          # reçue plus tard, écrite d'abord
    rows += _lignes(T0, _r(T0), [("1.5", "1")], [("1.6", "1")])
    rows += _lignes(T0, _r(T0) + 3, [("1.3", "1")], [("1.8", "1")])
    sortie = _sortie(_table(rows))
    assert "'doublons': 2" in sortie and "'bid': 1.5" in sortie
    assert sortie == repr(TL.carnets_depuis_instantanes(_table(rows).to_pylist(), coin="BTC"))


def test_cote_vide_croise_tardif_et_epoques(sans_repli):
    rows = _lignes(T0, _r(T0), [("1.5", "1")], [])
    rows += _lignes(T0 + 12_400, _r(T0 + 12_400), [("1.6", "1")], [("1.6", "1")])
    rows += _lignes(T0 + 24_800, (T0 + 24_800 + 40_000) * 1_000_000, [("1.5", "1")], [("1.6", "1")])
    rows += _lignes(T0 + 37_200, _r(T0 + 37_200), [("1.5", "1")], [("1.6", "1")])
    rows += _lignes(T0 + 120_000, _r(T0 + 120_000), [("1.5", "1")], [("1.6", "1")])
    rows += _lignes(T0 + 132_400, T0 * 1_000_000, [("1.5", "1")], [("1.6", "1")])   # reçu avant l'événement
    sortie = _sortie(_table(rows))
    assert sortie == repr(TL.carnets_depuis_instantanes(_table(rows).to_pylist(), coin="BTC"))
    assert "'epoques': 2" in sortie


def test_instant_sale_passe_seul_par_le_chemin_j(monkeypatch):
    rows = _lignes(T0, _r(T0), [("1.5", "1")], [("1.6", "1")])
    rows += _lignes(T0 + 12_400, _r(T0 + 12_400), [("9007199254740992", "1")], [("9007199254740993", "1")])
    rows += _lignes(T0 + 12_400, _r(T0 + 12_400) + 1, [("x", "1")], [("1.6", "1")])  # autre réception, invalide
    rows += _lignes(T0 + 24_800, _r(T0 + 24_800), [("1.5", "1")], [("1.6", "1")])
    t = _table(rows)
    attendu = repr(TL.carnets_depuis_instantanes(t.to_pylist(), coin="BTC"))
    vus = []
    vrai = TL._carnets_depuis_table_j1

    def espion(table, *, coin):
        vus.append(sorted(set(table.column("event_time").to_pylist())))
        return vrai(table, coin=coin)
    monkeypatch.setattr(TL, "_carnets_depuis_table_j1", espion)
    assert repr(TL.carnets_depuis_table(t, coin="BTC")) == attendu
    assert vus == [[T0 + 12_400]]


@pytest.mark.parametrize("cas", ["evt_null", "recu_null", "cote_null", "prix_null", "int32", "dictionnaire", "float"])
def test_types_et_nuls(cas):
    rows = _lignes(T0, _r(T0), [("1.5", "1"), ("1.4", "2")], [("1.6", "1")])
    rows += _lignes(T0 + 12_400, _r(T0 + 12_400), [("1.5", "1")], [("1.6", "1")])
    t = _table(rows)
    col = {"evt_null": "event_time", "recu_null": "received_time", "cote_null": "side", "prix_null": "price"}.get(cas)
    if col:
        valeurs = t.column(col).to_pylist()
        valeurs[1] = None
        t = t.set_column(t.column_names.index(col), col, pa.array(valeurs, t.schema.field(col).type))
    elif cas == "int32":
        t = t.set_column(1, "event_time", t.column("event_time").cast(pa.int64()).cast(pa.int32(), safe=False))
    elif cas == "dictionnaire":
        t = t.set_column(5, "side", t.column("side").dictionary_encode())
    else:
        t = t.set_column(3, "price", t.column("price").cast(pa.float64()))
    _pareil(t)


def test_tirage_large_contre_j_et_l_oracle():
    r = random.Random(16122026)
    carnets = 0
    for _ in range(400):
        rows, evt = [], T0
        for _i in range(r.randint(1, 30)):
            evt += r.choice([12_400, 12_400, 45_000, 0, 1])
            mid = r.choice([0.0123, 1.5, 97_000.0])
            for _k in range(r.choice([1, 1, 2, 3])):
                recu = evt * 1_000_000 + r.choice([5_000_000, 7, 30_000_000_000, -1, 900_000_000])
                for cote, s in (("bid", -1), ("ask", 1)):
                    for _n in range(r.choice([0, 1, 5, 6, 20])):
                        p = r.choice(["%.1f", "%.3f", "%.6f"]) % (mid + s * 0.1 * r.randint(-2, 12))
                        q = r.choice(["0", "1", "2.5", "0.001", "3.0"]) if r.random() > 0.01 else r.choice(["x", "1e3", ""])
                        rows.append({"symbol": "BTC", "event_time": evt, "received_time": recu, "price": p, "quantity": q,
                                     "side": cote if r.random() > 0.003 else "BID"})
        if not rows:
            continue
        if r.random() < 0.4:
            r.shuffle(rows)
        carnets += _pareil(_table(rows)).count("schema_version")
    assert carnets > 50  # le tirage produit bien des carnets (87 avec cette graine)
