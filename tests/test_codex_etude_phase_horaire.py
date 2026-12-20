import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import codex_etude_phase_horaire as etude  # noqa: E402


@pytest.mark.parametrize(("instant", "classe"), [
    (None, "INCONNU"), (True, "INCONNU"), (0, "INCONNU"),
    (3_600_000, "FRONTIERE"), (3_600_001, "APRES"), (3_900_000, "APRES"),
    (3_900_001, "HORS_FENETRE"), (6_899_999, "HORS_FENETRE"),
    (6_900_000, "AVANT"), (7_199_999, "AVANT"), (7_200_000, "FRONTIERE"),
])
def test_fenetres_utc_sans_chevauchement(instant, classe):
    assert etude.classer(instant) == classe


def test_corpus_local_non_externe_refuse(tmp_path, monkeypatch):
    monkeypatch.setattr(etude, "verifier_tranche_preparee", lambda _: {"source_du_corpus": "LOCAL"})
    with pytest.raises(ValueError, match="non externe"):
        etude.etudier(tmp_path)
