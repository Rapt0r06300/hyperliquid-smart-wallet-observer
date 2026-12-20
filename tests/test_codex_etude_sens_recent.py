import json

from tools import codex_etude_sens_recent as etude


def signal(ts, ident, direction):
    source = "TELECHARGE_RECU_EXTERNE"
    return {"signal_ts_ms": ts, "first_event_id": ident, "direction": direction, "coin": "ETH",
            "vault": "vault-a", "signal_source": source, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "causal_forward_eligible": True, "member_events": [
                {"event_id": ident, "source": source, "ts_ms": ts - 1,
                 "local_receipt_at_ms": ts, "causal_forward_eligible": True}]}


def test_groupes_rejoues_separement_et_sources_externes_requises(tmp_path, monkeypatch):
    cible = signal(4_000_000, "cible", 1)
    precedent = signal(3_900_000, "precedent", -1)
    (tmp_path / "metaordres.jsonl").write_text(json.dumps(precedent) + "\n" + json.dumps(cible) + "\n",
                                              encoding="utf-8")
    manifeste = {"source_du_corpus": "TELECHARGEMENTS", "tranche_debut_ms": 1_000_000,
                 "tranche_fin_ms": 5_000_000, "sha256_metaordres": "a", "sha256_carnets": "b"}
    monkeypatch.setattr(etude, "verifier_tranche_preparee", lambda _: manifeste)
    monkeypatch.setattr(etude.audit, "echantillon", lambda *args: [cible])
    monkeypatch.setattr(etude, "charger_livres", lambda *args: {})
    monkeypatch.setattr(etude, "rejouer", lambda rows, books, **kwargs: {"count": len(rows)})
    result = etude.etudier(tmp_path)
    assert result["signaux_groupes"]["SENS_OPPOSE_OBSERVE"] == 1
    assert result["replays"]["SENS_OPPOSE_OBSERVE"] == {"count": 1}
    assert result["replays"]["MEME_SENS_OBSERVE"] is None
    assert result["preuve_economique"] is False
