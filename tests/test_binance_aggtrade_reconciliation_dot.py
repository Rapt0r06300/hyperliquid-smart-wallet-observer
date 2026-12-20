import hashlib
import json

import pytest


def test_identifiants_ancres_rest_et_pas_de_fausse_reception():
    from tools.binance_aggtrade_reconciliation_dot import enveloppe, rapprochement

    def trade(i):
        return {"a":i,"p":"40000.01","q":"0.02","f":i*2,"l":i*2+1,"T":1797525392132+i,"m":False}
    def archive(i):
        raw=json.dumps({"stream":"btcusdt@aggTrade","data":{**trade(i),"s":"BTCUSDT","e":"aggTrade"}})
        return {"raw_payload":raw,"raw_sha256":hashlib.sha256(raw.encode()).hexdigest(),
                "channel":"trades","source_id":"binance_usdm_public_readonly","venue":"binance",
                "instrument":"BTC","read_only":True,"real_execution":False,"exchange_ts_ms":trade(i)["T"]}
    x=[enveloppe(archive(9)),enveloppe(archive(11))]
    result=rapprochement(x,[trade(i) for i in range(9,12)],9,11)
    assert result["comparison"]["ids_a_rattraper"] == ["10"]
    assert result["complements"][0]["received_ts_ms"] is None
    with pytest.raises(ValueError):
        rapprochement(x,[trade(9),trade(11)],9,11)
    with pytest.raises(ValueError):
        rapprochement(x,[{**trade(9),"m":True},trade(10),trade(11)],9,11)
    with pytest.raises(ValueError):
        enveloppe({**archive(9),"raw_sha256":"bad"})
