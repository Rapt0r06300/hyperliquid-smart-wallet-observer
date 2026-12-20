"""Tests des observations causales de baisse et de reconstitution de profondeur."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for dossier in (RACINE / "src", RACINE / "tools"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from codex_etude_reconstitution_depletion import classer  # noqa: E402
from codex_etude_reconstitution_l2 import indexer  # noqa: E402


def donnees(sens=1, quantites=(100, 60, 85)):
    ordre = {"action": "ADD", "coin": "BTC", "direction": sens, "signal_ts_ms": 100_000,
             "causal_forward_eligible": True, "signal_source": "TELECHARGE_RECU_EXTERNE",
             "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN", "first_event_id": "a",
             "member_events": [{"event_id": "a", "source": "TELECHARGE_RECU_EXTERNE",
                                "causal_forward_eligible": True, "ts_ms": 99_998,
                                "local_receipt_at_ms": 99_999}]}
    livres = []
    for t, q in zip((90_000, 95_000, 100_000), quantites, strict=True):
        livres.append({"coin": "BTC", "ts_ms": t, "received_at_ms": t, "exchange_ts_ms": t - 1,
                       "causal_observation": True, "data_origin": "REAL_OBSERVED_EXTERNAL",
                       "source": "CRYPTOHFTDATA_L2_WS", "connection_id": "cryptohftdata-l2:BTC",
                       "l2_gap_epoch": 0, "bid": 99, "ask": 101,
                       "bids5": [[99, q if sens == -1 else 100]],
                       "asks5": [[101, q if sens == 1 else 100]]})
    return ordre, livres


def test_reconstitution_et_sens():
    for sens in (1, -1):
        ordre, livres = donnees(sens)
        assert classer(ordre, indexer(livres)) == "RECUPERE"
        livres[-1]["asks5" if sens == 1 else "bids5"][0][1] = 79
        assert classer(ordre, indexer(livres)) == "NON_RECUPERE"


def test_seuils_et_absence_de_depletion():
    ordre, livres = donnees(quantites=(100, 80, 90))
    assert classer(ordre, indexer(livres)) == "RECUPERE"
    ordre, livres = donnees(quantites=(100, 81, 110))
    assert classer(ordre, indexer(livres)) == "SANS_DEPLETION"


def test_pas_de_donnee_future_ni_de_signal_inconnu():
    ordre, livres = donnees()
    futur = {**livres[-1], "ts_ms": 100_001, "received_at_ms": 100_001, "asks5": [[101, 1]]}
    assert classer(ordre, indexer([*livres, futur])) == "RECUPERE"
    ordre["member_events"][0]["local_receipt_at_ms"] = 100_001
    assert classer(ordre, indexer(livres)) == "SIGNAL_INCONNU"


def test_rupture_prix_et_source_refuses():
    ordre, livres = donnees()
    livres[1]["l2_gap_epoch"] = 1
    assert classer(ordre, indexer(livres)) == "RUPTURE_L2"
    livres[1]["l2_gap_epoch"] = 0
    livres[1].update(ask=102, asks5=[[102, 60]])
    assert classer(ordre, indexer(livres)) == "PRIX_DEPLACE"
    livres[1]["source"] = "SYNTHETIC"
    assert classer(ordre, indexer(livres)) == "CARNET_INVALIDE"


def test_carnets_absents_ambigus_et_non_chronologiques():
    ordre, livres = donnees()
    assert classer(ordre, indexer(livres[1:])) == "CARNET_INSUFFISANT"
    assert classer(ordre, indexer([*livres, livres[1]])) == "CARNET_INSUFFISANT"
    livres[1]["exchange_ts_ms"] = livres[0]["exchange_ts_ms"]
    assert classer(ordre, indexer(livres)) == "CARNET_NON_CHRONOLOGIQUE"


def test_quantite_invalide_et_checkpoint_refuses():
    ordre, livres = donnees()
    livres[1]["asks5"] = [[101, float("nan")]]
    assert classer(ordre, indexer(livres)) == "CARNET_INVALIDE"
    livres[1]["asks5"] = [[101, 60]]
    livres[1]["checkpoint_id"] = "checkpoint"
    assert classer(ordre, indexer(livres)) == "CARNET_INVALIDE"
