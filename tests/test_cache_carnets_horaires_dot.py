from __future__ import annotations

import hashlib

import pyarrow as pa
import pytest

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as bridge


def table(rows, coin="BTC"):
    evt, rec, side, price = zip(*rows, strict=True)
    return pa.table({
        "event_time": pa.array(evt, type=pa.int64()),
        "received_time": pa.array(rec, type=pa.int64()),
        "side": side, "price": price, "quantity": ["2"] * len(rows), "symbol": [coin] * len(rows),
    })


def levels(evt, *, delay=1000, bid="100", ask="101"):
    when = (evt + delay) * 1_000_000
    return [(evt, when, "bid", bid), (evt, when, "ask", ask)]


def proof(n):
    return hashlib.sha256(str(n).encode()).hexdigest()


def ref(tables):
    return bridge.carnets_depuis_table(pa.concat_tables(tables), coin="BTC")


def cache():
    cls = getattr(bridge, "CacheCarnetsHoraires", None)
    assert cls is not None, "Le mode horaire avec raccord n'est pas encore implémenté"
    return cls(max_octets=1 << 20)


def test_raccord_deux_heures_et_reprise_exacte():
    c = cache()
    evt = 1_760_000_000_000
    a = table(levels(evt) + levels(evt + 100, delay=1300))
    b = table(levels(evt + 100, delay=900) + levels(evt + 200))
    d = table(levels(evt + 500) + levels(evt + 1000, bid="102"))
    assert c.reconstruire([(proof(1), a), (proof(2), b)], coin="BTC") == ref([a, b])
    assert len(c._entrees) == 2
    assert c.reconstruire([(proof(2), b), (proof(3), d)], coin="BTC") == ref([b, d])
    assert c.reutilisations == 1


def test_hash_different_invalide_et_entree_non_proUVEE_repli():
    c = cache()
    t = 1_760_000_000_000
    a, b = table(levels(t)), table(levels(t, bid="99"))
    assert c.reconstruire([(proof(1), a)], coin="BTC") == ref([a])
    assert c.reconstruire([(proof(2), b)], coin="BTC") == ref([b])
    assert c.reconstruire([(None, b)], coin="BTC") == ref([b])
    assert c.reutilisations == 0


def test_retour_isole_et_budget_borne():
    c = cache()
    a = table(levels(1_760_000_000_000))
    x, _ = c.reconstruire([(proof(1), a)], coin="BTC")
    x[0]["bids5"][0][0] = 123456
    assert c.reconstruire([(proof(1), a)], coin="BTC") == ref([a])
    c.max_octets = 1
    assert c.reconstruire([(proof(2), a)], coin="BTC") == ref([a])
    assert c.octets <= 1


@pytest.mark.parametrize("price", ["0", "nan", "1.0e2", None])
def test_bords_difficiles_gardent_les_rejets_et_poques(price):
    c = cache()
    t = 1_760_000_000_000
    a = table(levels(t) + levels(t + 100, bid=price))
    b = table(levels(t + 100, delay=2000) + levels(t + 200))
    assert c.reconstruire([(proof(1), a), (proof(2), b)], coin="BTC") == ref([a, b])
