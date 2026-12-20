"""Les propositions de recherche restent distinctes et ne sont jamais des preuves."""

from tools import codex_copyvault_hypotheses as hypotheses


def test_propositions_documentees_identifiees_et_non_promues():
    propositions = hypotheses.construire([])
    ids = [p["hypothesis_id"] for p in propositions]
    assert len(ids) == len(set(ids))
    for proposition in propositions[-len(hypotheses.PROPOSITIONS_DOCUMENTEES):]:
        assert proposition["source_refs"]
        assert proposition["family"] == "copy_vault"
        assert proposition["verdict"] == "PROPOSED_NOT_TESTED"
        assert proposition["economic_progress"]["headroom_proven"] is False
