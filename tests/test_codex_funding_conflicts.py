import json
from decimal import Decimal

import pytest

from hl_observer.backtesting import coffre_tranches
from hl_observer.backtesting import copy_vault_funding_realise as funding
from hl_observer.datasets.coffre_certifie import ORIGINE_EXTERNE


def lire(tmp_path, monkeypatch, lignes):
    index = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({"shards": [{"shard": "s"}]}), encoding="utf-8")
    monkeypatch.setattr(coffre_tranches, "selectionner", lambda *a, **k: {
        "shards": [{"shard": "s", "quality_status": "LOCAL_CERTIFIED"}],
        "sans_bornes": [],
    })
    monkeypatch.setattr(coffre_tranches, "flux", lambda *a, **k: iter(lignes))
    return funding.taux_du_coffre(tmp_path, coins=["BTC"], debut_ms=0, fin_ms=7_200_000)


def ligne(taux, externe=False):
    row = {"coin": "BTC", "ts_ms": 3_600_000, "funding": taux, "interval": "1h"}
    if externe:
        row["data_origin"] = ORIGINE_EXTERNE
    return row


@pytest.mark.parametrize("externe", [False, True])
@pytest.mark.parametrize("inverse", [False, True])
def test_taux_contradictoires_de_meme_priorite_refuses(tmp_path, monkeypatch, externe, inverse):
    lignes = [ligne("0.0001", externe), ligne("0.0009", externe)]
    taux, audit = lire(tmp_path, monkeypatch, lignes[::-1] if inverse else lignes)
    assert taux == {}
    assert audit["status"] == "TAUX_CONTRADICTOIRES_MEME_PRIORITE"
    assert audit["economic_proof_allowed"] is False


@pytest.mark.parametrize("inverse", [False, True])
def test_priorite_alina_resout_un_conflit_externe(tmp_path, monkeypatch, inverse):
    lignes = [ligne("0.0001", True), ligne("0.0009", True), ligne("0.0002")]
    taux, audit = lire(tmp_path, monkeypatch, lignes[::-1] if inverse else lignes)
    assert list(taux["BTC"]) == [(3_600_000, Decimal("0.0002"))]
    assert audit["economic_proof_allowed"] is False
