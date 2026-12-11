from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from hl_observer.research_parallel.validation import pbo_cscv  # noqa: E402
import validation_recherche as VR  # noqa: E402
from portefeuille_paper import PortefeuillePaper  # noqa: E402
import moteur_execution_prod as MEP  # noqa: E402


def _passing_candidate(**changes):
    candidate = {
        "n": 100,
        "net_median_oos_bps": 6.0,
        "net_moyen_oos_bps": 5.0,
        "holdout_vu": True,
        "pf_oos": 1.5,
        "dsr": 0.97,
        "pbo": 0.1,
        "ic_bas_bps": 1.0,
        "placebo_median_bps": 0.0,
        "stress_survit": True,
        "plateau": True,
        "un_seul_coin_dominant": False,
        "drawdown_borne": True,
        "capacite_non_nulle": True,
        "ledger_reconcilie": True,
        "securite_verte": True,
    }
    candidate.update(changes)
    return candidate


def _mark_receipt(coin: str, price: float, exchange_ts_ms: int, received_at_ms: int) -> dict:
    receipt = {
        "schema_version": "alina.paper.mark-receipt.v1",
        "coin": coin,
        "price": price,
        "exchange_ts_ms": exchange_ts_ms,
        "received_at_ms": received_at_ms,
        "source": "deterministic-test-fixture",
        "payload_sha256": hashlib.sha256(f"{coin}:{price}:{exchange_ts_ms}".encode()).hexdigest(),
    }
    encoded = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    receipt["receipt_sha256"] = hashlib.sha256(encoded.encode()).hexdigest()
    return receipt


def test_pbo_rejects_partially_observed_variant_family_instead_of_truncating():
    result = pbo_cscv({"complete": [1, -1, 1, -1], "short": [-1, 1, -1]})

    assert result["pbo"] is None
    assert result["n_variantes_declares"] == 2
    assert result["variantes_exclues"]["short"] == "BUCKET_COUNT_MISMATCH"


def test_pbo_accepts_date_keyed_buckets_only_when_all_variants_match():
    result = pbo_cscv({
        "a": {"2026-01-01": 2.0, "2026-01-02": -2.0, "2026-01-03": 1.0, "2026-01-04": -1.0},
        "b": {"2026-01-04": -2.0, "2026-01-02": 1.0, "2026-01-01": -1.0, "2026-01-03": 2.0},
    }, s=4)
    missing = pbo_cscv({
        "a": {"2026-01-01": 1.0, "2026-01-02": 2.0},
        "b": {"2026-01-02": 1.0, "2026-01-03": 2.0},
    }, s=2)

    assert result["bucket_ids"] == ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"]
    assert result["alignment"] == "EXACT_DATE_KEYS"
    assert missing["pbo"] is None
    assert missing["motif"] == "dates de buckets non communes"


def test_pbo_identical_variants_are_reported_indistinguishable():
    a = [1.0, -2.0, 3.0, -4.0, 2.0, 1.0, -1.0, 4.0]
    b = list(a)
    forward = pbo_cscv({"leader-a": a, "leader-b": b}, s=4)
    reverse = pbo_cscv({"leader-b": b, "leader-a": a}, s=4)

    assert forward["pbo"] is None
    assert reverse["pbo"] is None
    assert forward["motif"] == reverse["motif"] == "variantes indistinguables"


def test_pbo_keeps_count_and_reasons_for_empty_variants():
    result = pbo_cscv({"measured": [1.0, -1.0, 1.0, -1.0], "no-trade": []}, s=4)

    assert result["pbo"] is None
    assert result["n_variantes_declares"] == 2
    assert result["n_variantes_mesurees"] == 1
    assert result["variantes_exclues"]["no-trade"] == "NO_MEASURABLE_OBSERVATIONS"


def test_required_missing_placebo_cannot_pass_final_paper_gate():
    result = VR.gate(_passing_candidate(placebo_median_bps=None, placebo_requis=True))

    assert result["verdict"] == "DATA_MISSING"
    assert any("placebo" in reason.lower() for reason in result["raisons"])


def test_placebo_can_be_omitted_only_when_protocol_explicitly_says_not_required():
    result = VR.gate(_passing_candidate(placebo_median_bps=None, placebo_requis=False))

    assert result["verdict"] == "PASS_FORWARD_PAPER"
    assert "placebo_non_requis_par_protocole" in result["raisons_informatives"]


def test_intermediate_mark_drawdown_is_durable_even_after_rebound_and_close():
    portfolio = PortefeuillePaper(100.0, levier=1.0)
    assert portfolio.ouvrir("position", coin="BTC", sens=1, notional=100.0, prix=100.0, ts_ms=1)
    assert portfolio.marquer({"BTC": 50.0}, recus={"BTC": _mark_receipt("BTC", 50.0, 2, 3)})["appliques"] == 1
    assert portfolio.marquer({"BTC": 100.0}, recus={"BTC": _mark_receipt("BTC", 100.0, 4, 5)})["appliques"] == 1
    assert portfolio.fermer("position", prix=100.0, ts_ms=6).get("refus") is None

    report = portfolio.reconcilier()

    assert report["coherent"] is True
    assert report["drawdown_usd"] == 50.0


def test_walk_forward_exposes_the_latest_remainder_in_oos_ids():
    episodes = [{"episode_id": f"e{i}", "ts_ms": i * 1000, "net_bps": 999.0 if i >= 15 else 0.0}
                for i in range(17)]

    report = VR.walk_forward(episodes, k=4, embargo_ms=0)

    assert "e15" in report["oos_episode_ids"]
    assert "e16" in report["oos_episode_ids"]
    assert report["n_non_evalues_fin"] == 0


def test_stationary_bootstrap_wraps_at_end_instead_of_truncating_block():
    class FixedRng:
        def __init__(self):
            self.started = False

        def randrange(self, size):
            if not self.started:
                self.started = True
                return size - 1
            return 0

        @staticmethod
        def random():
            return 0.99

    indices = VR._stationary_indices(5, 5, FixedRng())

    assert indices == [4, 0, 1, 2, 3]


def _execution_episode(**changes):
    episode = {
        "episode_id": "fee-test",
        "coin": "BTC",
        "ts_ms": 1_000.0,
        "latence_ms": 0.0,
        "bid": 99.9,
        "ask": 100.1,
        "asks": [[100.1, 10.0]],
        "bids": [[99.9, 10.0]],
        "fwd_bid": {10: 100.0},
        "fwd_ask": {10: 100.2},
    }
    episode.update(changes)
    return episode


def test_unknown_fee_profile_is_not_silently_substituted():
    result = MEP.evaluer_episode(_execution_episode(), sens=1, horizon_ms=10, profil="typo-profile")

    assert result["status"] == "UNMEASURABLE"
    assert result["reason"] == "FEE_PROFILE_UNKNOWN"
    assert result["net_bps"] is None
    assert result["promotable"] is False


def test_unverified_fee_fallback_is_labelled_stress_only_and_not_promotable():
    result = MEP.evaluer_episode(_execution_episode(), sens=1, horizon_ms=10)

    assert result["status"] == "OK"
    assert result["fee_evidence_status"] == "STRESS_SCENARIO_ONLY"
    assert result["fee_provenance"]["entry"]["profile"] == MEP.PROFIL_DEFAUT
    assert result["fee_provenance"]["entry"]["source_date"] == MEP.PROFILS_FRAIS[MEP.PROFIL_DEFAUT]["date"]
    assert result["economic_proof_admissible"] is False


def test_unproven_user_fee_values_are_never_reported_as_exact():
    result = MEP.evaluer_episode(
        _execution_episode(user_fee_in_bps=1.0, user_fee_out_bps=1.0), sens=1, horizon_ms=10
    )

    assert result["status"] == "OK"
    assert result["fee_evidence_status"] == "USER_RATE_UNVERIFIED"
    assert result["fee_provenance"]["entry"]["basis"] == "UNVERIFIED_EPISODE_FIELD"
    assert result["economic_proof_admissible"] is False

