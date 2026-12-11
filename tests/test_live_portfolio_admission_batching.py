from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

import champions_continue as CH  # noqa: E402
import forward_portefeuille as FPF  # noqa: E402
import pipeline_recherche as PL  # noqa: E402
import portefeuille_global as PG  # noqa: E402
import recherche_continue as RC  # noqa: E402
import registre_candidats_live as RCL  # noqa: E402
import moteur_execution_prod as MEP  # noqa: E402


def _prepare(tmp_path: Path, *, include_second=True) -> list[dict]:
    candidates = [
        {"trial_id": "c2", "direction": 1, "horizon_ms": 10, "coin": "BTC"},
        {"trial_id": "c1", "direction": 1, "horizon_ms": 10, "coin": "BTC"},
    ]
    if not include_second:
        candidates = [candidate for candidate in candidates if candidate["trial_id"] == "c1"]
    for candidate in candidates:
        CH.enregistrer_candidat(tmp_path, candidate)
    reg = RCL.RegistreCandidatsLive(tmp_path)
    reg.figer("c1", freeze_exchange_ts=999.0, meta={"coin": "BTC", "direction": 1, "horizon_ms": 10})
    if include_second:
        reg.figer("c2", freeze_exchange_ts=1000.0, meta={"coin": "BTC", "direction": 1, "horizon_ms": 10})
    campaign_dir = tmp_path / "campagnes" / "camp-0001"
    result_dir = campaign_dir / "resultats"
    result_dir.mkdir(parents=True)
    verdicts = [{"trial_id": item["trial_id"], "verdict": "PASS_PRE_FORWARD"} for item in candidates]
    (result_dir / "final_verdicts.json").write_text(json.dumps(verdicts), encoding="utf-8")
    return candidates


def _episodes():
    return [
        {"episode_id": "early", "coin": "BTC", "ts_ms": 1000.0, "price": 100.0},
        {"episode_id": "late", "coin": "BTC", "ts_ms": 1001.0, "price": 101.0},
    ]


def _install_deterministic_evaluators(monkeypatch):
    monkeypatch.setattr(PL, "nets_exact", lambda episodes, **_kw: [
        {"status": "OK", "promotable": True, "exit_source": "FWD_BOOK", "net_bps": 1.0}
        for _episode in episodes
    ])

    def evaluate(episode, *, sens, horizon_ms, notional_usd):
        price = episode["price"]
        return {"status": "OK", "promotable": True, "exit_source": "FWD_BOOK",
                "entry_ts": episode["ts_ms"], "exit_ts": episode["ts_ms"] + horizon_ms,
                "entry_px": price, "exit_px": price + 1.0,
                "filled_notional_usd": notional_usd, "filled_quantity": notional_usd / price,
                "quantity_verified": True, "requested_notional_usd": notional_usd,
                "fees_bps": 0.0, "slippage_bps": 0.0, "impact_bps": 0.0,
                "funding_bps": 0.0, "latency_bps": 0.0}

    monkeypatch.setattr(MEP, "evaluer_episode", evaluate)


def test_live_candidates_share_one_chronological_portfolio_queue(monkeypatch, tmp_path):
    _prepare(tmp_path)
    _install_deterministic_evaluators(monkeypatch)
    calls = []
    original_simulate = FPF.simuler

    def record_batch(candidates, corpus, **kwargs):
        calls.append([candidate["trial_id"] for candidate in candidates])
        return original_simulate(candidates, corpus, **kwargs)

    monkeypatch.setattr(FPF, "simuler", record_batch)
    result = RC._suivi_candidats_live(tmp_path, _episodes())

    ledger_path = tmp_path / "global_portfolio" / "ledger.jsonl"
    events = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    opens = [event for event in events if event["type"] == "OPEN"]
    assert calls == [["c1", "c2"]]
    assert len(opens) == 1
    assert opens[0]["position_id"].startswith("c1:")
    assert opens[0]["ts_ms"] == pytest.approx(1000.0)
    assert result["n_candidats"] == 2
    assert PG.PortefeuilleGlobal(tmp_path / "global_portfolio").levier == pytest.approx(1.0)


def test_registry_progress_is_published_only_after_durable_portfolio_decision(monkeypatch, tmp_path):
    _prepare(tmp_path, include_second=False)
    _install_deterministic_evaluators(monkeypatch)
    original_follow = RCL.RegistreCandidatsLive.suivre
    interrupted = {"done": False}

    def interrupt_before_registry_commit(self, *args, **kwargs):
        if not interrupted["done"]:
            interrupted["done"] = True
            raise OSError("simulated registry checkpoint failure")
        return original_follow(self, *args, **kwargs)

    monkeypatch.setattr(RCL.RegistreCandidatsLive, "suivre", interrupt_before_registry_commit)
    first = RC._suivi_candidats_live(tmp_path, _episodes())
    assert "erreur" in first
    ledger_path = tmp_path / "global_portfolio" / "ledger.jsonl"
    before = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert sum(event["type"] == "OPEN" for event in before) == 1

    monkeypatch.setattr(RCL.RegistreCandidatsLive, "suivre", original_follow)
    recovered = RC._suivi_candidats_live(tmp_path, _episodes())
    after = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]

    assert "erreur" not in recovered
    assert sum(event["type"] == "OPEN" for event in after) == 1
    assert sum(event["type"] == "CLOSE" for event in after) == 0
    registry = RCL.RegistreCandidatsLive(tmp_path)
    assert registry.identites_deja_vues("c1") == {"early", "late"}
    decisions = [row for row in registry._identity_events["c1"] if row.get("portfolio_decision")]
    assert len(decisions) == 2
    assert {row["portfolio_decision"] for row in decisions} <= {
        "ADMITTED", "ALREADY_ADMITTED", "REFUSED"
    }
    assert any(row["portfolio_decision"] == "ALREADY_ADMITTED" for row in decisions)
    assert any(row["portfolio_decision"] == "REFUSED" for row in decisions)


def test_registry_identity_decision_survives_reload_and_hash_verification(tmp_path):
    _prepare(tmp_path, include_second=False)
    reg = RCL.RegistreCandidatsLive(tmp_path)
    reg.suivre(
        "c1", paires=[("event-1", 2.5)],
        decisions={"event-1": {"status": "REFUSED", "reason": "CAPITAL_INSUFFICIENT",
                                "signal_id": "a" * 64,
                                "fee_evidence_status": "STRESS_SCENARIO_ONLY",
                                "economic_proof_admissible": False}},
        require_decision=True,
    )

    reopened = RCL.RegistreCandidatsLive(tmp_path)
    assert reopened.identity_journal_valid is True
    assert reopened._identity_events["c1"][0]["portfolio_decision"] == "REFUSED"
    assert reopened._identity_events["c1"][0]["portfolio_reason"] == "CAPITAL_INSUFFICIENT"
    assert reopened._identity_events["c1"][0]["signal_id"] == "a" * 64
    assert reopened._identity_events["c1"][0]["fee_evidence_status"] == "STRESS_SCENARIO_ONLY"
    assert reopened._identity_events["c1"][0]["economic_proof_admissible"] is False

    identity_path = reopened.identity_path
    record = json.loads(identity_path.read_text(encoding="utf-8").splitlines()[0])
    record["portfolio_decision"] = "ADMITTED"
    identity_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    corrupted = RCL.RegistreCandidatsLive(tmp_path)
    assert corrupted.identity_journal_valid is False


def test_live_admission_rejects_persisted_non_contract_leverage(tmp_path):
    _prepare(tmp_path)
    state_dir = tmp_path / "global_portfolio"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "state.json").write_text(json.dumps({"capital_initial": 100.0, "levier": 3.0}),
                                           encoding="utf-8")

    result = RC._suivi_candidats_live(tmp_path, _episodes())
    assert result["erreur"] == "PAPER_CONTRACT_MISMATCH:strict"
