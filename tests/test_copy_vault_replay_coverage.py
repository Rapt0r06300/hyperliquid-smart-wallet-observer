"""Une couverture partielle ne constitue pas une preuve économique."""
from __future__ import annotations

import hashlib
from copy import deepcopy

import pytest

from hl_observer.backtesting.copy_vault_evidence import temporal_evidence
from hl_observer.backtesting.copy_vault_executable import (
    cluster_metaorders,
    replay_metaorders,
    summarize,
)
from hl_observer.backtesting.copy_vault_replay_coverage import (
    couverture_replay,
    filtrer_preuve_replay,
    filtrer_selection_train,
    preuve_temporelle_couverte,
)


def _diagnostics():
    return {"metaorders_considered": 3, "completed_positions": 2,
            "portfolio_capacity_rejected": 1}


def _evaluation():
    def summary(name):
        return {"positions_fermees": 2, "net_pnl_usd": 4.0, "LIQUIDATABLE_NET": True,
                "trade_ids_count": 2, "duplicate_trade_ids": 0,
                "trade_ids_sha256": hashlib.sha256(f"{name}-0\n{name}-1".encode()).hexdigest()}

    return {
        "segments": {name: {"summary": summary(name), "diagnostics": _diagnostics()}
                     for name in ("train", "validation", "oos", "forward")},
        "trades": {name: [{"trade_id": f"{name}-{i}"} for i in range(2)]
                   for name in ("train", "validation", "oos", "forward")},
        "combined_summary": summary("combined"),
        "placebo_inverted_oos": {"summary": summary("placebo"), "diagnostics": _diagnostics()},
    }


@pytest.mark.parametrize("diagnostics", [None, {}, {"metaorders_considered": 0},
                                         {"metaorders_considered": 1, "completed_positions": True},
                                         {"metaorders_considered": 2, "completed_positions": 1},
                                         {"metaorders_considered": -1, "completed_positions": 0}])
def test_diagnostics_absents_invalides_ou_non_reconcilies(diagnostics):
    assert couverture_replay(diagnostics)["status"] == "UNPROVEN"


@pytest.mark.parametrize("reason", ["STALE_OR_MISSING_EXIT_BOOK", "STALE_OR_MISSING_ENTRY_BOOK",
                                   "NON_CAUSAL_FORWARD_BOOK", "NEW_UNKNOWN_REASON"])
def test_refus_non_resolu_bloque_la_preuve(reason):
    diag = {**_diagnostics(), "metaorders_considered": 4, reason: 1}
    assert couverture_replay(diag)["unresolved"] == {reason: 1}


def test_selection_train_incomplete_non_eligible():
    calibration = {"selection_eligible": True, "selected_horizon_ms": 100,
                   "grid": [{"horizon_ms": 100, "diagnostics": {
                       "metaorders_considered": 1, "completed_positions": 0,
                       "STALE_OR_MISSING_EXIT_BOOK": 1}}]}
    assert filtrer_selection_train(calibration)["selection_eligible"] is False
    calibration["grid"][0]["diagnostics"] = _diagnostics()
    assert filtrer_selection_train(calibration)["selection_eligible"] is True
    calibration["grid"] = None
    assert filtrer_selection_train(calibration)["selection_eligible"] is False


def test_preuve_temporelle_exclut_oos_forward_et_placebo_incomplets():
    evaluation = _evaluation()
    for segment in ("oos", "forward"):
        evaluation["segments"][segment]["diagnostics"]["STALE_OR_MISSING_EXIT_BOOK"] = 1
    evaluation["placebo_inverted_oos"]["diagnostics"]["STALE_OR_MISSING_EXIT_BOOK"] = 1
    original = deepcopy(evaluation)
    filtered = filtrer_preuve_replay(evaluation)
    assert evaluation == original
    assert set(filtered["trades"]) == {"train", "validation"}
    assert filtered["exploratory_partial_trades"]["oos"] == original["trades"]["oos"]
    assert filtered["combined_summary"]["LIQUIDATABLE_NET"] is False
    proof = temporal_evidence(filtered)
    assert proof["oos"]["sample_count"] is None
    assert proof["forward"]["sample_count"] is None
    assert proof["forward"]["causal_live_only"] is False
    assert proof["placebos"]["beaten"] is False


def test_replay_reconcilie_conserve_les_resultats():
    evaluation = _evaluation()
    filtered = filtrer_preuve_replay(evaluation)
    assert filtered["combined_summary"] == evaluation["combined_summary"]
    assert filtered["trades"] == evaluation["trades"]
    assert filtered["segments"]["oos"]["coverage"]["status"] == "NO_UNRESOLVED_REJECTION"


def test_replay_canonique_et_resume_reconcilient_les_identites():
    # Données synthétiques pour vérifier le contrat, sans valeur de preuve économique.
    entry = {"event_id": "fixture", "ts_ms": 1000, "coin": "BTC", "direction": 1,
             "action": "ADD", "dir": "Open Long", "vault": "0xA", "taille_usd": 100.0,
             "move_frac": 0.01}
    orders = cluster_metaorders([entry])[0]
    books = [
        {"coin": "BTC", "ts_ms": ts, "bid": bid, "ask": ask, "capacity_usd": 1000.0,
         "bids5": [[bid, 1000.0 / bid]], "asks5": [[ask, 1000.0 / ask]], "source_line": i + 1,
         "causal_observation": True, "connection_id": "fixture", "l2_gap_epoch": 0}
        for i, (ts, bid, ask) in enumerate(((1000, 99.0, 101.0), (61000, 100.0, 102.0),
                                             (361000, 109.0, 111.0)))
    ]
    trades, diagnostics = replay_metaorders(orders, {"BTC": books}, horizon_ms=300000)
    assert len(trades) == 1
    segment = {"summary": summarize(trades), "diagnostics": diagnostics}
    evaluation = _evaluation()
    evaluation["segments"]["oos"] = segment
    evaluation["trades"]["oos"] = trades
    assert filtrer_preuve_replay(evaluation)["coverage_complete"] is True
    trades[0]["trade_id"] = "altered"
    assert filtrer_preuve_replay(evaluation)["segments"]["oos"]["coverage"]["status"] == "UNPROVEN"


def test_identite_partagee_entre_train_et_oos_interdit_la_preuve():
    evaluation = _evaluation()
    evaluation["trades"]["oos"][0]["trade_id"] = "train-0"
    evaluation["segments"]["oos"]["summary"]["trade_ids_sha256"] = hashlib.sha256(
        b"oos-1\ntrain-0"
    ).hexdigest()
    filtered = filtrer_preuve_replay(evaluation)
    for name in ("train", "oos"):
        assert filtered["segments"][name]["coverage"]["unresolved"] == {
            "TRADE_ID_SHARED_ACROSS_SEGMENTS": None
        }
    assert filtered["coverage_complete"] is False


@pytest.mark.parametrize("corruption", ["summary", "missing_trades", "short_trades", "invalid_trade",
                                       "duplicate_id", "digest", "placebo"])
def test_compteurs_reconcilies_avec_positions_et_resume(corruption):
    evaluation = _evaluation()
    if corruption == "summary":
        evaluation["segments"]["oos"]["summary"]["positions_fermees"] = 1
    elif corruption == "missing_trades":
        del evaluation["trades"]["oos"]
    elif corruption == "short_trades":
        evaluation["trades"]["oos"].pop()
    elif corruption == "invalid_trade":
        evaluation["trades"]["oos"][0] = None
    elif corruption == "duplicate_id":
        evaluation["trades"]["oos"][0]["trade_id"] = "oos-1"
    elif corruption == "digest":
        evaluation["segments"]["oos"]["summary"]["trade_ids_sha256"] = "0" * 64
    else:
        evaluation["placebo_inverted_oos"]["summary"]["positions_fermees"] = True
    filtered = filtrer_preuve_replay(evaluation)
    assert filtered["coverage_complete"] is False
    assert filtered["combined_summary"]["LIQUIDATABLE_NET"] is False
    assert preuve_temporelle_couverte(filtered)["oos"]["sample_count"] is None


def test_train_incomplet_interdit_aussi_la_preuve_oos_forward():
    evaluation = _evaluation()
    evaluation["segments"]["train"]["diagnostics"]["STALE_OR_MISSING_EXIT_BOOK"] = 1
    filtered = filtrer_preuve_replay(evaluation)
    assert filtered["coverage_complete"] is False
    proof = preuve_temporelle_couverte(filtered)
    assert proof["oos"]["sample_count"] is None
    assert proof["forward"]["liquidatable_net"] is False
    assert proof["placebos"]["beaten"] is False


def test_segments_manquants_refuses_et_placebo_absent_non_probant():
    evaluation = _evaluation()
    del evaluation["placebo_inverted_oos"]
    assert filtrer_preuve_replay(evaluation)["placebo_inverted_oos"]["summary"]["LIQUIDATABLE_NET"] is False
    del evaluation["segments"]["forward"]
    with pytest.raises(ValueError, match="segments"):
        filtrer_preuve_replay(evaluation)
