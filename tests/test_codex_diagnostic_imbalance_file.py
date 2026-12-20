"""Le diagnostic distingue absence, ancienneté et ambiguïté sans regarder le futur."""
import pytest

from tools.codex_diagnostic_imbalance_file import raison


@pytest.mark.parametrize("dates,attendu", [
    ([], "AUCUN_CARNET_COIN"),
    ([100_000, 100_001], "AUCUN_AVANT_SIGNAL"),
    ([97_499, 100_001], "CARNET_TROP_ANCIEN"),
    ([99_999, 99_999, 100_001], "HORODATAGE_AMBIGU"),
])
def test_raisons(dates, attendu):
    assert raison(100_000, (dates, [{} for _ in dates]), 2_500) == attendu


def test_reference_admissible_ne_doit_pas_etre_diagnostiquee():
    with pytest.raises(ValueError):
        raison(100_000, ([97_500], [{}]), 2_500)
