import json

import pytest

from hl_observer.backtesting.copy_vault_labo_deux_phases import (
    TranchePreparéeInvalide,
    preparer_tranche,
    verifier_tranche_preparee,
)


def _provenance():
    return {"empreintes": {"sqd/jour.parquet": "a" * 64}, "regles_du_pont": {"version": "test"},
            "audit_lecteur": {"jours_sans_fills": []}, "audit_fills": {}, "audit_carnets": {}}


def test_provenance_directe_liee_a_la_tranche_et_aux_octets(tmp_path):
    preparer_tranche(metaordres=[], carnets={}, sortie=tmp_path, tranche=(1, 2), identite=tmp_path.name,
                     provenance_telechargements=_provenance())
    assert verifier_tranche_preparee(tmp_path, attendue=(1, 2), source_attendue="TELECHARGEMENTS")["source_du_corpus"] == "TELECHARGEMENTS"
    with pytest.raises(TranchePreparéeInvalide, match="source"):
        verifier_tranche_preparee(tmp_path, source_attendue="COFFRE")
    p = tmp_path / "PROVENANCE_TELECHARGEMENTS.json"
    p.write_text(json.dumps({"schema": "faux"}), encoding="utf-8")
    with pytest.raises(TranchePreparéeInvalide, match="provenance"):
        verifier_tranche_preparee(tmp_path)
    p.unlink()
    with pytest.raises(TranchePreparéeInvalide, match="provenance"):
        verifier_tranche_preparee(tmp_path)


def test_provenance_sans_empreinte_refusee(tmp_path):
    preuve = _provenance()
    preuve["empreintes"] = {}
    with pytest.raises(ValueError, match="empreintes"):
        preparer_tranche(metaordres=[], carnets={}, sortie=tmp_path, tranche=(1, 2),
                         provenance_telechargements=preuve)
    assert not (tmp_path / "MANIFESTE.json").exists()


def test_jour_sqd_manquant_refuse_la_tranche(tmp_path):
    preuve = _provenance()
    preuve["audit_lecteur"]["jours_sans_fills"] = ["2026-12-15"]
    with pytest.raises(ValueError, match=r"fichier\(s\) SQD absent\(s\)"):
        preparer_tranche(metaordres=[], carnets={}, sortie=tmp_path, tranche=(1, 2),
                         provenance_telechargements=preuve)
    assert not (tmp_path / "MANIFESTE.json").exists()


def test_identite_du_rejeu_lie_les_octets_sources_meme_si_les_rubans_sont_identiques(tmp_path):
    from hl_observer.backtesting.copy_vault_labo_deux_phases import (
        ecart_avec_le_manifeste,
        manifeste_de_provenance_locale,
    )

    corpus = tmp_path / "corpus"
    dossier = corpus / "t1"
    preuve = _provenance()
    preparer_tranche(metaordres=[], carnets={}, sortie=dossier, tranche=(1, 2),
                     provenance_telechargements=preuve)
    premier = manifeste_de_provenance_locale(tmp_path, corpus=corpus)
    assert ecart_avec_le_manifeste(premier, tmp_path, corpus) is None

    preuve["empreintes"]["sqd/jour.parquet"] = "b" * 64
    preparer_tranche(metaordres=[], carnets={}, sortie=dossier, tranche=(1, 2),
                     provenance_telechargements=preuve)
    second = manifeste_de_provenance_locale(tmp_path, corpus=corpus)
    assert premier["source_asset_inventory_sha256"] == second["source_asset_inventory_sha256"]
    assert premier["selection_digest"] != second["selection_digest"]
    assert ecart_avec_le_manifeste(premier, tmp_path, corpus) is not None


def test_recu_telechargements_exige_une_provenance_liee_a_la_selection():
    from hl_observer.backtesting.copy_vault_local_lab import (
        _source_asset_inventory_error,
        _source_asset_inventory_sha256,
        _source_selection_digest,
    )

    assets = [{"dataset_id": "t1/metaordres", "family": "copy_vault_fills", "bytes": 1,
               "sha256": "a" * 64, "release_tag": "local", "release_asset": "t1",
               "manifest_path": "t1/MANIFESTE.json"}]
    manifeste = {"source_du_corpus": "TELECHARGEMENTS", "source_index_sha256": "b" * 64,
                 "verified_source_assets": assets, "source_asset_inventory_count": 1,
                 "source_asset_inventory_complete": True,
                 "source_asset_inventory_sha256": _source_asset_inventory_sha256(assets),
                 "source_provenance_sha256": "c" * 64,
                 "selection_digest": _source_selection_digest("b" * 64, assets, provenance_sha256="c" * 64)}
    assert _source_asset_inventory_error(manifeste) is None
    assert _source_asset_inventory_error({**manifeste, "source_provenance_sha256": "d" * 64}) is not None
    del manifeste["source_provenance_sha256"]
    assert _source_asset_inventory_error(manifeste) is not None


@pytest.mark.parametrize("seconde_source", ["COFFRE", "AUTRES_REGLES"])
def test_corpus_mixte_ou_regles_differentes_refuses(tmp_path, seconde_source):
    from hl_observer.backtesting.copy_vault_labo_deux_phases import charger_tranches_preparees

    preparer_tranche(metaordres=[], carnets={}, sortie=tmp_path / "t1", tranche=(1, 2),
                     provenance_telechargements=_provenance())
    seconde = _provenance()
    seconde["regles_du_pont"] = {"version": "autre"}
    preparer_tranche(metaordres=[], carnets={}, sortie=tmp_path / "t2", tranche=(3, 4),
                     provenance_telechargements=None if seconde_source == "COFFRE" else seconde)
    with pytest.raises(TranchePreparéeInvalide, match="mélangées"):
        charger_tranches_preparees(tmp_path)


@pytest.mark.parametrize("sha_second", ["a" * 64, "b" * 64])
def test_un_meme_fichier_source_ne_peut_pas_changer_entre_tranches(tmp_path, sha_second):
    from hl_observer.backtesting.copy_vault_labo_deux_phases import charger_tranches_preparees
    from hl_observer.backtesting.copy_vault_telechargements_vers_labo import REGLES_DU_PONT
    from hl_observer.research.semantic_availability import sonder_tranches

    references = []
    for nom, bornes, sha in (("t1", (1, 2), "a" * 64), ("t2", (3, 4), sha_second)):
        preuve = _provenance()
        preuve["empreintes"]["sqd/jour.parquet"] = sha
        preuve["regles_du_pont"] = dict(REGLES_DU_PONT)
        manifeste = preparer_tranche(metaordres=[], carnets={}, sortie=tmp_path / nom, tranche=bornes,
                                     provenance_telechargements=preuve)
        references.append({"tranche": nom, **{k: manifeste[k] for k in ("sha256_metaordres", "sha256_carnets")}})
    reference = tmp_path / "reference.json"
    reference.write_text(json.dumps({"tranches": references}), encoding="utf-8")

    if sha_second == "a" * 64:
        assert charger_tranches_preparees(tmp_path)[2]["tranches_chargees"] == 2
        assert len(sonder_tranches(tmp_path, reference)["tranches"]) == 2
    else:
        with pytest.raises(TranchePreparéeInvalide, match="empreinte.*source|source.*empreinte"):
            charger_tranches_preparees(tmp_path)
        from hl_observer.backtesting.copy_vault_labo_deux_phases import manifeste_de_provenance_locale

        with pytest.raises(TranchePreparéeInvalide, match="empreinte.*source|source.*empreinte"):
            manifeste_de_provenance_locale(tmp_path, corpus=tmp_path)
        with pytest.raises(ValueError, match="empreinte.*source|source.*empreinte"):
            sonder_tranches(tmp_path, reference)
