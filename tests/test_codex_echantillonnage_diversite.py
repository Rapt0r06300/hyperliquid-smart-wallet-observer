"""La sélection expérimentale conserve le budget et les configurations rares."""
import pytest

from tools.codex_echantillonnage_diversite import indices_diversite


def test_conserve_une_occurrence_des_configurations_rares():
    reglages = [{"a": 0} for _ in range(90)] + [{"a": 1}, {"a": 2}, {"a": 3}]
    indices = indices_diversite(reglages, ["a"], 10)
    assert len(indices) == 10
    assert indices == sorted(set(indices))
    assert {reglages[i]["a"] for i in indices} == {0, 1, 2, 3}
    assert indices == indices_diversite(reglages, ["a"], 10)


@pytest.mark.parametrize("n,limite", [(0, 1), (2, 5), (10, 1), (767, 384), (1000, 17)])
def test_budget_et_ordre(n, limite):
    indices = indices_diversite([{"a": i % 23} for i in range(n)], ["a"], limite)
    assert len(indices) == min(n, limite)
    assert indices == sorted(set(indices))
    assert all(0 <= i < n for i in indices)


@pytest.mark.parametrize("limite", [0, -1, True])
def test_budget_invalide_refuse(limite):
    with pytest.raises(ValueError):
        indices_diversite([{"a": 1}], ["a"], limite)
