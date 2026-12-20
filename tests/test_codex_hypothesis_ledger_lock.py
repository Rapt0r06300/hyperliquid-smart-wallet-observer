"""L'enregistrement scientifique respecte le verrou d'écriture partagé."""
import pytest

from hl_observer.alerts.durability import SingleWriterFileLock
from hl_observer.research.hypothesis_ledger import HypothesisValidationError, append_record, load_records


def test_ecriture_refusee_pendant_un_autre_verrou(tmp_path):
    cible = tmp_path / "ledger.jsonl"
    record = {"record_id": "R-1", "hypothesis_id": "H-1", "family": "copy_vault",
              "stage": "DISCOVERY", "change_class": "NEW_MECHANISM", "mechanism": "test",
              "data_surfaces": ["leader_fills"], "temporal_operator": "past only",
              "prediction_target": "net pnl", "execution_translation": "paper",
              "rationale": "test", "falsification_test": "reject if no gain"}
    with SingleWriterFileLock(cible.with_suffix(".jsonl.lock")):
        with pytest.raises(HypothesisValidationError, match="writer already active"):
            append_record(cible, record)
        assert not cible.exists()
    append_record(cible, record)
    with pytest.raises(HypothesisValidationError, match="already exists"):
        append_record(cible, record)
    assert len(load_records(cible)) == 1
