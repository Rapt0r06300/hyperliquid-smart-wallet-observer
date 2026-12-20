from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


@pytest.fixture
def retour():
    import importlib.util
    assert importlib.util.find_spec("labo_rapport_experimental") is not None, "Rapport pas encore branché"
    import labo_rapport_experimental as module
    return module


def _rapport(retour, etat="MESUREE_TRAIN"):
    return retour.produire("corpus-entier", 7, [
        ({"indice": i, "source": "ia"}, {"parameters": {"x": i}, "note": -i,
         "daily_mean_usd_per_active_day": -.01 * i, "closed_trade_count": 30,
         "train_reasons": ["sample_too_small"] if i == 2 else [], "data_complete": True})
        for i in range(1, 5)
    ], {"etat": etat, "indices": [1, 2, 3, 4], "notes_pb": [-1, -2, -3, -4]})


def test_comparaison_incomplete_aucun_effet_publie(retour):
    r = _rapport(retour, "NON_MESURABLE")
    assert r["comparaison"]["etat"] == "NON_MESURABLE"
    assert "ecarts_pb" not in r["comparaison"]
    assert not any(f["type"] == "COMPARAISON" for f in r["faits"])


def test_rapport_empreinte_et_reponse_liee(retour):
    r = _rapport(retour)
    assert retour.verifie(r, "corpus-entier", 7)
    assert not retour.verifie(r, "autre", 7)
    r2 = json.loads(json.dumps(r))
    r2["essais"][0]["net_usd_jour_actif"] += 1
    assert not retour.verifie(r2, "corpus-entier", 7)
    fact = next(f for f in r["faits"] if f["type"] == "COMPARAISON")
    reponse = {"rapport_id": r["rapport_id"], "fait_id": fact["id"], "constat": fact["constat"],
               "hypothese": "La sélection écarte les mauvais signaux.",
               "falsification": "Le témoin fait aussi bien après frais."}
    assert retour.reponse_valide(reponse, r)
    assert not retour.reponse_valide({**reponse, "rapport_id": "ancien"}, r)
    assert not retour.reponse_valide({**reponse, "constat": "inventé"}, r)
    assert not retour.reponse_valide({**reponse, "falsification": " "}, r)


def test_net_sans_brut_ne_prouve_pas_un_effet_des_frais(retour):
    r = _rapport(retour)
    assert all(e["brut_usd_jour_actif"] is None for e in r["essais"])
    assert not any(f["type"] == "COUTS" for f in r["faits"])
    assert r["portee"] == "TRAIN"


def test_ollama_doit_citer_le_rapport_pour_que_son_essai_soit_jouable(retour, monkeypatch):
    from contextlib import nullcontext
    import labo_cerveau as cerveau

    rapport = _rapport(retour)
    exemple = rapport["faits"][0]
    reponse = {"idee": "Raccord", "propositions": [{"x": 1}],
               "fait_id": exemple["id"], "constat": exemple["constat"],
               "hypothese": "Tester une condition différente.",
               "falsification": "Le témoin fait aussi bien après frais.",
               "rapport_id": "rapport périmé"}
    monkeypatch.setattr(cerveau.ia, "ou_tourner", lambda: ("gpu", None))
    monkeypatch.setattr(cerveau.ia, "serveur_a_la_demande", lambda **_: nullcontext(True))
    monkeypatch.setattr(cerveau.ia, "modele_pour", lambda _: "qwen3:14b")
    monkeypatch.setattr(cerveau.ia, "contexte_pour", lambda _: 4096)

    def demander(messages, schema, **_):
        assert rapport["rapport_id"] in json.dumps(messages)
        assert "fait_id" in schema["required"]
        return dict(reponse)

    monkeypatch.setattr(cerveau.ia, "demander", demander)
    opts = dict(lecons={}, noms=["x"], domaines={"x": [1, 2]}, historique=[], combien=2,
                graine=2, rapport_train=rapport, dire=lambda _: None)
    refusee = cerveau.proposer_avec_ollama(**opts)
    assert refusee["etat"] == "RAPPORT_NON_EXPLOITE"
    assert refusee["propositions"] == []
    reponse["rapport_id"] = rapport["rapport_id"]
    admise = cerveau.proposer_avec_ollama(**opts)
    assert admise["propositions"] == [{"x": 1}]
    assert admise["lecture_rapport"]["fait_id"] == exemple["id"]


def test_rapport_local_seulement_apres_lot_conclu(retour, tmp_path):
    import labo_cerveau as cerveau

    campagne = "corpus-entier"
    choix = [{"indice": 1, "source": "statistique"}, {"indice": 2, "source": "statistique"}]
    registre = [{"lot": 1, "choix": choix}]
    essais = [{"sequence_index": i, "parameters": {"x": i}, "closed_trade_count": 40,
               "data_complete": True, "daily_mean_usd_per_active_day": -.02} for i in (1, 2)]
    cerveau._ecrire_json(tmp_path / cerveau.BILAN, {"lot": 1, "campagne": campagne, "lots_conclus": [1]})
    assert cerveau._rapport_precedent(tmp_path, campagne, registre, set(), essais, ecrire=True) is None
    assert cerveau._rapport_precedent(tmp_path, campagne, registre, {1}, essais[:1], ecrire=True) is None
    rapport = cerveau._rapport_precedent(tmp_path, campagne, registre, {1}, essais, ecrire=True)
    assert retour.verifie(rapport, campagne, 1)
    assert json.loads(cerveau._fichier_rapport(tmp_path, 1).read_text(encoding="utf-8")) == rapport
