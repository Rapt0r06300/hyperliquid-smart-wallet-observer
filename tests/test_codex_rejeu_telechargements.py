import json

import codex_etude_rejeu_telechargements as etude
import pytest


def test_selection_chronologique_sans_source_locale(tmp_path):
    rows = [
        {"action": "ADD", "signal_source": source, "signal_ts_ms": t, "metaorder_id": str(t)}
        for t, source in [(5, "TELECHARGE_RECU_EXTERNE"), (1, "LOCAL"), (3, "TELECHARGE_RECU_EXTERNE")]
    ]
    (tmp_path / "metaordres.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    assert [r["signal_ts_ms"] for r in etude.selectionner(tmp_path, 1)] == [3]
    with pytest.raises(ValueError):
        etude.selectionner(tmp_path, 201)


def test_identite_de_carnet_incoherente_refusee(tmp_path):
    (tmp_path / "carnets.jsonl").write_text(
        json.dumps({"coin": "BTC", "carnets": [{"coin": "ETH"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="identité"):
        etude.charger_livres(tmp_path, {"BTC"})


def test_rejeu_historique_ne_produit_pas_de_preuve(monkeypatch):
    appels = []

    def replay(ordres, livres, **kwargs):
        appels.append(kwargs)
        return [], {"metaorders_considered": 1, "completed_positions": 0, "NO_BOOK": 1}

    monkeypatch.setattr(etude.replay, "replay_metaorders", replay)
    resultat = etude.rejouer([{}], {}, delai=250, horizon=300000)
    assert appels[0]["require_causal_observation"] is True
    assert appels[0]["require_local_forward_source"] is False
    assert appels[0]["economic_mode"] == "EXPLORATORY"
    assert resultat["preuve_economique"] is False and resultat["pnl_valide_usd"] is None
    assert resultat["couverture"]["status"] == "UNPROVEN"


def test_refus_capital_distincts_des_carnets_absents():
    diag = {"metaorders_considered": 50, "completed_positions": 1,
            "capital_cost_reserve_rejected": 47, "STALE_OR_MISSING_EXIT_BOOK": 2}
    assert etude.couverture_replay(diag)["unresolved"] == {"STALE_OR_MISSING_EXIT_BOOK": 2}
    diag.pop("STALE_OR_MISSING_EXIT_BOOK")
    diag["metaorders_considered"] = 48
    assert etude.couverture_replay(diag)["status"] == "NO_UNRESOLVED_REJECTION"
