"""Contrôles causaux du veto exploratoire entre vaults."""
import io
import json

import pytest

from tools import codex_etude_desaccord_vaults as etude


def signal(ts=1_000_000, ident="e", direction=1, vault="a", coin="ETH"):
    source = "TELECHARGE_RECU_EXTERNE"
    return {"signal_ts_ms": ts, "first_event_id": ident, "direction": direction, "coin": coin,
            "vault": vault, "signal_source": source, "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN",
            "causal_forward_eligible": True, "member_events": [
                {"event_id": ident, "ts_ms": ts - 10, "local_receipt_at_ms": ts,
                 "source": source, "causal_forward_eligible": True}]}


def test_veto_exclut_soi_futur_et_evenement_identique():
    cible = signal()
    passe = [(699_999, -1, "b", "ancien"), (700_000, 1, "b", "debut"),
             (800_000, -1, "a", "soi"), (900_000, -1, "b", "e"),
             (1_000_000, -1, "c", "simultane"), (1_000_001, -1, "c", "futur")]
    assert etude.classer(cible, passe, 1) == "ALIGNE_OBSERVE"
    assert etude.classer(cible, sorted([*passe, (950_000, -1, "b", "autre")]), 1) == "MIXTE_OBSERVE"


def test_opposition_fenetre_incomplete_et_absence_non_prouvee():
    cible = signal()
    assert etude.classer(cible, [(900_000, -1, "b", "x")], 1) == "OPPOSE_OBSERVE"
    assert etude.classer(cible, [], 700_001) == "FENETRE_INCOMPLETE"
    assert etude.classer(cible, [], 700_000) == "AUCUN_AUTRE_OBSERVE"
    assert etude.classer({**cible, "direction": True}, [], 1) == "SIGNAL_INCONNU"


def test_historique_dedoublonne_et_refuse_les_contradictions():
    cible = signal()
    ancien = signal(900_000, "x", -1, "b")
    flux = io.StringIO("\n".join(json.dumps(r) for r in (ancien, ancien)))
    assert etude.historiques(flux, [cible]) == {"ETH": [(900_000, -1, "b", "x")]}
    contradictoire = {**ancien, "direction": 1}
    flux = io.StringIO("\n".join(json.dumps(r) for r in (ancien, contradictoire)))
    with pytest.raises(ValueError, match="contradictoire"):
        etude.historiques(flux, [cible])


def test_rejeu_garde_le_meme_temoin_et_refuse_les_fenetres_incompletes(tmp_path, monkeypatch):
    cible, autre = signal(), signal(900_000, "x", -1, "b")
    (tmp_path / "metaordres.jsonl").write_text(json.dumps(autre) + "\n" + json.dumps(cible), encoding="utf-8")
    manifeste = {"source_du_corpus": "TELECHARGEMENTS", "tranche_debut_ms": 600_000, "tranche_fin_ms": 1_100_000}
    monkeypatch.setattr(etude, "verifier_tranche_preparee", lambda _: manifeste)
    monkeypatch.setattr(etude.audit, "echantillon", lambda *a: [cible])
    monkeypatch.setattr(etude, "charger_livres", lambda *a: {})
    monkeypatch.setattr(etude, "rejouer", lambda rows, books, **kw: {"count": len(rows)})
    resultat = etude.etudier(tmp_path)
    assert resultat["signaux_groupes"]["TEMOIN"] == 1
    assert resultat["signaux_groupes"]["VETO_OPPOSITION"] == 0
    assert resultat["replays"]["OPPOSE_OBSERVE"] == {"count": 1}
    assert resultat["preuve_economique"] is False
