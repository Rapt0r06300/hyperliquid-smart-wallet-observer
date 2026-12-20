"""CROISSANCE COMPOSÉE PAR PALIERS : réinvestir les gains et monter la mise petit à petit vers le max. PAPER, pur.

DEMANDE DE FLORENT (20/12/2026) : « Il faut qu'on adopte une genre de technique de croissance exponentielle avec le
pnl, petit à petit vers le max ».

Ce qui est vérifié ici :
- les gains réinvestis font mieux que la mise fixe quand la stratégie gagne vraiment ;
- la mise monte par paliers (au plus +20 % par jour) et ne dépasse jamais le max ;
- une stratégie qui perd n'est jamais grossie (le sizing multiplie, il ne change pas le signe) ;
- aucune fuite temporelle : la mise d'un jour ne dépend que des jours passés ;
- le frein en repli, la ruine, les entrées invalides refusées.
"""
from __future__ import annotations

import math

import pytest

from hl_observer.research import croissance_composee as cc

REGLE = cc.Regle()
GAGNANTE = [2.0, 1.0, 3.0, 2.0, 1.5] * 12          # 60 jours actifs, +1,9 $ par jour pour 100 $ de référence
PERDANTE = [-2.0, 1.0, -3.0, 0.5, -1.5] * 12        # -1,0 $ par jour


def test_les_gains_reinvestis_font_mieux_que_la_mise_fixe_quand_la_strategie_gagne() -> None:
    p = cc.simuler(GAGNANTE)
    assert p.jours == 60 and not p.ruine
    assert p.capital_mise_fixe_usd == pytest.approx(100.0 + sum(GAGNANTE))
    assert p.capital_final_usd > p.capital_mise_fixe_usd, "c'est tout l'intérêt de réinvestir"
    assert p.multiplicateurs[-1] == pytest.approx(REGLE.plafond), "le max est atteint au bout du compte"


def test_la_mise_monte_petit_a_petit_et_jamais_au_dela_du_max() -> None:
    m = cc.simuler(GAGNANTE).multiplicateurs
    assert m[:REGLE.jours_min] == (REGLE.multiplicateur_essai,) * REGLE.jours_min, "pas de preuve : mise d'essai"
    for avant, apres in zip(m, m[1:], strict=False):
        assert apres <= avant * (1.0 + REGLE.palier) + 1e-12, "au plus un palier de hausse par jour"
    assert max(m) <= REGLE.plafond
    assert sum(1 for x in m if x < REGLE.plafond) >= 10, "de la mise d'essai au max : plusieurs jours, pas d'un coup"
    plus_bas = cc.simuler(GAGNANTE, regle=cc.Regle(plafond=0.5)).multiplicateurs
    assert max(plus_bas) == pytest.approx(0.5)


def test_une_strategie_qui_perd_n_est_jamais_grossie() -> None:
    """Loi ``rendement_negatif_domine`` : le sizing multiplie, il ne change pas le signe."""
    p = cc.simuler(PERDANTE)
    assert max(p.multiplicateurs) <= REGLE.multiplicateur_essai
    assert p.capital_final_usd < 100.0, "elle perd quand même"
    assert p.capital_final_usd > p.capital_mise_fixe_usd, "mais moins qu'à pleine mise"


def test_aucune_fuite_temporelle() -> None:
    debut = GAGNANTE[:30]
    a = cc.simuler(debut + [5.0] * 30).multiplicateurs
    b = cc.simuler(debut + [-30.0] * 30).multiplicateurs
    assert a[:31] == b[:31], "la mise du jour 31 ne connaît que les 30 jours passés"
    assert a[31] != b[31]


def test_la_cible_est_le_demi_kelly_sur_l_estimation_prudente() -> None:
    passes = [0.12, -0.08] * 50          # +2 % par jour en moyenne, mais très volatil : le demi-Kelly reste petit
    n = len(passes)
    moyenne = sum(passes) / n
    variance = sum((x - moyenne) ** 2 for x in passes) / (n - 1)
    prudente = moyenne - REGLE.z * math.sqrt(variance / n)
    attendu = min(REGLE.plafond, REGLE.fraction_kelly * prudente / variance)
    assert 0.0 < attendu < REGLE.plafond
    assert cc.multiplicateur(passes, precedent=10.0, repli=0.0) == pytest.approx(attendu), "baisse immédiate"
    assert cc.multiplicateur(passes, precedent=0.1, repli=0.0) == pytest.approx(min(attendu, 0.1 * 1.2))


def test_le_frein_divise_la_mise_par_deux_en_repli() -> None:
    passes = [0.02] * 10 + [0.03] * 10
    sans = cc.multiplicateur(passes, precedent=1.0, repli=0.0)
    assert cc.multiplicateur(passes, precedent=1.0, repli=REGLE.repli_frein + 0.01) == pytest.approx(sans / 2)
    assert cc.multiplicateur(passes, precedent=1.0, repli=REGLE.repli_frein) == pytest.approx(sans), "au seuil : pas encore"


def test_la_ruine_arrete_tout() -> None:
    p = cc.simuler([3.0] * 20 + [-150.0] + [3.0] * 5)
    assert p.ruine and p.capital_final_usd == 0.0
    assert p.capitaux[20:] == (0.0,) * 6 and p.multiplicateurs[21:] == (0.0,) * 5
    assert p.repli_max == pytest.approx(1.0)


@pytest.mark.parametrize("serie", [[1.0, float("nan")], [float("inf")], [True, 1.0], ["1.0"], [None]])
def test_une_serie_invalide_est_refusee(serie) -> None:
    with pytest.raises(ValueError):
        cc.simuler(serie)


@pytest.mark.parametrize("reglages", [dict(fraction_kelly=0.0), dict(fraction_kelly=1.5), dict(plafond=0.0),
                                      dict(multiplicateur_essai=2.0), dict(palier=0.0), dict(repli_frein=1.0),
                                      dict(jours_min=1), dict(z=-1.0)])
def test_une_regle_incoherente_est_refusee(reglages) -> None:
    with pytest.raises(ValueError):
        cc.Regle(**reglages)


def test_capitaux_invalides_refuses_et_serie_vide_neutre() -> None:
    with pytest.raises(ValueError):
        cc.simuler([1.0], capital_depart_usd=0.0)
    with pytest.raises(ValueError):
        cc.simuler([1.0], capital_reference_usd=-1.0)
    vide = cc.simuler([])
    assert vide.jours == 0 and vide.capital_final_usd == vide.capital_mise_fixe_usd == 100.0
