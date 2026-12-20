"""La sélection temporelle est bornée, reproductible et sans notes futures."""
import pytest

from tools.codex_banc_echantillonnage import indices_stratifies


@pytest.mark.parametrize("n,limite", [(0, 3), (3, 5), (767, 384), (1000, 17)])
def test_indices_bornes_et_reproductibles(n, limite):
    indices = indices_stratifies(n, limite)
    assert len(indices) == min(n, limite)
    assert indices == sorted(set(indices))
    assert indices == indices_stratifies(n, limite)
    if n > limite:
        assert all(k * n // limite <= i < (k + 1) * n // limite for k, i in enumerate(indices))


@pytest.mark.parametrize("n,limite", [(-1, 2), (3, 0), (True, 4), (4, False)])
def test_tailles_invalides_refusees(n, limite):
    with pytest.raises(ValueError):
        indices_stratifies(n, limite)
