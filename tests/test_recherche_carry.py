"""RECHERCHE CARRY — la VRAIE grille (funding × durée), FIDÈLE au mécanisme (22/07).

Le bug trouvé : filtres COPY qui vidaient la population carry + SL/TP directionnel sur du
delta-neutre → faux « aucun calibrage ». Et mon 1ᵉʳ évaluateur comptait chaque snapshot comme une
position (faux +251 419 bps). L'évaluateur fidèle : une position PAR COIN, funding INTÉGRÉ sur la
vraie fenêtre (sans extrapolation), coût payé une fois, métrique = net MOYEN par position.
"""
from __future__ import annotations

import json

H = 3_600_000.0        # 1 heure en ms


def test_evaluer_carry_integre_le_funding_entre_scans_moins_le_cout():
    """Net = funding INTÉGRÉ sur la fenêtre − coût. 2 scans du même coin à 100 h : 0.5 bps/h × 100 h
    − 30 = 20 bps sur 1 position. Pas de comptage de snapshots, pas d'extrapolation."""
    from hl_observer.backtesting.recherche_carry import evaluer_carry
    t0 = 1000.0 * H                                   # horodatage réaliste (> 0 ; ts=0 = manquant)
    scans = [{"coin": "X", "ts_ms": t0, "funding_bps_h": 0.5, "cout_entree_bps": 30.0, "liquidite_spot_usd": 1e5},
             {"coin": "X", "ts_ms": t0 + 100 * H, "funding_bps_h": 0.5, "cout_entree_bps": 30.0, "liquidite_spot_usd": 1e5}]
    r = evaluer_carry(scans, {"funding_min_bps_h": 0.3, "hold_h": 200.0, "liq_min_usd": 0})
    assert r["n_positions"] == 1
    assert abs(r["net_total_bps"] - 20.0) < 1e-6 and abs(r["net_moyen_bps"] - 20.0) < 1e-6


def test_evaluer_carry_exclut_la_liquidite_trop_faible():
    from hl_observer.backtesting.recherche_carry import evaluer_carry
    scans = [{"coin": "X", "ts_ms": 0.0, "funding_bps_h": 0.5, "cout_entree_bps": 10.0, "liquidite_spot_usd": 1_000},
             {"coin": "X", "ts_ms": 50 * H, "funding_bps_h": 0.5, "cout_entree_bps": 10.0, "liquidite_spot_usd": 1_000}]
    r = evaluer_carry(scans, {"funding_min_bps_h": 0.1, "hold_h": 100.0, "liq_min_usd": 50_000})
    assert r["n_positions"] == 0                      # liquidité 1k < seuil 50k -> exclu


def _ecrire_scans(tmp_path, funding, cout, n_coins=40, gap_h=50.0):
    d = tmp_path / "runtime" / "replay"
    d.mkdir(parents=True, exist_ok=True)
    lignes = []
    t0 = 1000.0 * H                                   # horodatage réaliste (> 0)
    for k in range(n_coins):                          # n_coins positions distinctes (1 par coin)
        for t in (t0, t0 + gap_h * H):
            lignes.append(json.dumps({"coin": "C%d" % k, "ts_ms": t, "funding_bps_h": funding,
                                      "cout_entree_bps": cout, "liquidite_spot_usd": 1e5}))
    (d / "carry_scan.jsonl").write_text("\n".join(lignes), encoding="utf-8")


def test_chercher_carry_est_bloque_par_le_scope_avant_lecture(tmp_path, monkeypatch):
    from hl_observer.backtesting import recherche_carry as module
    monkeypatch.setattr(module, "charger_scans_carry",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("lecture interdite")))
    result = module.chercher_carry(tmp_path)
    assert result["statut"] == "DISABLED_BY_SCOPE" and result["fail_closed"] is True


def test_chercher_module_aiguille_carry_vers_sa_VRAIE_grille(tmp_path, monkeypatch):
    from hl_observer.backtesting import recherche_scenario as rs
    monkeypatch.setattr(rs, "chercher_carry",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("carry lancé")))
    result = rs.chercher_module(tmp_path, "carry")
    assert result["statut"] == "DISABLED_BY_SCOPE"


def test_la_grille_carry_n_a_RIEN_de_directionnel():
    from hl_observer.backtesting.recherche_carry import grille_carry
    cfgs = list(grille_carry())
    assert len(cfgs) > 100
    for c in cfgs[:5] + cfgs[-5:]:
        assert set(c) == {"funding_min_bps_h", "hold_h", "liq_min_usd"}
        assert "sl" not in c and "tp" not in c
