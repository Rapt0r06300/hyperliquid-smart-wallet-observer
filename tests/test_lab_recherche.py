"""[LAB α] lab_recherche : évaluation IS/OOS/FORWARD + stress + placebo, recherche large→fine, cache/reprise."""

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.contrat_paper import MAX_GROSS_EXPOSURE_USD, PAPER_EQUITY_USD  # noqa: E402
from hl_observer.ops import lab_recherche as L  # noqa: E402
from hl_observer.ops.lab_recherche import evaluer_config, rechercher  # noqa: E402

T = 1_700_000_000_000


def _synth(n):
    evs = []
    for i in range(n):
        px = 60000.0 + i * 10.0
        evs.append({"coin": "BTC", "px": px, "mid": px, "sz": 0.3, "signe": 1 if i % 2 == 0 else -1,
                    "ts_ms": T + i * 1000, "vault": "A",
                    "book": {"asks": [[px + 10.0, 5.0]], "bids": [[px - 10.0, 5.0]]}})
    return evs


CFG = {"notional_max": 75.0, "fee_bps": 4.5, "min_fill_ratio": 0.85, "seuil_edge_cross_venue_bps": 1.0}


def test_espace_officiel_ne_contient_aucun_parametre_de_famille_en_pause():
    assert "seuil_edge_cross_venue_bps" not in L.ESPACE_DEFAUT


def test_cache_copyvault_ignore_un_ancien_parametre_crossvenue():
    base = {"notional_max": 75.0, "fee_bps": 4.5, "min_fill_ratio": 0.85}
    assert L._cle_cache({**base, "seuil_edge_cross_venue_bps": 1.0}, "data") == (
        L._cle_cache({**base, "seuil_edge_cross_venue_bps": 999.0}, "data")
    )


def test_cache_hache_identite_causale_complete_et_normalisee():
    base = _synth(2)
    reordered = [dict(reversed(list(event.items()))) for event in base]
    reordered[0]["book"] = dict(reversed(list(reordered[0]["book"].items())))
    assert L._hash_donnees(base) == L._hash_donnees(reordered)

    changed_vault = [dict(event) for event in base]
    changed_vault[0]["vault"] = "B"
    assert L._hash_donnees(base) != L._hash_donnees(changed_vault)

    changed_receive_time = [dict(event) for event in base]
    changed_receive_time[0]["received_ts_ms"] = T + 10
    assert L._hash_donnees(base) != L._hash_donnees(changed_receive_time)


def test_cache_inclut_regles_evaluation_et_equity_leader():
    config = {"notional_max": 75.0, "fee_bps": 4.5, "min_fill_ratio": 0.85}
    base = L._cle_cache(config, "data", leader_equity_defaut=100_000.0,
                        fractions=(0.6, 0.2, 0.2), min_episodes=30)
    assert base == L._cle_cache(config, "data", leader_equity_defaut=100_000.0,
                                fractions=(0.6, 0.2, 0.2), min_episodes=30)
    assert base != L._cle_cache(config, "data", leader_equity_defaut=200_000.0,
                                fractions=(0.6, 0.2, 0.2), min_episodes=30)
    assert base != L._cle_cache(config, "data", leader_equity_defaut=100_000.0,
                                fractions=(0.5, 0.25, 0.25), min_episodes=30)
    assert base != L._cle_cache(config, "data", leader_equity_defaut=100_000.0,
                                fractions=(0.6, 0.2, 0.2), min_episodes=999)


def test_replay_canonique_desactive_crossvenue_a_la_construction(monkeypatch):
    captured = {}

    class FakeExecutor:
        @staticmethod
        def pnl():
            return {"equity": PAPER_EQUITY_USD, "reconcilie": True, "fees": 0.0}

    class FakePipe:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.trace = []
            self.executeur = FakeExecutor()

        @staticmethod
        def resume():
            return {"cross_venue_executes": 0}

    monkeypatch.setattr(L, "MegaCablage", FakePipe)

    result = L._rejouer_riche(
        [],
        config={"notional_max": 75.0, "fee_bps": 4.5, "min_fill_ratio": 0.85},
        leader_equity_defaut=None,
    )

    assert captured["cross_venue_paper"] is False
    assert "seuil_edge_cross_venue_bps" not in captured
    assert result["cross_venue"] == 0


def test_evaluer_config_segments_stress_placebo():
    r = evaluer_config(_synth(40), CFG, leader_equity_defaut=100000.0, min_episodes=5)
    assert {"IS", "OOS", "FORWARD", "ADVERSE_P95", "ADVERSE_P99"} <= set(r["segments"])
    assert r["verdict"] == "UNMEASURABLE"
    assert r["metriques"]["economic_evidence_complete"] is False
    assert "placebo_net" in r and isinstance(r["metriques"]["reconcilie"], bool)
    assert r["forward_evidence_type"] == "HISTORICAL_HOLDOUT"
    assert r["metriques"]["forward_evidence_verified"] is False


def test_rechercher_synthetique_est_non_economique():
    r = rechercher(_synth(40), leader_equity_defaut=100000.0, budget=8, source="SYNTHETIQUE")
    assert r["evalues"] <= 8 and r["n_candidats"] > 0
    assert r["verdict_global"] == "NON_ECONOMIQUE_SYNTHETIQUE"


def test_cache_et_reprise(tmp_path):
    espace = {"notional_max": [25.0, MAX_GROSS_EXPOSURE_USD], "fee_bps": [4.5], "min_fill_ratio": [0.85],
              "seuil_edge_cross_venue_bps": [1.0]}
    cp = tmp_path / "ckpt.jsonl"
    r1 = rechercher(_synth(30), espace=espace, leader_equity_defaut=100000.0, budget=64,
                    checkpoint_path=cp, source="SYNTHETIQUE")
    r2 = rechercher(_synth(30), espace=espace, leader_equity_defaut=100000.0, budget=64,
                    checkpoint_path=cp, source="SYNTHETIQUE")
    assert r1["evalues"] >= 2 and r2["evalues"] == 0 and r2["caches"] >= 2   # reprise : tout en cache


def test_checkpoint_ne_reutilise_pas_une_decision_si_le_contexte_change(monkeypatch, tmp_path):
    calls = []

    def evaluate(events, config, **kwargs):
        calls.append(kwargs)
        return {"config": config, "verdict": "UNMEASURABLE", "segments": {},
                "metriques": {"net_pnl": 0.0, "oos_net": 0.0}}

    monkeypatch.setattr(L, "evaluer_config", evaluate)
    checkpoint = tmp_path / "context.jsonl"
    space = {"notional_max": [25.0], "fee_bps": [4.5], "min_fill_ratio": [0.85]}
    events = _synth(30)

    rechercher(events, espace=space, budget=1, checkpoint_path=checkpoint,
               leader_equity_defaut=100_000.0, min_episodes=5, source="SYNTHETIQUE")
    rechercher(events, espace=space, budget=1, checkpoint_path=checkpoint,
               leader_equity_defaut=100_000.0, min_episodes=5, source="SYNTHETIQUE")
    assert len(calls) == 1

    rechercher(events, espace=space, budget=1, checkpoint_path=checkpoint,
               leader_equity_defaut=100_000.0, min_episodes=999, source="SYNTHETIQUE")
    rechercher(events, espace=space, budget=1, checkpoint_path=checkpoint,
               leader_equity_defaut=200_000.0, min_episodes=999, source="SYNTHETIQUE")
    assert len(calls) == 3


def test_recherche_refuse_un_capital_ou_un_notionnel_hors_contrat():
    import pytest

    with pytest.raises(ValueError, match="notional_max"):
        evaluer_config(_synth(40), {**CFG, "notional_max": 300.0},
                       leader_equity_defaut=100000.0, min_episodes=5)
    with pytest.raises(ValueError, match="notional_max"):
        rechercher(_synth(30), espace={"notional_max": [PAPER_EQUITY_USD, 300.0], "fee_bps": [4.5],
                                        "min_fill_ratio": [0.85]},
                   leader_equity_defaut=100000.0, budget=8, source="SYNTHETIQUE")


def test_stress_inconnu_propage_unmesurable_sans_comparaison_invalide():
    unknown = {"net": L.M.UNMEASURABLE, "reconcilie": True}
    positive = {"net": 1.0, "reconcilie": True}
    for left, right in ((unknown, positive), (positive, unknown), (unknown, unknown)):
        result = L._pire_resultat_stress(left, right)
        assert result["net"] == L.M.UNMEASURABLE
        assert result["economic_evidence_complete"] is False
    a = {"net": 2.0, "reconcilie": True}
    b = {"net": 1.0, "reconcilie": True}
    assert L._pire_resultat_stress(a, b) is b


def test_stress_adverse_ne_relache_jamais_min_fill_ratio(monkeypatch):
    monkeypatch.setattr(L, "cout_adverse_bps", lambda *args, **kwargs: {"surcout_bps": 0.0})
    observed = []

    def replay(_events, *, config, leader_equity_defaut):
        observed.append(config["min_fill_ratio"])
        return {"net": 0.0}

    monkeypatch.setattr(L, "_rejouer_riche", replay)
    for base in (0.97, 0.98, 0.99, 1.0):
        for level in ("ADVERSE_P95", "ADVERSE_P99"):
            L._rejouer_adverse([], config={**CFG, "min_fill_ratio": base}, niveau=level,
                               leader_equity_defaut=None)
    assert len(observed) == 8
    assert all(value <= 1.0 for value in observed)
    assert observed[:2] == [1.0, 1.0]
    assert observed[2:4] == [1.0, 1.0]
    assert observed[4:6] == [1.0, 1.0]
    assert observed[6:] == [1.0, 1.0]


def test_episodes_mesures_uniquement_sur_cycles_portefeuille_clos(monkeypatch):
    class FakeLedger:
        positions = {}

    class FakeExecutor:
        ledger = FakeLedger()

        @staticmethod
        def pnl():
            return {"equity": 102.0, "reconcilie": True, "fees": 1.0,
                    "economic_pnl_eligible": True, "economic_status": "MEASURABLE"}

    class FakePipe:
        def __init__(self, **_kwargs):
            self.executeur = FakeExecutor()
            self.trace = []

        def traiter_replay(self, _events, **_kwargs):
            # Forty equity ticks are one flat-to-flat portfolio episode.
            for index in range(40):
                self.trace.append({"exposition_brute": 10.0,
                                   "pnl": {"equity": 100.0 + index / 40}})
            self.trace.append({"exposition_brute": 0.0, "pnl": {"equity": 102.0}})

    monkeypatch.setattr(L, "MegaCablage", FakePipe)
    result = L._rejouer_riche(_synth(2), config=CFG, leader_equity_defaut=None)
    assert result["nets"] == [2.0]
    assert result["closed_episode_evidence_complete"] is True
    assert result["economic_evidence_complete"] is True


def test_episode_ouvert_en_fin_de_segment_ne_devient_pas_un_episode_ferme(monkeypatch):
    class FakeLedger:
        positions = {"BTC:LONG": object()}

    class FakeExecutor:
        ledger = FakeLedger()

        @staticmethod
        def pnl():
            return {"equity": 101.0, "reconcilie": True, "fees": 1.0,
                    "economic_pnl_eligible": True, "economic_status": "MEASURABLE"}

    class FakePipe:
        def __init__(self, **_kwargs):
            self.executeur = FakeExecutor()
            self.trace = []

        def traiter_replay(self, _events, **_kwargs):
            for index in range(40):
                self.trace.append({"exposition_brute": 10.0,
                                   "pnl": {"equity": 100.0 + index / 40}})

    monkeypatch.setattr(L, "MegaCablage", FakePipe)
    result = L._rejouer_riche(_synth(2), config=CFG, leader_equity_defaut=None)
    assert result["nets"] == []
    assert result["closed_episode_evidence_complete"] is False
    assert result["economic_evidence_complete"] is False


def test_classement_ne_consulte_pas_le_holdout_final():
    base = {"metriques": {"oos_net": 0.0, "forward_net": 0.0}}
    candidate_a = {**base, "config": {"notional_max": 25.0}}
    candidate_b = {**base, "config": {"notional_max": 50.0}}
    first = [
        {**candidate_a, "metriques": {"oos_net": 6.0, "forward_net": 2.0}},
        {**candidate_b, "metriques": {"oos_net": 1.0, "forward_net": 20.0}},
    ]
    changed_holdout = [
        {**candidate_a, "metriques": {"oos_net": 6.0, "forward_net": -100.0}},
        {**candidate_b, "metriques": {"oos_net": 1.0, "forward_net": 200.0}},
    ]
    assert L._score_selection(first[0]) > L._score_selection(first[1])
    assert L._score_selection(changed_holdout[0]) > L._score_selection(changed_holdout[1])


def test_rechercher_ne_rejoue_le_holdout_final_que_pour_le_meilleur_oos(monkeypatch):
    calls = []

    def evaluate(events, config, **_kwargs):
        return {"config": config, "verdict": "UNMEASURABLE", "segments": {},
                "metriques": {"net_pnl": 0.0,
                              "oos_net": 6.0 if config["notional_max"] == 25.0 else 1.0,
                              "forward_net": L.M.UNMEASURABLE}}

    def replay(events, *, config, leader_equity_defaut):
        calls.append((config["notional_max"], [event.get("holdout_net") for event in events]))
        return {"net": events[0].get("holdout_net", 0.0) if events else L.M.UNMEASURABLE,
                "roi": 0.0, "fills": 0, "economic_evidence_complete": False}

    monkeypatch.setattr(L, "evaluer_config", evaluate)
    monkeypatch.setattr(L, "_rejouer_riche", replay)
    space = {"notional_max": [25.0, 50.0], "fee_bps": [4.5], "min_fill_ratio": [0.85]}

    first_events = _synth(40)
    for event in first_events:
        event["holdout_net"] = 2.0
    first = rechercher(first_events, espace=space, budget=2, source="SYNTHETIQUE")
    assert first["meilleur"]["config"]["notional_max"] == 25.0
    assert len(calls) == 1
    assert first["meilleur"]["historical_holdout"]["used_for_selection"] is False

    calls.clear()
    changed_events = _synth(40)
    for event in changed_events:
        event["holdout_net"] = 200.0
    second = rechercher(changed_events, espace=space, budget=2, source="SYNTHETIQUE")
    assert second["meilleur"]["config"]["notional_max"] == 25.0
    assert len(calls) == 1
    assert second["meilleur"]["historical_holdout"]["net"] == 200.0


def test_capacity_requiert_fills_complets_mesures_sur_les_deux_segments():
    base_fill = {"execute": True, "requested_notional": 20.0, "filled_notional": 20.0,
                 "fill_ratio": 1.0, "replay_safe": True, "snapshot_id": "book-a"}
    oos = {"execution_evidence": [base_fill]}
    holdout = {"execution_evidence": [{**base_fill, "snapshot_id": "book-b",
                                        "requested_notional": 15.0, "filled_notional": 15.0}]}
    measured = L._capacite_historique({"OOS": oos, "FORWARD": holdout})
    assert measured["capacity_usd"] == 15.0
    assert measured["status"] == "HISTORICAL_ONLY"
    assert measured["forward_causal_verified"] is False

    partial = {**base_fill, "fill_ratio": 0.5, "filled_notional": 10.0}
    missing = L._capacite_historique({"OOS": {"execution_evidence": [partial]},
                                      "FORWARD": holdout})
    assert missing["capacity_usd"] == L.M.UNMEASURABLE
