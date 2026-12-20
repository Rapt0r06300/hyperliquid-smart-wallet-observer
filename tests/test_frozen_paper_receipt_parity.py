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


def _summary(attribution, timestamp=1100):
    context = {"copy_vault_frozen_candidate": attribution} if attribution else {}
    row = {"accepted": True, "evidence_hash": "evidence", "decision_context": context,
           "decision_timestamp_ms": timestamp}
    summary = SimpleNamespace(paper_only=True, real_execution=False,
                              decisions=(SimpleNamespace(decision_context=context, evidence_hash="evidence",
                                                         decision_timestamp_ms=timestamp),))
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


def test_v2_decision_receipt_cannot_prove_unrelated_daily_pnl():
    from datetime import UTC, datetime

    from hl_observer.backtesting import copy_vault_local_lab as lab

    parameters, digests, active = _case()
    # 9/12/2026 : le labo exige l'empreinte RÉELLE du moteur (4a3235a2, 30/11). Avec « a » * 64, ce test butait sur la
    # première garde (reçu non authentifié) et ne vérifiait jamais celle qu'il vise : le reçu authentifié ne prouve pas
    # un PnL quotidien qui ne lui est pas lié.
    moteur = lab._campaign_engine_source_sha256(lab._load_pipeline())
    digests["engine_source_sha256"] = active["engine_source_sha256"] = moteur
    now = int(datetime.now(UTC).timestamp() * 1000)
    frozen_at = now - 60_000
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        row = receipt.emit_direct_live_paper_receipt(
            root, **active, frozen_at_ms=frozen_at, paper_summary=_summary(active, now - 1000),
            observation_timestamps_ms=[now - 1000], now_ms=now,
        )
        segment_flags = {"eligible": True, "heldout_evaluated": True, "retuned_on_heldout": False}
        result = {
            **digests, "status": "PROVEN", "economically_proven": True,
            "heldout_evaluated": True, "data_complete": True, "paper_capital_usd": 100,
            "paper_read_only": True, "real_execution": False,
            "validation": dict(segment_flags), "oos": dict(segment_flags),
            "forward_observation_receipt": row,
            "forward": {
                **segment_flags, "observed_live": True, "observation_mode": "DIRECT_LIVE_PAPER",
                "receipt_sha256": row["receipt_sha256"],
                "calendar_day_statistics": {
                    "status": "MEASURABLE", "calendar_day_count": 1,
                    "calendar_day_starts_ms": [((frozen_at // 86_400_000) - 1) * 86_400_000],
                    "calendar_day_net_pnl_usd_exact_decimal": ["9.99"],
                },
            },
            "selected_candidate": {"freeze": {
                "campaign_id": active["candidate_id"], "frozen_at_ms": frozen_at,
                "parameters": parameters, "parameters_sha256": digests["parameters_sha256"],
            }},
        }
        assert receipt.verify_direct_live_paper_receipt(result, root=root, now_ms=now)
        assert not lab._has_complete_economic_proof(result, root=root)
        assert lab._forward_economic_proof_block_reason(result, root=root) == (
            "PAPER_FORWARD_SETTLED_PNL_NOT_BOUND_TO_RECEIPT"
        )
        assert lab._forward_economic_proof_block_reason(result) == (
            "NO_AUTHENTICATED_LIVE_FORWARD_PAPER_RECEIPT"
        )
