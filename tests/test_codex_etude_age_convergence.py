"""Contrôles de causalité de l'étude de convergence entre vaults."""
import json

import pytest

from tools import codex_etude_age_convergence as etude


def signal():
    source = "TELECHARGE_RECU_EXTERNE"
    return {"signal_ts_ms": 1_000_000, "first_event_id": "cible", "direction": 1,
            "coin": "ETH", "vault": "a", "signal_source": source,
            "signal_time_basis": "EXTERNAL_RECEIPT_WITH_MARGIN", "causal_forward_eligible": True,
            "member_events": [{"event_id": "cible", "ts_ms": 999_990,
                               "local_receipt_at_ms": 1_000_000, "source": source,
                               "causal_forward_eligible": True}]}


def test_age_et_etalement_excluent_soi_futur_et_simultane():
    passe = [(699_999, 1, "b", "hors"), (700_000, 1, "b", "b1"),
             (950_000, 1, "c", "c1"), (970_000, 1, "d", "d1"),
             (980_000, -1, "a", "soi"), (990_000, -1, "b", "cible"),
             (1_000_000, -1, "e", "simultane"), (1_000_001, -1, "f", "futur")]
    resultat = etude.classer(signal(), passe, 1)
    assert resultat == {"classe": "ALIGNE_RECENT", "age_ms": 30_000,
                        "vaults_alignes": 3, "etagee": True}
    assert etude.classer(signal(), passe[:-2], 1) == resultat


def test_seuils_distinction_des_vaults_et_opposition():
    assert etude.classer(signal(), [(969_999, 1, "b", "x")], 1)["classe"] == "ALIGNE_ANCIEN"
    r = etude.classer(signal(), [(970_000, 1, "b", "x"), (990_000, 1, "b", "y")], 1)
    assert r["classe"] == "ALIGNE_RECENT" and r["etagee"] is False
    r = etude.classer(signal(), [(970_000, 1, "b", "x"), (990_000, -1, "c", "y")], 1)
    assert r["classe"] == "MIXTE_OBSERVE" and r["etagee"] is False


def test_donnees_incompletes_et_source_invalide():
    assert etude.classer(signal(), [], 700_001)["classe"] == "FENETRE_INCOMPLETE"
    assert etude.classer(signal(), [], 700_000)["classe"] == "AUCUN_AUTRE_OBSERVE"
    assert etude.classer({**signal(), "signal_source": "BACKFILL"}, [], 1)["classe"] == "SIGNAL_INCONNU"


def test_rejeu_partage_le_temoin_et_ne_fabrique_pas_un_ecart(tmp_path, monkeypatch):
    cible = signal()
    autre = {**signal(), "first_event_id": "autre", "vault": "b", "signal_ts_ms": 980_000}
    autre["member_events"] = [{**autre["member_events"][0], "event_id": "autre",
                               "ts_ms": 979_990, "local_receipt_at_ms": 980_000}]
    (tmp_path / "metaordres.jsonl").write_text(json.dumps(autre) + "\n" + json.dumps(cible), encoding="utf-8")
    manifeste = {"source_du_corpus": "TELECHARGEMENTS", "tranche_debut_ms": 600_000, "tranche_fin_ms": 1_100_000}
    monkeypatch.setattr(etude.base, "verifier_tranche_preparee", lambda _: manifeste)
    monkeypatch.setattr(etude.base.audit, "echantillon", lambda *args: [cible])
    monkeypatch.setattr(etude.base, "charger_livres", lambda *args: {})
    monkeypatch.setattr(etude.base, "rejouer", lambda rows, books, **kwargs: {
        "pnl_paper_exploratoire_exact_usd": None, "positions": len(rows)})
    resultat = etude.etudier(tmp_path)
    assert resultat["signaux_groupes"]["TEMOIN"] == 1
    assert resultat["signaux_groupes"]["ALIGNE_RECENT"] == 1
    assert resultat["ecart_net_vs_temoin"]["ALIGNE_RECENT"] is None
    assert resultat["preuve_economique"] is False


def test_ecart_uniquement_sur_deux_portefeuilles_mesures():
    assert etude.ecart({"pnl_paper_exploratoire_exact_usd": "1.25"},
                       {"pnl_paper_exploratoire_exact_usd": "-0.10"}) == "1.35"
    assert etude.ecart(None, {}) is None
    assert etude.ecart({"pnl_paper_exploratoire_exact_usd": None}, {}) is None

@pytest.mark.parametrize("valeur", ["NaN", "Infinity", "-Infinity", "inconnu", True])
def test_ecart_refuse_les_montants_non_mesurables(valeur):
    assert etude.ecart({"pnl_paper_exploratoire_exact_usd": valeur},
                       {"pnl_paper_exploratoire_exact_usd": "1"}) is None
