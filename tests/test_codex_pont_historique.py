"""Le pont téléchargé reste distinct du forward local, même avec une horloge observée."""
import hashlib
import json
from decimal import Decimal

import pytest

from hl_observer.backtesting import copy_vault_executable as replay
from hl_observer.backtesting import copy_vault_telechargements_vers_labo as pont
from hl_observer.backtesting.copy_vault_coffre_vers_labo import fills_du_coffre
from hl_observer.collection.forward_poll_fills import is_local_forward_source
from hl_observer.research.semantic_availability import (
    _bbo_observe,
    _fill_observe,
    sonder_tranches,
    verifier_liaison_sondage,
)
from hl_observer.research.semantic_discovery import generate_semantic_plans, rank_semantic_plans

T0 = 1_795_608_000_000


def test_un_signal_externe_ne_devient_pas_un_forward_local(tmp_path):
    lignes = []
    for tid, position in ((1, "1"), (2, "2")):
        t = T0 + tid * 1_000
        fill = {"user": "0x" + "1" * 40, "coin": "BTC", "px": Decimal("100"), "sz": Decimal("1"),
                "side": "B", "time": t, "startPosition": Decimal(position), "dir": "Open Long", "tid": tid,
                "hash": f"0x{tid:064x}", "oid": tid, "crossed": True, "fee": Decimal("0"), "feeToken": "USDC"}
        ligne, motif = pont.ligne_de_fill(fill, {tid: ("BTC", t, (t + 400) * 1_000_000)})
        assert motif is None
        lignes.append(ligne)
    entrees, _ = fills_du_coffre(tmp_path, debut_ms=T0, fin_ms=T0 + 10_000,
                                  lire_lignes=lambda *_: iter(lignes))
    ordres, _ = replay.cluster_metaorders(entrees)
    assert len(ordres) == 1
    ordre = ordres[0]
    assert ordre["signal_time_basis"] == "EXTERNAL_RECEIPT_WITH_MARGIN"
    assert ordre["signal_source"] == pont.SOURCE_FILL
    assert not is_local_forward_source(ordre["signal_source"])
    assert not _fill_observe(ordre)
    assert _fill_observe(ordre, externe=True)
    assert ordre["source_safe_evidence_status"] != "SAFE_CAUSAL_COMPLETE"
    trades, compte = replay.replay_metaorders([ordre], {}, horizon_ms=120_000,
                                             require_causal_observation=True, require_local_forward_source=True)
    assert not trades
    assert compte["NON_LOCAL_FORWARD_SOURCE"] == 1


def test_sondage_externe_classe_sans_promouvoir_et_verifie_les_comptes(tmp_path, monkeypatch):
    from hl_observer.backtesting import copy_vault_labo_deux_phases as module

    provenance = json.dumps({"regles_du_pont": pont.REGLES_DU_PONT,
                             "empreintes": {"sqd/jour.parquet": "a" * 64}}).encode("utf-8")
    manifeste = {"source_du_corpus": "TELECHARGEMENTS", "sha256_metaordres": "a", "sha256_carnets": "b",
                 "sha256_provenance_telechargements": hashlib.sha256(provenance).hexdigest()}
    monkeypatch.setattr(module, "verifier_tranche_preparee", lambda _: manifeste)
    racine = tmp_path / "corpus"
    tranche = racine / "t001"
    tranche.mkdir(parents=True)
    ordre = {"signal_ts_ms": 100, "causal_forward_eligible": True, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
             "signal_source": pont.SOURCE_FILL, "first_event_id": "e1", "member_events": [
                 {"event_id": "e1", "source": pont.SOURCE_FILL, "causal_forward_eligible": True,
                  "ts_ms": 90, "local_receipt_at_ms": 100}]}
    carnet = {"coin": "BTC", "ts_ms": 100, "received_at_ms": 100, "exchange_ts_ms": 90,
              "causal_observation": True, "data_origin": "REAL_OBSERVED_EXTERNAL", "source": pont.SOURCE_L2,
              "connection_id": "cryptohftdata-l2:BTC", "l2_gap_epoch": 0, "bid": 99, "ask": 101,
              "bids5": [[99, 2]], "asks5": [[101, 2]]}
    assert _bbo_observe(carnet, "BTC", externe=True) and not _bbo_observe(carnet, "BTC")
    assert not _bbo_observe({**carnet, "connection_id": "autre"}, "BTC", externe=True)
    (tranche / "metaordres.jsonl").write_text(json.dumps(ordre) + "\n", encoding="utf-8")
    (tranche / "carnets.jsonl").write_text(json.dumps({"coin": "BTC", "carnets": [carnet]}) + "\n", encoding="utf-8")
    (tranche / "PROVENANCE_TELECHARGEMENTS.json").write_bytes(provenance)
    reference = tmp_path / "ref.json"
    reference.write_text(json.dumps({"tranches": [{"tranche": "t001", **manifeste}]}), encoding="utf-8")
    resultat = sonder_tranches(racine, reference)
    assert resultat["scope"] == "EXTERNAL_EXPLORATORY_SAMPLE"
    assert resultat["observed_counts"] == {"user-fills": 1, "hl-bbo": 1}
    assert not resultat["safe_certified"] and not resultat["replay_coverage_proven"]
    lie = {**resultat, "source_binding": {"reference": "ref.json", "root": "corpus"}}
    verifier_liaison_sondage(tmp_path, lie)
    from hl_observer.research import semantic_availability as sondes

    with monkeypatch.context() as cache:
        cache.setattr(sondes, "sonder_tranches", lambda *_: pytest.fail("recomptage inutile"))
        with pytest.raises(ValueError, match="comptes"):
            verifier_liaison_sondage(tmp_path, {**lie, "observed_counts": {"user-fills": 9, "hl-bbo": 1}})
    with pytest.raises(ValueError, match="forward"):
        sonder_tranches(racine, reference, rejouabilite=True)
    catalogue = {"families": {"copy_vault": {"events": ["leader-add"], "contexts": ["normal"],
                 "data_surfaces": ["hl-bbo", "user-fills"], "temporal_operators": ["immediate"],
                 "regimes": ["normal"], "targets": ["markout"], "executions": ["paper-taker"]}}}
    plans = generate_semantic_plans(catalogue, "copy_vault", 20, 1)
    classes = rank_semantic_plans(plans, [], [], 20, data_availability=resultat)
    assert classes and all(p["data_availability_status"] == "OBSERVED_IN_EXTERNAL_EXPLORATORY_SAMPLE" for p in classes)
    assert all(p["data_feasibility_basis"] == "VERIFIED_EXTERNAL_SAMPLE_SCHEDULING_ONLY" for p in classes)
