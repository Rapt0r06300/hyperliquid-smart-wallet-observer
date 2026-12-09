"""Offline positive and negative checks for frozen PAPER receipts."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace

from hl_observer.backtesting import copy_vault_live_forward_receipt as receipt
from hl_observer.simulation.economic_freeze_registry import parameter_hash


def _case():
    parameters = {"min_consensus_wallets": 3, "min_dominance_ratio": 0.72}
    digests = {name: "a" * 64 for name in receipt._REQUIRED_DIGEST_FIELDS}
    digests["parameters_sha256"] = parameter_hash(parameters)
    active = {"candidate_id": "candidate-a", **digests}
    return parameters, digests, active


def _summary(attribution):
    context = {"copy_vault_frozen_candidate": attribution} if attribution else {}
    row = {"accepted": True, "evidence_hash": "evidence", "decision_context": context}
    summary = SimpleNamespace(paper_only=True, real_execution=False,
                              decisions=(SimpleNamespace(decision_context=context),))
    summary.as_dict = lambda: {"decisions": [row], "accepted_count": 1}
    return summary


def _emit(root, summary, active):
    return receipt.emit_direct_live_paper_receipt(
        root, **active, frozen_at_ms=1000, paper_summary=summary,
        observation_timestamps_ms=[1100], now_ms=1200,
    )


def test_even_the_direct_issuer_refuses_unbound_decisions():
    _, _, active = _case()
    for note in (None, {**active, "candidate_id": "candidate-b"}):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            try:
                _emit(root, _summary(note), active)
            except ValueError as exc:
                assert str(exc) == "LIVE_FORWARD_FROZEN_CANDIDATE_NOT_APPLIED"
            else:
                raise AssertionError("an unbound decision was accepted")
            assert not root.joinpath(*receipt.LIVE_FORWARD_LEDGER_RELPATH).exists()


def test_v2_receipt_verifies_only_exact_frozen_parameters_and_time():
    parameters, digests, active = _case()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        row = _emit(root, _summary(active), active)
        proof = {**digests, "candidate_id": "candidate-a", "forward_observation_receipt": row,
                 "forward": {"observed_live": True, "observation_mode": "DIRECT_LIVE_PAPER",
                             "receipt_sha256": row["receipt_sha256"]},
                 "selected_candidate": {"freeze": {"campaign_id": "candidate-a",
                                                    "frozen_at_ms": 1000, "parameters": parameters,
                                                    "parameters_sha256": digests["parameters_sha256"]}}}
        assert receipt.verify_direct_live_paper_receipt(proof, root=root, now_ms=1201)
        for changes in ({"frozen_at_ms": 999}, {"parameters": {"min_consensus_wallets": 2}}):
            altered = copy.deepcopy(proof)
            altered["selected_candidate"]["freeze"].update(changes)
            assert not receipt.verify_direct_live_paper_receipt(altered, root=root, now_ms=1201)
