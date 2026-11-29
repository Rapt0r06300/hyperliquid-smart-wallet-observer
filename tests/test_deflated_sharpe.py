"""ALPHA FIX-36 — Deflated Sharpe Ratio : un Sharpe choisi parmi beaucoup d'essais doit être déflaté."""

import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.research import deflated_sharpe as D  # noqa: E402


def test_phi_inv_quantiles_connus():
    assert abs(D._phi_inv(0.975) - 1.959964) < 1e-3       # z_{0.975}
    assert abs(D._phi_inv(0.5)) < 1e-6


def test_sharpe_max_croit_avec_le_nombre_dessais():
    s10 = D.sharpe_max_attendu(10, var_sr_trials=0.25)
    s1000 = D.sharpe_max_attendu(1000, var_sr_trials=0.25)
    assert 0 < s10 < s1000                                # plus on teste, plus le max sous H0 derive
    assert D.sharpe_max_attendu(1, 0.25) == 0.0           # 1 essai = pas de selection


def test_sharpe_max_refuse_un_compteur_ou_une_variance_invalides():
    for trials, variance in ((0, 0.1), (True, 0.1), (2.5, 0.1), (10, float("nan")), (10, -0.1)):
        with pytest.raises(ValueError):
            D.sharpe_max_attendu(trials, variance)


def test_dsr_deflate_un_sharpe_choisi_parmi_beaucoup():
    seul = D.deflated_sharpe(0.5, n_trials=1, var_sr_trials=0.0, n_obs=100)
    beaucoup = D.deflated_sharpe(0.5, n_trials=1000, var_sr_trials=0.25, n_obs=100)
    assert seul["dsr"] > 0.99                             # SR=0.5, 1 essai -> significatif
    assert beaucoup["dsr"] < 0.5                          # meme SR parmi 1000 essais -> insignifiant
    assert beaucoup["sr_max_attendu"] > 0.5              # la barre de selection depasse le SR observe


def test_dsr_entrees_insuffisantes_none():
    assert D.deflated_sharpe(1.0, n_trials=1, var_sr_trials=0.1, n_obs=1) is None   # <2 obs -> None


def test_dsr_refuse_les_moments_et_dimensions_statistiques_invalides():
    cas = (
        (float("nan"), 10, 0.1, 100, 0.0, 3.0),
        (1.0, 2.5, 0.1, 100, 0.0, 3.0),
        (1.0, True, 0.1, 100, 0.0, 3.0),
        (1.0, 10, float("nan"), 100, 0.0, 3.0),
        (2.0, 10, 0.1, 100, 100.0, 3.0),  # moments incoherents : variance asymptotique <= 0
    )
    for sr, trials, variance, observations, skew, kurt in cas:
        assert D.deflated_sharpe(sr, n_trials=trials, var_sr_trials=variance, n_obs=observations,
                                 skew=skew, kurt=kurt) is None


def test_dsr_correspond_a_la_formule_de_reference_sur_un_cas_non_normal():
    result = D.deflated_sharpe(1.25, n_trials=25, var_sr_trials=0.36, n_obs=252, skew=-0.4, kurt=5.5)
    assert result == pytest.approx({"dsr": 0.675045, "sr_max_attendu": 1.198290, "z": 0.4539}, abs=1e-6)


def test_sharpe_depuis_votes():
    assert D.sharpe_depuis_votes([1.0]) is None                     # <2 votes
    assert D.sharpe_depuis_votes([5.0, 5.0, 5.0]) is None           # dispersion nulle -> non defini
    sr = D.sharpe_depuis_votes([2.0, 0.0, 2.0, 0.0])
    assert sr is not None and sr > 0


def test_sharpe_depuis_votes_utilise_lecart_type_echantillonnal():
    # Pour [1, 2], la moyenne vaut 1.5 et l'ecart-type echantillonnal vaut 1/sqrt(2).
    # L'ecart-type population (0.5) gonflerait le Sharpe de 2.12 a 3.0.
    assert D.sharpe_depuis_votes([1.0, 2.0]) == pytest.approx(2.1213203436)
