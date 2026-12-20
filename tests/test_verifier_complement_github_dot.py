import hashlib
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest


def test_reconstruit_seconde_froide_et_refuse_provenance(tmp_path):
    from tools.verifier_complement_github_dot import verifier

    sec = 1797138120
    receipt = tmp_path / "ATOM-05-RECU.json"
    book = tmp_path / "ATOM-05-carnet.parquet"
    pq.write_table(pa.table({
        "received_time": [sec * 1_000_000_000 + 300_000_000] * 2,
        "event_time": [sec * 1000] * 2,
        "symbol": ["ATOM"] * 2,
        "side": ["bid", "ask"],
        "price": [1.0, 1.1],
        "quantity": [200., 300.],
    }), book)
    raw = book.read_bytes()
    info = {
        "schema": "alina.reparation.historique.v1",
        "etat": "COMPLEMENT_HISTORIQUE_VERIFIE",
        "source": "CryptoHFTData / hyperliquid_futures / orderbook",
        "cle_source": "hyperliquid_futures/2026-12-13/05/ATOM_orderbook.parquet",
        "continuite_prouvee": False,
        "horloge": "event_time_source",
        "reception_alina_restituee": False,
        "lignes": 2, "lignes_hors_heure": 0, "octets": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "secondes_externes_nouvelles": 1, "secondes_restantes_non_observees": 1,
        "cible": {"jour": "2026-12-13", "heure": "05", "marche": "ATOM",
                  "intervalles": [[sec, sec+2]], "secondes_non_observees": 2},
    }
    receipt.write_text(json.dumps(info), encoding="utf-8")
    kwargs = dict(jour="2026-12-13", heure="05", marche="ATOM")
    result = verifier(receipt, book, **kwargs)
    assert result["secondes_reconstruites"] == 1
    assert result["carnets_dans_trous"] == 1
    assert result["reception_alina_restituee"] is False
    with pytest.raises(ValueError):
        verifier(receipt, book, **{**kwargs, "marche": "ETH"})
    with pytest.raises(ValueError):
        verifier(receipt, book, **{**kwargs, "heure": "06"})
    info["reception_alina_restituee"] = True
    receipt.write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(ValueError):
        verifier(receipt, book, **kwargs)
    info["reception_alina_restituee"] = False
    receipt.write_text(json.dumps(info), encoding="utf-8")
    book.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    with pytest.raises(ValueError):
        verifier(receipt, book, **kwargs)
    with pytest.raises(FileNotFoundError):
        verifier(receipt, tmp_path / "absent.parquet", **kwargs)
