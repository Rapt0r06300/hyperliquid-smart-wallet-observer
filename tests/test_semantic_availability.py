import hashlib
import json

import pytest

from hl_observer.research.semantic_availability import (
    _bbo_observe,
    _fill_observe,
    _profondeur_prouvee,
    signal_rejouabilite,
    sonder_tranches,
    verifier_liaison_sondage,
)
from hl_observer.research.semantic_discovery import generate_semantic_plans, rank_semantic_plans


def fill():
    return {"signal_ts_ms": 100, "causal_forward_eligible": True, "signal_time_basis": "LOCAL_RECEIPT",
            "signal_source": "LIVE_POLL", "first_event_id": "event-1", "member_events": [
                {"event_id": "event-1", "source": "LIVE_POLL", "causal_forward_eligible": True,
                 "ts_ms": 90, "local_receipt_at_ms": 100}]}


def book():
    return {"coin": "BTC", "ts_ms": 100, "received_at_ms": 100, "exchange_ts_ms": 90,
            "causal_observation": True, "data_origin": "REAL_OBSERVED", "source": "HYPERLIQUID_L2_WS",
            "connection_id": "c1", "l2_gap_epoch": 0, "bid": 99, "ask": 101,
            "bids5": [[99, 2]], "asks5": [[101, 2]]}


def test_observations_require_real_causal_identity():
    assert _fill_observe(fill()) and _bbo_observe(book(), "BTC")
    assert not _bbo_observe(None, "BTC")
    assert not _bbo_observe(book(), "")
    assert not _fill_observe({**fill(), "signal_ts_ms": 99})
    for bad in ({"received_at_ms": 101}, {"l2_gap_epoch": None}, {"data_origin": "ESTIMATED"},
                {"bid": 98}, {"coin": "ETH"}):
        assert not _bbo_observe({**book(), **bad}, "BTC")


def test_fill_signal_rejects_conflicting_or_future_confirmation():
    ordre = fill()
    membre = ordre["member_events"][0]
    assert not _fill_observe({**ordre, "signal_source": "LIVE_WS"})
    assert not _fill_observe({**ordre, "member_events": [membre, dict(membre)]})
    second = {**membre, "event_id": "event-2", "local_receipt_at_ms": 101}
    confirme = {**ordre, "member_event_ids_at_signal": ["event-1", "event-2"],
                "confirmation_fill_count": 2, "member_events": [membre, second]}
    assert not _fill_observe(confirme)
    assert _fill_observe({**confirme, "signal_ts_ms": 101})
    # Une continuation auditée après le signal ne fait pas partie de la décision.
    assert _fill_observe({**ordre, "member_events": [membre, second]})
    assert not _fill_observe({**confirme, "signal_ts_ms": 101, "confirmation_fill_count": 3})
    assert not _fill_observe({**confirme, "signal_ts_ms": 101,
                              "member_event_ids_at_signal": ["event-2", "event-1"]})


def test_probe_binds_reference_and_rejects_changes(tmp_path, monkeypatch):
    from hl_observer.backtesting import copy_vault_labo_deux_phases as module

    manifest = {"sha256_metaordres": "a", "sha256_carnets": "b"}
    monkeypatch.setattr(module, "verifier_tranche_preparee", lambda _: manifest)
    tranche = tmp_path / "t001"
    tranche.mkdir()
    (tranche / "metaordres.jsonl").write_text(json.dumps(fill()) + "\n", encoding="utf-8")
    (tranche / "carnets.jsonl").write_text(json.dumps({"coin": "BTC", "carnets": [book()]}) + "\n",
                                         encoding="utf-8")
    ref = tmp_path / "reference.json"
    ref.write_text(json.dumps({"tranches": [{"tranche": "t001", **manifest}]}), encoding="utf-8")
    result = sonder_tranches(tmp_path, ref)
    assert result["observed_counts"] == {"user-fills": 1, "hl-bbo": 1}
    assert result["safe_certified"] is False and result["replay_coverage_proven"] is False
    ref.write_text(json.dumps({"tranches": [{"tranche": "t001", **manifest, "sha256_carnets": "wrong"}]}),
                   encoding="utf-8")
    with pytest.raises(ValueError, match="différente"):
        sonder_tranches(tmp_path, ref)
    ref.write_text(json.dumps({"tranches": [{"tranche": "../t001", **manifest}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="identité"):
        sonder_tranches(tmp_path, ref)


def test_sample_only_changes_scheduling_for_checked_surfaces():
    catalog = {"families": {"copy_vault": {
        "events": ["leader-add"], "contexts": ["normal"], "data_surfaces": ["hl-bbo", "user-fills", "other"],
        "temporal_operators": ["lag-1"], "regimes": ["normal"], "targets": ["markout"],
        "executions": ["paper-taker"]}}}
    plans = generate_semantic_plans(catalog, "copy_vault", 20, 1)
    sample = {"scope": "LOCAL_EXPLORATORY_SAMPLE", "checked_surfaces": ["hl-bbo", "user-fills"],
              "observed_counts": {"hl-bbo": 2}, "safe_certified": False}
    ranked = {p["data_surface"]: p for p in rank_semantic_plans(plans, [], [], 20, data_availability=sample)}
    assert ranked["hl-bbo"]["data_availability_status"] == "OBSERVED_IN_EXPLORATORY_SAMPLE"
    assert ranked["user-fills"]["data_availability_status"] == "NOT_OBSERVED_IN_SAMPLE"
    assert ranked["other"]["data_availability_status"] == "NOT_CHECKED"
    assert all(p["physical_data_verified"] is False for p in ranked.values())
    assert ranked["hl-bbo"]["priority_components"]["data_feasibility_rank_signal"] == 0.75


def test_sondage_rejouabilite_utilise_le_replay_et_reste_non_certifiant(tmp_path, monkeypatch):
    from hl_observer.backtesting import copy_vault_executable, copy_vault_labo_deux_phases

    manifeste = {"sha256_metaordres": "a", "sha256_carnets": "b"}
    monkeypatch.setattr(copy_vault_labo_deux_phases, "verifier_tranche_preparee", lambda _: manifeste)
    tranche = tmp_path / "t001"
    tranche.mkdir()
    (tranche / "metaordres.jsonl").write_text(json.dumps({**fill(), "coin": "BTC", "action": "ADD"}) + "\n",
                                              encoding="utf-8")
    (tranche / "carnets.jsonl").write_text(json.dumps({"coin": "BTC", "carnets": [book()]}) + "\n",
                                         encoding="utf-8")
    ref = tmp_path / "ref.json"
    ref.write_text(json.dumps({"tranches": [{"tranche": "t001", **manifeste}]}), encoding="utf-8")
    appels = []

    def executer(ordre, livres, **options):
        appels.append(options)
        if options["copy_delay_ms"] == 0:
            return {"entry_executable_quote_depth_exact_decimal": "20",
                    "exit_executable_base_depth_exact_decimal": "1"}, "OK"
        return None, "STALE_OR_MISSING_EXIT_BOOK"

    monkeypatch.setattr(copy_vault_executable, "execute_metaorder", executer)
    resultat = sonder_tranches(tmp_path, ref, rejouabilite=True)
    probe = resultat["replay_feasibility"]
    assert probe["by_temporal_operator"] == {
        "immediate": {"EPISODE_ADMIS": 1}, "lag-250ms": {"STALE_OR_MISSING_EXIT_BOOK": 1}}
    assert [a["copy_delay_ms"] for a in appels] == [0, 250]
    assert all(a["require_causal_books"] is True for a in appels)
    assert resultat["safe_certified"] is False and probe["certifying"] is False
    plan = {"event": "leader-add", "target": "leader-follow-markout", "execution": "paper-depth-aware",
            "data_surface": "hl-bbo", "temporal_operator": "immediate"}
    assert signal_rejouabilite(probe, plan)["rank_signal"] == 1.0
    assert signal_rejouabilite(probe, {**plan, "temporal_operator": "lag-250ms"})["rank_signal"] == 0.25
    assert signal_rejouabilite(probe, {**plan, "target": "leader-exit-markout"}) is None
    assert signal_rejouabilite(probe, {**plan, "event": "leader-open"}) is None
    assert signal_rejouabilite(probe, {**plan, "execution": "paper-taker"}) is None
    with pytest.raises(ValueError, match="comptes"):
        signal_rejouabilite({**probe, "by_temporal_operator": {"immediate": {"EPISODE_ADMIS": -1}}}, plan)


def test_profondeur_absente_ou_non_finie_ne_compte_pas():
    assert not _profondeur_prouvee({})
    assert not _profondeur_prouvee({"entry_executable_quote_depth_exact_decimal": "NaN",
                                   "exit_executable_base_depth_exact_decimal": "1"})


def test_rejouabilite_modifie_la_planification_des_seuls_plans_concernes():
    catalog = {"families": {"copy_vault": {
        "events": ["leader-add"], "contexts": ["normal"], "data_surfaces": ["hl-bbo"],
        "temporal_operators": ["immediate", "lag-250ms"], "regimes": ["normal"],
        "targets": ["leader-follow-markout"], "executions": ["paper-depth-aware"]}}}
    plans = generate_semantic_plans(catalog, "copy_vault", 20, 2)
    sample = {"scope": "LOCAL_EXPLORATORY_SAMPLE", "checked_surfaces": ["hl-bbo"],
              "observed_counts": {"hl-bbo": 10}, "replay_feasibility": {
                  "schema": "copy_vault_episode_probe.v1", "event": "leader-add",
                  "target": "leader-follow-markout", "execution": "paper-depth-aware",
                  "horizon_ms": 120_000, "certifying": False,
                  "by_temporal_operator": {"immediate": {"EPISODE_ADMIS": 8, "REFUS": 2},
                                           "lag-250ms": {"REFUS": 10}}}}
    ranked = {p["temporal_operator"]: p for p in rank_semantic_plans(plans, [], [], 20, data_availability=sample)}
    assert ranked["immediate"]["episode_feasibility"]["rank_signal"] == pytest.approx(0.95)
    assert ranked["lag-250ms"]["episode_feasibility"]["rank_signal"] == 0.25
    assert ranked["immediate"]["physical_data_verified"] is False


def test_sondage_agrege_ne_compte_pas_deux_surfaces_comme_preuves_independantes():
    catalog = {"families": {"copy_vault": {
        "events": ["leader-add", "leader-exit"], "contexts": ["normal"],
        "data_surfaces": ["hl-bbo", "user-fills"],
        "temporal_operators": ["immediate", "lag-250ms"], "regimes": ["normal"],
        "targets": ["leader-follow-markout"], "executions": ["paper-depth-aware"]}}}
    wanted = {("leader-add", "hl-bbo", "immediate"), ("leader-add", "user-fills", "immediate"),
              ("leader-exit", "user-fills", "immediate"), ("leader-exit", "hl-bbo", "lag-250ms")}
    plans = []
    for p in generate_semantic_plans(catalog, "copy_vault", 20, 2):
        key = (p["event"], p["data_surface"], p["temporal_operator"])
        if key in wanted:
            plans.append({**p, "falsification_cost": 0 if key[0] == "leader-add" else 1,
                          "executable_headroom_hint": 1 if key[0] == "leader-add" else -1})
    sample = {"scope": "LOCAL_EXPLORATORY_SAMPLE", "checked_surfaces": ["hl-bbo", "user-fills"],
              "observed_counts": {"hl-bbo": 10, "user-fills": 10}, "replay_feasibility": {
                  "schema": "copy_vault_episode_probe.v1", "event": "leader-add",
                  "target": "leader-follow-markout", "execution": "paper-depth-aware",
                  "horizon_ms": 120_000, "certifying": False,
                  "by_temporal_operator": {"immediate": {"EPISODE_ADMIS": 10},
                                           "lag-250ms": {"EPISODE_ADMIS": 10}}}}
    ranked = rank_semantic_plans(plans, [], [], 3, data_availability=sample)
    assert len(plans) == 4
    assert sum(p["event"] == "leader-add" for p in ranked) == 1
    assert {p["temporal_operator"] for p in ranked if p["event"] == "leader-exit"} == {
        "immediate", "lag-250ms"}
    # Les variantes restent disponibles si la liste demandée est plus longue.
    assert len(rank_semantic_plans(plans, [], [], 4, data_availability=sample)) == 4


def test_liaison_sondage_verifie_les_octets_et_refuse_les_chemins_externes(tmp_path):
    tranche = tmp_path / "corpus" / "t001"
    tranche.mkdir(parents=True)
    empreintes = {}
    for nom, cle in (("metaordres.jsonl", "sha256_metaordres"), ("carnets.jsonl", "sha256_carnets")):
        contenu = b"" if nom == "metaordres.jsonl" else b'{"coin":"BTC","carnets":[]}\n'
        (tranche / nom).write_bytes(contenu)
        empreintes[cle] = hashlib.sha256(contenu).hexdigest()
    (tranche / "MANIFESTE.json").write_text(json.dumps({"format_version": 1, **empreintes}), encoding="utf-8")
    reference = tmp_path / "reference.json"
    reference.write_text(json.dumps({"tranches": [{"tranche": "t001", **empreintes}]}), encoding="utf-8")
    sondage = {
        "scope": "LOCAL_EXPLORATORY_SAMPLE", "safe_certified": False, "replay_coverage_proven": False,
        "checked_surfaces": ["user-fills", "hl-bbo"], "observed_counts": {"user-fills": 0, "hl-bbo": 0},
        "reference_sha256": hashlib.sha256(reference.read_bytes()).hexdigest(),
        "source_binding": {"reference": "reference.json", "root": "corpus"},
        "tranches": [{"tranche": "t001", **empreintes}],
    }
    verifier_liaison_sondage(tmp_path, sondage)
    with pytest.raises(ValueError, match="comptes"):
        verifier_liaison_sondage(tmp_path, {**sondage, "observed_counts": {"user-fills": 1, "hl-bbo": 0}})
    with pytest.raises(ValueError):
        verifier_liaison_sondage(tmp_path, {**sondage, "source_binding": {"reference": "../outside", "root": "corpus"}})
    with pytest.raises(ValueError):
        verifier_liaison_sondage(tmp_path, {**sondage, "observed_counts": {"user-fills": True, "hl-bbo": 0}})
    (tranche / "carnets.jsonl").write_bytes(b"corrompu\n")
    with pytest.raises(RuntimeError, match="modifie"):
        verifier_liaison_sondage(tmp_path, sondage)
    reference.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="référence"):
        verifier_liaison_sondage(tmp_path, sondage)


def test_liaison_refuse_un_rejeu_local_invente(tmp_path, monkeypatch):
    from hl_observer.backtesting import copy_vault_executable
    from hl_observer.backtesting.copy_vault_labo_deux_phases import preparer_tranche

    corpus = tmp_path / "corpus"
    tranche = corpus / "t001"
    manifeste = preparer_tranche(metaordres=[{**fill(), "action": "ADD", "coin": "BTC"}],
                                carnets={"BTC": [book()]}, sortie=tranche, tranche=(1, 200))
    reference = tmp_path / "reference.json"
    reference.write_text(json.dumps({"tranches": [{"tranche": "t001", **{
        k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")}}]}), encoding="utf-8")
    monkeypatch.setattr(copy_vault_executable, "execute_metaorder", lambda *a, **k: (None, "MISSING_BOOK"))
    sondage = sonder_tranches(corpus, reference, rejouabilite=True)
    sondage["source_binding"] = {"root": "corpus", "reference": "reference.json"}
    verifier_liaison_sondage(tmp_path, sondage)
    faux = {**sondage, "replay_feasibility": {**sondage["replay_feasibility"], "by_temporal_operator": {
        "immediate": {"EPISODE_ADMIS": 1}, "lag-250ms": {"MISSING_BOOK": 1}}}}
    with pytest.raises(ValueError, match="comptes"):
        verifier_liaison_sondage(tmp_path, faux)
