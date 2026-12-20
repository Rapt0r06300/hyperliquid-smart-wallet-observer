"""Une modification des moteurs doit changer l'identité de l'expérience réelle."""

from tools import etude_copiabilite as etude


def test_identite_persistance_inclut_les_deux_moteurs(tmp_path, monkeypatch):
    monkeypatch.setattr(etude, "select_shards", lambda *_: ({"vault_portfolio": [{}]}, []))
    monkeypatch.setattr(etude, "experiment_identity", lambda *_: {
        "source_sha256": {"base": "a" * 64}, "corpus_sha256": "b" * 64,
        "config_sha256": "c" * 64, "price_source": "vault_portfolio"})
    monkeypatch.setattr(etude, "load_snapshots", lambda *_: iter(()))
    monkeypatch.setattr(etude, "fusionner_points", lambda *_: {})
    monkeypatch.setattr(etude, "donnees_consommees", lambda *_: {})
    monkeypatch.setattr(etude.persistence, "turnover_per_day", lambda *_: {})
    monkeypatch.setattr(etude.persistence, "run_persistence_study", lambda *a, **k: {"verdicts": []})
    monkeypatch.setattr(etude.leader_model, "run_leader_model_study", lambda *a, **k: {"verdict": {}})
    empreinte_modele = ["d" * 64]
    monkeypatch.setattr(etude, "_sha256_file", lambda p: (
        empreinte_modele[0] if p.name == "copy_vault_leader_model.py" else "e" * 64))
    avant = etude.run_persistance(tmp_path, write=False)["identity"]
    empreinte_modele[0] = "f" * 64
    apres = etude.run_persistance(tmp_path, write=False)["identity"]
    assert avant["experiment_id"] != apres["experiment_id"]
    assert apres["source_sha256"]["copy_vault_leader_model.py"] == "f" * 64
    assert apres["source_sha256"]["copy_vault_persistence.py"] == "e" * 64
