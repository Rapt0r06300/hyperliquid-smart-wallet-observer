"""Metagraphe parfait: endpoint equity_history réel + page qui le consomme."""

from __future__ import annotations

from types import SimpleNamespace

from hl_observer.ui.dashboard_v2 import create_dashboard_v2_router


def _endpoint(name):
    router = create_dashboard_v2_router()
    return next(r.endpoint for r in router.routes if r.path == name)


def test_page_uses_real_history_endpoint_and_smoothing():
    html = _endpoint("/v2")().body.decode("utf-8")
    assert "/v2/equity_history" in html          # metagraphe branché sur la vraie courbe
    assert "smoothPath" in html                   # courbe lissée (Catmull-Rom -> Bézier)
    assert "base = equity départ" in html         # ligne de base profit/perte
    assert "EQUITY //" in html   # panneau courbe (ex-"METAGRAPHE", renomme a la refonte /v2)


def test_metagraph_ne_projette_jamais_un_pnl_cote_navigateur():
    """Le navigateur trace les mesures serveur/ledger, sans extrapoler entre deux polls."""
    html = _endpoint("/v2")().body.decode("utf-8")

    assert "var nr=pts.length;" in html
    assert "var solide=smoothPath(xy);" in html
    assert "nr<pts.length" not in html
    assert "Aucune extrapolation client" in html


def _isolate_persisted_store(monkeypatch, points=()):
    """Inject persisted observations; never read a user's runtime files in a test."""
    monkeypatch.setattr(
        "hl_observer.runtime.equity_history_store.read_equity_points",
        lambda max=600, runtime_data_dir=None: list(points),
    )


def _req(root=None):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        ui_state=None, project_root=root)))


def _appel(root, monkeypatch, points=()):
    import json
    _isolate_persisted_store(monkeypatch, points)
    ep = _endpoint("/v2/equity_history")
    return json.loads(ep(_req(root), max=600).body.decode("utf-8"))


def test_equity_history_sert_uniquement_des_points_copy_vault_et_tagues(tmp_path, monkeypatch):
    import json as _json
    from hl_observer.funding.carry_positions_store import LEDGER_RELPATH
    p = tmp_path / LEDGER_RELPATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_json.dumps({"kind": "CLOSE", "mode": "LIVE", "ts_ms": 1000,
                              "realized_net_pnl_usdc": -50.0, "strategie": "arbitrage"}) + "\n",
                 encoding="utf-8")
    point = {"t": 2000, "equity": 101.5, "pnl": 1.5, "strategy_family": "copy_vault",
             "starting_equity_usdt": 100.0, "accounting_status": "MEASURABLE"}
    payload = _appel(tmp_path, monkeypatch, points=[point])
    assert payload["status"] == "MEASURED_PAPER"
    assert payload["count"] == 1 and payload["points"] == [point]
    assert payload["data_scope"] == "COPY_VAULT_ONLY"
    assert payload["legacy_sources_included"] is False
    assert payload["economics_certified"] is False
    assert payload["read_only"] is True and payload["real_execution"] is False


def test_equity_history_sans_provenance_legacy_est_non_mesurable(tmp_path, monkeypatch):
    point = {"t": 1000, "equity": 950.0, "pnl": -50.0}
    payload = _appel(tmp_path, monkeypatch, points=[point])
    assert payload["status"] == "UNMEASURABLE"
    assert payload["reason"] == "UNSCOPED_EQUITY_HISTORY"
    assert payload["points"] == []
    assert payload["data_scope"] == "COPY_VAULT_ONLY"


def test_equity_history_sur_un_projet_vide_est_honnete(tmp_path, monkeypatch):
    payload = _appel(tmp_path, monkeypatch)
    assert payload["status"] == "MORE_DATA"
    assert payload["points"] == [] and payload["count"] == 0
    assert payload["read_only"] is True


def test_le_pnl_principal_ne_reutilise_pas_le_pnl_legacy_carry():
    html = _endpoint("/v2")().body.decode("utf-8")
    assert "source unique : /api/simulation/status" in html
    assert "window._legacyCarryDisabled=true" in html
    assert "DISABLED_BY_SCOPE" in html
    assert "livre principal — Copy-Vault uniquement" in html


def test_l_axe_du_temps_ne_peut_pas_cacher_les_jours():
    """Une série de 73 h s'affichait « 17:12 → 18:36 » : on lisait une chute de 84 minutes là
    où il y avait 3 jours. Une échelle de temps qui perd son unité est un mensonge."""
    html = _endpoint("/v2")().body.decode("utf-8")
    assert "function horoAxe(" in html and "spanMs>=86400000" in html
    assert "horoAxe(t0,ts)" in html and "horoAxe(t1,ts)" in html


def test_le_dernier_point_copy_vault_n_est_pas_augmente_par_le_funding_legacy(tmp_path, monkeypatch):
    point = {"t": 2000, "equity": 94.0, "pnl": -6.0, "strategy_family": "copy_vault",
             "starting_equity_usdt": 100.0, "accounting_status": "MEASURABLE"}
    monkeypatch.setattr("hl_observer.funding.carry_positions_store.etat_carry",
                        lambda root=None: {"net_funding_settled": 50.0})
    payload = _appel(tmp_path, monkeypatch, points=[point])
    assert payload["points"] == [point]
    assert payload["points"][0]["pnl"] == -6.0
    assert payload["economics_certified"] is False

