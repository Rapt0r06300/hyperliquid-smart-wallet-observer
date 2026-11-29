"""Voie EXPERIMENTAL_PAPER (décision Flo 23/07). On prouve : admission SANS prouve_oos mais AVEC
fraîcheur + exécutable + edge > 0 + limites ; ledger/budget ISOLÉS du live ; entrées/sorties aux
 bid/ask avec coûts ; seules les positions directionnelles Copy-Vault peuvent être matérialisées."""
from __future__ import annotations

import json

from hl_observer.experimental import moteur_paper as MP
from hl_observer.experimental.runner import STATUS_RELPATH, tick


def _sig(**kw):
    d = dict(moteur="copy_vault", coin="ETH", sens=1, type_pnl="directional", notional_usd=99.96,
             prix_entree=3000.0, cout_entree_bps=4.0, edge_estime_bps=18.0, ts_signal_ms=10_000.0,
             roi_annuel_pct=40.0, pnl_attendu_usd=1.0)
    d.update(kw)
    return MP.Signal(**d)


def test_admission_sans_oos_mais_barème_exigeant(tmp_path):
    store = MP.charger_store(tmp_path)
    now = 20_000.0
    assert MP.admettre(_sig(), store, now_ms=now) == (True, None)
    assert MP.admettre(_sig(ts_signal_ms=0.0), store, now_ms=now)[1] == "SIGNAL_PERIME"
    assert MP.admettre(_sig(prix_entree=0.0), store, now_ms=now)[1] == "PRIX_NON_EXECUTABLE"
    assert MP.admettre(_sig(edge_estime_bps=-1.0), store, now_ms=now)[1] == "EDGE_NEGATIF_APRES_COUTS"
    assert MP.admettre(_sig(edge_estime_bps=5.0), store, now_ms=now)[1] == "MICRO_EDGE"
    assert MP.admettre(_sig(pnl_attendu_usd=0.05), store, now_ms=now)[1] == "PNL_POUR_DES_CENTIMES"


def test_limites_par_moteur_et_un_marche_une_position(tmp_path):
    store = MP.charger_store(tmp_path)
    MP.ouvrir(_sig(coin="ETH", notional_usd=24.9), store, tmp_path, now_ms=20_000)
    assert MP.admettre(_sig(coin="ETH"), store, now_ms=20_000)[1] == "DEJA_OUVERT"
    for c in ("SOL", "BTC", "AVAX"):
        MP.ouvrir(_sig(coin=c, notional_usd=24.9), store, tmp_path, now_ms=20_000)
    assert MP.admettre(_sig(coin="LINK", notional_usd=1.0), store, now_ms=20_000)[1] == "LIMITE_POSITIONS_MOTEUR"


def test_pnl_directionnel_et_carry_reste_non_materialisable(tmp_path):
    store = MP.charger_store(tmp_path)
    pos = MP.ouvrir(_sig(coin="ETH", sens=1, prix_entree=3000.0, cout_entree_bps=4.0), store, tmp_path, now_ms=10_000)
    assert MP.pnl_courant_usd(pos, mark=3030.0) == 0.959616
    carry_signal = _sig(moteur="copy_vault", coin="DOT", type_pnl="funding_carry", d_bps_h=0.5,
                        cout_entree_bps=6.0)
    assert MP.admettre(carry_signal, store, now_ms=20_000, root=tmp_path)[1] == (
        "STRATEGY_SCOPE_BLOCKED_NON_DIRECTIONAL_COPY_VAULT"
    )
    carry = {
        "type_pnl": "funding_carry", "notional_usd": 99.96, "cout_entree_bps": 6.0,
        "ts_ouverture_ms": 0.0, "d_bps_h": 0.5, "base_entree_bps": 0.0,
    }
    assert MP.pnl_courant_usd(carry, now_ms=10 * 3_600_000) == -0.009996


def test_sortie_au_bidask_avec_cout_et_ledger_ISOLE(tmp_path):
    store = MP.charger_store(tmp_path)
    pos = MP.ouvrir(_sig(coin="ETH", sens=1, prix_entree=3000.0, cout_entree_bps=4.0), store, tmp_path, now_ms=10_000)
    r = MP.sortir(pos, store, tmp_path, prix_sortie=3030.0, cout_sortie_bps=4.0, raison="TEST", now_ms=11_000)
    assert r["realized_usd"] == 0.919632
    assert MP.charger_store(tmp_path)["ouvertes"] == {}
    lignes = [json.loads(line) for line in (tmp_path / MP.LEDGER_RELPATH).read_text().splitlines()]
    assert all(x["mode"] == "EXPERIMENTAL_PAPER" and x["real_execution"] is False for x in lignes)
    assert not (tmp_path / "runtime" / "data" / "carry_paper_ledger.jsonl").exists()


def test_runner_ouvre_une_position_sur_signal_admis(tmp_path, monkeypatch):
    """Le runner collecte -> admet -> OUVRE réellement, et écrit un statut lisible."""
    from hl_observer.experimental import runner as R

    monkeypatch.setattr(
        R,
        "COLLECTEURS",
        {"copy_vault": lambda root, now_ms=None, **kwargs: ([_sig(coin="ETH", ts_signal_ms=now_ms)], [])},
    )
    st = tick(tmp_path, now_ms=50_000.0, moteurs=("copy_vault",))
    assert len(st["ouvertures"]) == 1 and st["premier_signal"]["coin"] == "ETH"
    assert st["resume"]["positions_ouvertes"] == 1 and st["resume"]["real_execution"] is False
    assert (tmp_path / STATUS_RELPATH).exists()


def test_dislocation_cross_venue_reste_hors_scope(tmp_path):
    store = MP.charger_store(tmp_path)
    ok, reason = MP.admettre(
        _sig(moteur="cross_venue", coin="JTO", type_pnl="dislocation", cout_entree_bps=8.0,
             meta={"gap_entree_bps": 30.0}),
        store,
        now_ms=20_000,
    )
    assert ok is False and reason == "STRATEGY_SCOPE_BLOCKED_CROSS_VENUE_DISLOCATION"
    assert store["ouvertes"] == {}
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


def test_sorties_dislocation_convergence_et_stop(tmp_path):
    from hl_observer.experimental.runner import _raison_sortie_dislocation
    pos = {"coin": "X", "sens": 1, "notional_usd": 50.0, "ts_ouverture_ms": 0, "hold_h": 0.5,
           "meta": {"gap_entree_bps": 30.0}}
    now = 1_000_000.0
    conv = {"hl_bid": 100.0, "hl_ask": 100.1, "bin_bid": 100.05, "bin_ask": 100.15,
            "taille_min_usd": 1000.0, "collecte_ts": now / 1000.0}
    assert _raison_sortie_dislocation(pos, conv, now_ms=now)[0] == "CONVERGENCE_CAPTUREE"
    base_entree_only = {**pos, "meta": {}, "base_entree_bps": 30.0}
    assert _raison_sortie_dislocation(base_entree_only, conv, now_ms=now)[0] == "CONVERGENCE_CAPTUREE"
    illiq = {**conv, "taille_min_usd": 10.0}
    assert _raison_sortie_dislocation(pos, illiq, now_ms=now)[0] == "LIQUIDITE_INSUFFISANTE"
    vieux = {**conv, "collecte_ts": now / 1000.0 - 9999}
    assert _raison_sortie_dislocation(pos, vieux, now_ms=now)[0] == "QUOTE_PERIMEE"


def test_admission_refuse_les_familles_hors_scope_avant_tout_signal(tmp_path):
    store = MP.charger_store(tmp_path)
    now = 20_000.0

    for moteur in ("lead_lag", "cross_venue"):
        ok, raison = MP.admettre(_sig(moteur=moteur), store, now_ms=now)
        assert ok is False
        assert raison.startswith("STRATEGY_SCOPE_BLOCKED_")

    assert store["ouvertes"] == {}
    assert not (tmp_path / MP.LEDGER_RELPATH).exists()


def test_runner_par_defaut_ne_collecte_que_copy_vault(tmp_path, monkeypatch):
    from hl_observer.experimental import runner as R

    appels = []

    def collector(moteur):
        def _collect(*args, **kwargs):
            appels.append(moteur)
            return [], []

        return _collect

    monkeypatch.setattr(
        R,
        "COLLECTEURS",
        {
            "copy_vault": collector("copy_vault"),
            "lead_lag": collector("lead_lag"),
            "cross_venue": collector("cross_venue"),
        },
    )

    result = tick(tmp_path, now_ms=50_000.0)

    assert appels == ["copy_vault"]
    assert result["real_execution"] is False


def test_runner_refuse_et_motive(tmp_path, monkeypatch):
    from hl_observer.experimental import runner as R
    monkeypatch.setattr(
        R,
        "COLLECTEURS",
        {"copy_vault": lambda root, now_ms=None, **kwargs: ([_sig(edge_estime_bps=-5.0, ts_signal_ms=now_ms)], [])},
    )
    st = tick(tmp_path, now_ms=50_000.0, moteurs=("copy_vault",))
    assert st["ouvertures"] == [] and st["refus_par_motif_ce_tick"].get("EDGE_NEGATIF_APRES_COUTS") == 1
