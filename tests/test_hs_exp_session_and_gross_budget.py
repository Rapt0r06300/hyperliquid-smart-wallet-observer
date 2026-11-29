from __future__ import annotations

import json
from pathlib import Path

from hl_observer.experimental import moteur_paper as MP


def _signal(moteur: str, *, notional: float, coin: str = "ETH") -> MP.Signal:
    return MP.Signal(
        moteur=moteur,
        coin=coin,
        sens=1,
        type_pnl="dislocation" if moteur == "cross_venue" else "directional",
        notional_usd=notional,
        prix_entree=100.0,
        cout_entree_bps=5.0,
        edge_estime_bps=20.0,
        ts_signal_ms=1_000_000.0,
        pnl_attendu_usd=1.0,
    )


def test_cross_venue_open_records_per_leg_and_gross_exposure(tmp_path: Path) -> None:
    store = {"mode": MP.MODE, "ouvertes": {}}
    sig = _signal("cross_venue", notional=50.0)
    ok, reason = MP.admettre(sig, store, now_ms=1_000_100.0)
    assert ok is False
    assert reason == "STRATEGY_SCOPE_BLOCKED_CROSS_VENUE_DISLOCATION"
    assert store["ouvertes"] == {}


def test_cross_venue_incoming_budget_counts_both_legs() -> None:
    store = {
        "mode": MP.MODE,
        "ouvertes": {
            "copy_vault:BTC": {"moteur": "copy_vault", "notional_usd": 920.0, "gross_exposure_usd": 920.0}
        },
    }
    sig = _signal("cross_venue", notional=50.0)
    ok, reason = MP.admettre(sig, store, now_ms=1_000_100.0)
    assert ok is False
    assert reason == "STRATEGY_SCOPE_BLOCKED_CROSS_VENUE_DISLOCATION"


def test_resume_separates_current_session_from_lifetime(tmp_path: Path, monkeypatch) -> None:
    sessions = tmp_path / "runtime" / "data" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "COURANTE.json").write_text(json.dumps({"run_id": "run-new"}), encoding="utf-8")
    ledger = tmp_path / MP.LEDGER_RELPATH
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(
        "\n".join([
            json.dumps({"kind": "CLOSE", "strategie": "lead_lag", "session_id": "run-old", "realized_net_pnl_usdc": 8.0}),
            json.dumps({"kind": "CLOSE", "strategie": "lead_lag", "session_id": "run-new", "realized_net_pnl_usdc": 2.0}),
            json.dumps({
                "kind": "OPEN", "position_id": "cv-episode", "strategie": "copy_vault",
                "canonical_strategy": "copy_vault", "type_pnl": "directional",
                "notional_usd": 10.0, "gross_exposure_usd": 10.0,
            }),
            json.dumps({
                "kind": "CLOSE", "position_id": "cv-episode", "strategie": "copy_vault",
                "canonical_strategy": "copy_vault", "type_pnl": "directional",
                "session_id": "run-new", "notional_ferme_usd": 10.0,
                "realized_net_pnl_usdc": -0.5,
            }),
        ]) + "\n",
        encoding="utf-8",
    )
    summary = MP.resume(tmp_path)
    assert summary["session_id"] == "run-new"
    assert summary["realise_total_usd"] == -0.5
    assert summary["realise_session_usd"] == -0.5
    assert summary["realise_lifetime_usd"] == -0.5
    assert summary["par_moteur"]["copy_vault"]["realise_usd"] == -0.5
    assert summary["par_moteur"]["copy_vault"]["realise_lifetime_usd"] == -0.5


def test_new_ledger_rows_always_carry_scope(tmp_path: Path) -> None:
    sessions = tmp_path / "runtime" / "data" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "COURANTE.json").write_text(json.dumps({"run_id": "run-42"}), encoding="utf-8")
    store = {"mode": MP.MODE, "ouvertes": {}}
    MP.ouvrir(_signal("copy_vault", notional=50.0), store, tmp_path, now_ms=1_000_100.0)
    row = json.loads((tmp_path / MP.LEDGER_RELPATH).read_text(encoding="utf-8").splitlines()[0])
    assert row["session_id"] == "run-42"
    assert row["lane"] == "EXP"
    assert row["cohort"] == "EXPERIMENTAL"
    assert row["real_execution"] is False
