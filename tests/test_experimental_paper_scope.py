from __future__ import annotations

import json
import time

import pytest

from hl_observer.contrat_paper import PAPER_EQUITY_USD
from hl_observer.experimental import moteur_paper as MP


def _signal(**overrides: object) -> MP.Signal:
    values = {
        "moteur": "copy_vault",
        "coin": "ETH",
        "sens": 1,
        "type_pnl": "directional",
        "notional_usd": 50.0,
        "prix_entree": 100.0,
        "cout_entree_bps": 4.0,
        "edge_estime_bps": 20.0,
        "ts_signal_ms": 10_000.0,
        "pnl_attendu_usd": 1.0,
    }
    values.update(overrides)
    return MP.Signal(**values)


def test_copy_vault_capital_limits_use_canonical_paper_contract() -> None:
    assert MP.BUDGET_TOTAL_USD == PAPER_EQUITY_USD
    assert MP.LIMITES["copy_vault"]["max_notional_usd"] == PAPER_EQUITY_USD


def test_copy_vault_cannot_materialize_funding_carry(tmp_path):
    signal = _signal(type_pnl="funding_carry")
    store = MP.charger_store(tmp_path)

    accepted, reason = MP.admettre(signal, store, now_ms=11_000.0, root=tmp_path)

    assert accepted is False
    assert reason == "STRATEGY_SCOPE_BLOCKED_NON_DIRECTIONAL_COPY_VAULT"
    with pytest.raises(ValueError, match="STRATEGY_SCOPE_BLOCKED"):
        MP.ouvrir(signal, store, tmp_path, now_ms=11_000.0)
    assert store["ouvertes"] == {}
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


@pytest.mark.parametrize("moteur", ["lead_lag", "cross_venue"])
def test_direct_writer_cannot_bypass_family_scope(tmp_path, moteur):
    signal = _signal(moteur=moteur, type_pnl="directional")
    store = MP.charger_store(tmp_path)

    with pytest.raises(ValueError, match="STRATEGY_SCOPE_BLOCKED"):
        MP.ouvrir(signal, store, tmp_path, now_ms=11_000.0)

    assert store["ouvertes"] == {}
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


@pytest.mark.parametrize("writer", ["close", "reduce", "two_leg_close"])
def test_exit_writers_cannot_materialize_disabled_family_pnl(tmp_path, writer):
    position = {
        "id": "cross_venue:ETH", "position_id": "legacy-position", "moteur": "cross_venue",
        "coin": "ETH", "type_pnl": "dislocation", "sens": 1, "notional_usd": 20.0,
        "gross_exposure_usd": 40.0, "prix_entree": 100.0,
    }
    store = {"mode": MP.MODE, "ouvertes": {position["id"]: position}}
    with pytest.raises(ValueError, match="DISABLED_BY_SCOPE"):
        if writer == "close":
            MP.sortir(position, store, tmp_path, prix_sortie=101.0,
                      cout_sortie_bps=1.0, raison="TEST", now_ms=12_000.0)
        elif writer == "reduce":
            MP.reduire(position, store, tmp_path, notional_ferme_usd=10.0,
                       notional_residuel_usd=10.0, realized_usd=0.0, prix_sortie=101.0,
                       cout_sortie_bps=1.0, raison="TEST", now_ms=12_000.0)
        else:
            MP.sortir_deux_jambes(position, store, tmp_path, jambes=[], raison="TEST", now_ms=12_000.0)

    assert store["ouvertes"][position["id"]] is position
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


def test_entry_cost_is_reserved_inside_100_usd_gross_cap(tmp_path):
    signal = _signal(notional_usd=PAPER_EQUITY_USD, cout_entree_bps=4.0)
    store = MP.charger_store(tmp_path)

    accepted, reason = MP.admettre(signal, store, now_ms=11_000.0, root=tmp_path)

    assert accepted is False
    assert reason == "BUDGET_GLOBAL_DEPASSE"


def test_direct_writer_rechecks_staleness_before_creating_ledger(tmp_path):
    signal = _signal(ts_signal_ms=1_000.0)
    store = MP.charger_store(tmp_path)

    with pytest.raises(ValueError, match="SIGNAL_PERIME"):
        MP.ouvrir(signal, store, tmp_path, now_ms=1_000_000.0)

    assert store["ouvertes"] == {}
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


def test_realized_loss_reduces_available_copy_vault_capital(tmp_path):
    ledger = tmp_path / MP.LEDGER_RELPATH
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(
        "\n".join([
            json.dumps({"kind": "OPEN", "position_id": "loss-1", "strategie": "copy_vault",
                        "canonical_strategy": "copy_vault", "type_pnl": "directional",
                        "notional_usd": 50.0, "gross_exposure_usd": 50.0}),
            json.dumps({"kind": "CLOSE", "position_id": "loss-1", "strategie": "copy_vault",
                        "canonical_strategy": "copy_vault", "type_pnl": "directional",
                        "notional_ferme_usd": 50.0, "realized_net_pnl_usdc": -25.0}),
        ]) + "\n",
        encoding="utf-8",
    )
    signal = _signal(notional_usd=75.0, cout_entree_bps=0.0)
    store = MP.charger_store(tmp_path)

    accepted, reason = MP.admettre(signal, store, now_ms=11_000.0, root=tmp_path)

    assert accepted is True
    assert reason is None
    too_large = _signal(coin="BTC", notional_usd=75.01, cout_entree_bps=0.0)
    accepted, reason = MP.admettre(too_large, store, now_ms=11_000.0, root=tmp_path)
    assert accepted is False
    assert reason == "BUDGET_GLOBAL_DEPASSE"


def test_corrupt_economic_ledger_fails_closed_for_new_admission(tmp_path):
    ledger = tmp_path / MP.LEDGER_RELPATH
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text('{truncated\n', encoding="utf-8")

    accepted, reason = MP.admettre(
        _signal(), MP.charger_store(tmp_path), now_ms=11_000.0, root=tmp_path
    )

    assert accepted is False
    assert reason == "CAPITAL_LEDGER_UNTRUSTED"


def test_legacy_family_realized_pnl_is_not_in_copy_vault_summary(tmp_path):
    ledger = tmp_path / MP.LEDGER_RELPATH
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(
        "\n".join([
            json.dumps({"kind": "CLOSE", "strategie": "cross_venue", "realized_net_pnl_usdc": 12.0}),
            json.dumps({"kind": "OPEN", "position_id": "cv-1", "strategie": "copy_vault",
                        "canonical_strategy": "copy_vault", "type_pnl": "directional",
                        "notional_usd": 10.0, "gross_exposure_usd": 10.0}),
            json.dumps({"kind": "CLOSE", "position_id": "cv-1", "strategie": "copy_vault",
                        "canonical_strategy": "copy_vault", "type_pnl": "directional",
                        "notional_ferme_usd": 10.0, "realized_net_pnl_usdc": -1.5}),
        ]) + "\n",
        encoding="utf-8",
    )

    summary = MP.resume(tmp_path)

    assert summary["realise_total_usd"] == -1.5
    assert summary["realise_lifetime_usd"] == -1.5
    assert summary["capital_status"] == "TRUSTED"
    assert set(summary["par_moteur"]) == {"copy_vault"}
    assert summary["par_moteur"]["copy_vault"]["realise_lifetime_usd"] == -1.5


def test_runner_refuses_requested_disabled_engine_without_calling_its_adapter(tmp_path, monkeypatch):
    from hl_observer.experimental import runner

    called = []
    monkeypatch.setattr(runner, "COLLECTEURS", {"cross_venue": lambda *a, **k: called.append(True)})

    result = runner.tick(tmp_path, now_ms=20_000.0, moteurs=("cross_venue",), lecteur_l2=object())

    assert called == []
    assert result["ouvertures"] == []
    assert result["metriques_cross_venue"] == {"status": "DISABLED_BY_SCOPE", "family": "cross_venue_dislocation"}
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


def test_runner_reports_writer_boundary_recheck_without_aborting_tick(tmp_path, monkeypatch):
    from hl_observer.experimental import runner

    monkeypatch.setattr(
        runner, "COLLECTEURS",
        {"copy_vault": lambda *args, **kwargs: ([_signal(ts_signal_ms=20_000.0)], [])},
    )
    monkeypatch.setattr(
        MP, "ouvrir",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("PAPER_ADMISSION_REFUSED:BUDGET_GLOBAL_DEPASSE")),
    )

    result = runner.tick(tmp_path, now_ms=20_000.0, moteurs=("copy_vault",))

    assert result["ouvertures"] == []
    assert result["refus_par_motif_ce_tick"]["PAPER_WRITER_RECHECK_REFUSED"] == 1
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


def test_unmatched_open_ledger_fails_closed_for_capital_and_summary(tmp_path):
    ledger = tmp_path / MP.LEDGER_RELPATH
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(json.dumps({
        "kind": "OPEN", "position_id": "orphan-open", "strategie": "copy_vault",
        "canonical_strategy": "copy_vault", "type_pnl": "directional",
        "notional_usd": 80.0, "gross_exposure_usd": 80.0,
    }) + "\n", encoding="utf-8")

    accepted, reason = MP.admettre(_signal(), MP.charger_store(tmp_path), now_ms=11_000.0, root=tmp_path)
    summary = MP.resume(tmp_path)

    assert accepted is False and reason == "CAPITAL_LEDGER_STATE_MISMATCH"
    assert summary["capital_status"] == "CAPITAL_LEDGER_STATE_MISMATCH"
    assert summary["realise_total_usd"] is None
    assert summary["capital_reconciliation"]["reason"] == "LEDGER_STORE_OPEN_SET_MISMATCH"


def test_concurrent_runner_tick_skips_without_reading_or_writing_state(tmp_path, monkeypatch):
    from hl_observer.alerts.durability import SingleWriterFileLock
    from hl_observer.experimental import runner

    called = []
    monkeypatch.setattr(runner, "COLLECTEURS", {"copy_vault": lambda *a, **k: called.append(True)})
    lock_path = tmp_path / "runtime" / "data" / "experimental_paper_tick.lock"

    with SingleWriterFileLock(lock_path):
        result = runner.tick(tmp_path, now_ms=20_000.0, moteurs=("copy_vault",))

    assert called == []
    assert result["tick_status"] == "SKIPPED_WRITER_ACTIVE"
    assert result["real_execution"] is False
    assert not (tmp_path / MP.STATUS_RELPATH).exists()


def test_runner_stops_before_position_management_on_ledger_store_mismatch(tmp_path, monkeypatch):
    from hl_observer.experimental import runner

    store = MP.charger_store(tmp_path)
    position = MP.ouvrir(_signal(), store, tmp_path, now_ms=10_000.0)
    MP.sauver_store(tmp_path, store)
    MP.sortir(position, store, tmp_path, prix_sortie=101.0, cout_sortie_bps=4.0,
              raison="SIMULATED_CRASH_WINDOW", now_ms=11_000.0)
    monkeypatch.setattr(runner, "_gerer_sorties", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("must stop before retrying the close")))

    result = runner.tick(tmp_path, now_ms=12_000.0, moteurs=("copy_vault",))

    assert result["tick_status"] == "BLOCKED_LEDGER_STATE_MISMATCH"
    assert result["resume"]["capital_status"] == "CAPITAL_LEDGER_STATE_MISMATCH"
    assert result["ouvertures"] == [] and result["fermetures"] == []
    assert (tmp_path / MP.STATUS_RELPATH).is_file()


def test_exit_manager_preserves_but_does_not_advance_legacy_family_position(tmp_path, monkeypatch):
    from hl_observer.experimental import runner

    legacy_position = {
        "id": "cross_venue:BTC", "moteur": "cross_venue", "type_pnl": "dislocation",
        "coin": "BTC", "notional_usd": 50.0, "gross_exposure_usd": 100.0,
    }
    store = {"mode": MP.MODE, "ouvertes": {legacy_position["id"]: legacy_position}}
    monkeypatch.setattr(runner, "_marks_cross_venue", lambda *_: (_ for _ in ()).throw(AssertionError("legacy data read")))

    assert runner._gerer_sorties(store, tmp_path, now_ms=50_000.0) == []
    assert store["ouvertes"][legacy_position["id"]] == legacy_position
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


def test_experimental_dashboard_projects_copy_vault_only(tmp_path, monkeypatch):
    from hl_observer.ui import dashboard_v2

    fake_file = tmp_path / "a" / "b" / "c" / "dashboard_v2.py"
    monkeypatch.setattr(dashboard_v2, "__file__", str(fake_file))
    data_dir = tmp_path / "runtime" / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "experimental_paper_v2_status.json").write_text(json.dumps({
        "ts": time.time(),
        "positions": [
            {"moteur": "copy_vault", "type_pnl": "directional", "coin": "BTC", "mtm_usd": -0.2},
            {"moteur": "cross_venue", "type_pnl": "dislocation", "coin": "ETH", "mtm_usd": 4.0},
        ],
        "resume": {
            "par_moteur": {
                "copy_vault": {"positions": 1, "realise_session_usd": -0.1},
                "cross_venue": {"positions": 1, "realise_session_usd": 40.0},
            },
            "realise_total_usd": 39.9,
        },
        "realise_total_usd": 39.9,
        "mtm_total_usd": 3.8,
        "metriques_cross_venue": {"status": "ACTIVE"},
        "premier_signal": {"moteur": "cross_venue", "type_pnl": "dislocation"},
    }), encoding="utf-8")
    endpoint = next(route.endpoint for route in dashboard_v2.create_dashboard_v2_router().routes
                    if route.path == "/v2/experimental")

    payload = json.loads(endpoint().body)

    assert payload["strategy_scope"] == "COPY_VAULT_ONLY"
    assert payload["economic_authority"] is False
    assert [position["coin"] for position in payload["positions"]] == ["BTC"]
    assert payload["positions_ouvertes"] == 1
    assert payload["realise_total_usd"] == -0.1
    assert payload["mtm_total_usd"] == -0.2
    assert payload["legacy_positions_excluded"] == 1
    assert payload["metriques_cross_venue"]["status"] == "DISABLED_BY_SCOPE"
    assert payload["premier_signal"] is None
