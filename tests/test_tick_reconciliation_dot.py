import pytest
from tools.tick_reconciliation_dot import comparer

SCOPE=("binance_usdm","BTCUSDT","aggTrade",1000,2000)

def tick(n, price="10", market="BTCUSDT"):
    return {"venue":"binance_usdm","market":market,"channel":"aggTrade","id":str(n),
            "exchange_ts_ms":1500,"price":price,"quantity":"2","first_trade_id":n,"last_trade_id":n,"maker":False}

def test_repare_identifiant_atteste_et_ne_devine_pas_le_reste():
    r=comparer([tick(7)],[tick(7),tick(10)],SCOPE)
    assert r["ids_a_rattraper"]==["10"]
    assert r["exhaustivite_prouvee"] is False
    assert "8" not in r["ids_a_rattraper"]

def test_conflit_ou_hors_perimetre():
    r=comparer([tick(7,"11")],[tick(7),tick(10)],SCOPE)
    assert r["ids_divergents"]==["7"] and r["ids_a_rattraper"]==[]
    with pytest.raises(ValueError):comparer([tick(7,market="ETHUSDT")],[tick(7)],SCOPE)

def test_doublon_contradictoire_meme_id_refuse():
    with pytest.raises(ValueError):comparer([tick(7),tick(7,"11")],[tick(7)],SCOPE)
