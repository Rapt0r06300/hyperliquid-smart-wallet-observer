"""Le banc multi-campagnes conserve les preuves de comparaison et les empreintes."""

import json

from tools import labo_banc_multi_campagnes as multi


def test_comparaison_blocs_exclut_les_absences():
    resultat = multi.comparer_blocs({
        "reference": {"par_bloc": [{"bloc": 1, "rang": 0.2, "quart": None},
                                  {"bloc": 2, "rang": 0.9, "quart": 0.8}]},
        "candidat": {"par_bloc": [{"bloc": 1, "rang": 0.1, "quart": 0.5}]},
    })
    assert resultat["rang"] == {"blocs_communs": 1, "moyennes": {"reference": 0.2, "candidat": 0.1}}
    assert resultat["quart"]["blocs_communs"] == 0


def test_rapport_multi_identifie_code_et_comparaisons(tmp_path, monkeypatch):
    campagne = tmp_path / "campagne"
    campagne.mkdir()
    (campagne / "TRIALS.jsonl").write_text(json.dumps({"note": 1}) + "\n", encoding="utf-8")
    monkeypatch.setattr(multi.cerveau, "moteur_du_labo", lambda: ({}, None))
    monkeypatch.setattr(multi.cerveau, "domaines_utiles", lambda _: {})
    monkeypatch.setattr(multi.cerveau, "strates", lambda _: ())
    monkeypatch.setattr(multi.cerveau, "alleger", lambda x: x)
    monkeypatch.setattr(multi.banc, "evaluer", lambda *a, **k: {
        "couverture": {}, "methodes": {}, "comparaison_rang_appariee": {"meilleure": None},
    })
    rapport = multi.evaluer_campagnes(tmp_path)
    assert rapport["schema"].endswith("v2")
    assert len(rapport["code_sha256"]["tools/labo_banc_prediction.py"]) == 64
    assert rapport["campagnes"][0]["comparaison_rang_appariee"]["meilleure"] is None
