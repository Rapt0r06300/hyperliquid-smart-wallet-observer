"""C12/C13 — ne garder que les leaders qui PRÉDISENT (markout forward positif), jeter les contrariens."""
from __future__ import annotations

import math

import pytest

from hl_observer.copy_wallet.leader_markout import (
    MIN_EVENEMENTS, markout_fill_bps, markout_leader_bps, juger_leader, selectionner_leaders, copier_ce_leader,
)


def _fills(side, m0, m1, n):
    return [{"side": side, "mid_at_fill": m0, "mid_forward": m1} for _ in range(n)]


def test_markout_fill_signe_par_la_direction():
    assert markout_fill_bps("BUY", 100.0, 101.0) == pytest.approx(100.0)    # +1% = 100 bps, achat gagnant
    assert markout_fill_bps("SELL", 100.0, 101.0) == pytest.approx(-100.0)  # vente perdante
    assert markout_fill_bps("SELL", 100.0, 99.0) == pytest.approx(100.0)    # vente gagnante
    assert markout_fill_bps("BUY", 0.0, 1.0) is None                        # prix invalide


def test_markout_leader_ignore_les_entrees_non_mapping():
    markout, n = markout_leader_bps([
        None,
        {"side": "BUY", "mid_at_fill": 100.0, "mid_forward": 101.0},
    ])
    assert n == 1
    assert markout == pytest.approx(100.0)


def test_leader_predicteur_est_garde():
    v = juger_leader("0xPRED", _fills("BUY", 100.0, 100.5, 30))    # +50 bps constants
    assert v.predit is True and v.markout_moyen_bps == pytest.approx(50.0)


def test_leader_contrarien_est_rejete():
    v = juger_leader("0xCONTRA", _fills("BUY", 100.0, 99.5, 30))   # -50 bps : contrarien
    assert v.predit is False and v.motif == "LEADER_CONTRARIEN_OU_NEUTRE"


def test_deny_by_default_trop_peu_d_events():
    v = juger_leader("0xNEW", _fills("BUY", 100.0, 101.0, MIN_EVENEMENTS - 1))
    assert v.predit is False and v.motif == "TROP_PEU_D_EVENEMENTS"


def test_selection_met_les_predicteurs_devant():
    par_leader = {
        "pred": _fills("BUY", 100.0, 100.8, 25),      # +80
        "contra": _fills("BUY", 100.0, 99.0, 25),     # -100
        "faible": _fills("BUY", 100.0, 100.2, 25),    # +20
    }
    ordre = [v.adresse for v in selectionner_leaders(par_leader)]
    assert ordre[0] == "pred" and ordre[1] == "faible" and ordre[-1] == "contra"
    assert [v.predit for v in selectionner_leaders(par_leader)][:2] == [True, True]


def test_c13_filtre_live():
    assert copier_ce_leader(_fills("SELL", 100.0, 99.0, 30)) is True     # vente gagnante -> copier
    assert copier_ce_leader(_fills("SELL", 100.0, 101.0, 30)) is False   # vente perdante -> ne pas copier


@pytest.mark.parametrize("bad_price", [0.0, -1.0, float("nan"), float("inf"), -float("inf"), True, 10**400])
def test_prix_invalides_ne_produisent_jamais_un_markout(bad_price):
    assert markout_fill_bps("BUY", 100.0, bad_price) is None
    assert markout_fill_bps("BUY", bad_price, 101.0) is None


def test_une_cohorte_de_prix_futurs_non_finis_ne_peut_pas_etre_predictrice():
    rows = _fills("BUY", 100.0, float("nan"), MIN_EVENEMENTS)
    mean, count = markout_leader_bps(rows)

    assert mean is None
    assert count == 0
    verdict = juger_leader("0xBAD", rows)
    assert verdict.predit is False
    assert verdict.n_evenements == 0
    assert verdict.motif == "TROP_PEU_D_EVENEMENTS"


@pytest.mark.parametrize("threshold", [float("nan"), float("inf"), -float("inf"), True, 10**400])
def test_seuil_de_classement_invalide_ferme_le_filtre(threshold):
    verdict = juger_leader("0xPRED", _fills("BUY", 100.0, 101.0, MIN_EVENEMENTS), min_markout_bps=threshold)

    assert verdict.predit is False
    assert verdict.motif == "SEUIL_INVALIDE"
