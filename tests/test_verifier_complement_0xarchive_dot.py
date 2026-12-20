import hashlib
import json

import pytest

from tools.verifier_complement_0xarchive_dot import relire

def _cas():
    raw=json.dumps({"data":[{"coin":"ATOM","symbol":"ATOM","timestamp":"2026-12-13T05:02:11.152901Z",
                             "bids":[{"px":"2","sz":"3"}],"asks":[{"px":"3","sz":"4"}]}]}).encode()
    return raw, hashlib.sha256(raw).hexdigest()

def test_lit_dans_index_labo_mais_refuse_reception_causale():
    raw,sha=_cas()
    livres,preuve=relire(raw,sha,"ATOM",[[1797138131,1797138132]])
    assert preuve["secondes_relues"]==1
    assert preuve["admissible_causal"] is False
    assert livres[0]["source"]=="0XARCHIVE_HYPERLIQUID_L2"
    assert livres[0]["exchange_ts_ms"]==1797138131152
    assert "received_at_ms" not in livres[0]

def test_ne_comble_jamais_une_seconde_non_observee():
    raw,sha=_cas()
    assert relire(raw,sha,"ATOM",[[1797138131,1797138133]])[1]["secondes_manquantes"]==1

def test_refuse_corruption_et_mauvais_marche():
    raw,sha=_cas()
    with pytest.raises(ValueError):relire(raw+b" ",sha,"ATOM",[[1797138131,1797138132]])
    with pytest.raises(ValueError):relire(raw,sha,"BTC",[[1797138131,1797138132]])
