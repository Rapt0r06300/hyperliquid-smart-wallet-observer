"""Contrats des propositions de recherche Copy-Vault."""
from hl_observer.research.hypothesis_ledger import semantic_fingerprint, validate_record
from tools.codex_copyvault_hypotheses import construire


def test_propositions_distinctes_et_non_promeues():
    propositions = construire([])
    assert len(propositions) == 18
    assert len({semantic_fingerprint(p) for p in propositions}) == len(propositions)
    for proposition in propositions:
        assert validate_record(proposition)["family"] == "copy_vault"
        assert proposition["stage"] == "DISCOVERY"
        assert proposition["economic_progress"]["headroom_proven"] is False
        assert proposition["trial_count"] == 0
