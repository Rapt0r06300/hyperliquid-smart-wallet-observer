"""Simulateur d'ordre posé avec la file d'attente OBSERVÉE (12/12/2026) : règles écrites avant toute mesure."""
from __future__ import annotations

import math

import pytest

from hl_observer.research import file_passive as F

L, W, AGE = 300, 60_000, 10_000


def _carnet(*instantanes):
    return F.Carnet.depuis(instantanes)


def _tr(*lignes):
    return F.Transactions.depuis(lignes)


BASE = (0, [(100.0, 5.0)], [(100.1, 5.0)])
#: Un carnet récent juste avant la prise au preneur de fin d'attente (décision + attente + 2 latences).
FRAIS = (58_000, [(100.0, 5.0)], [(100.1, 5.0)])


def _jambe(carnet, transactions, *, debut=0, sens=1, quantite=1.0):
    return F.jambe_passive(carnet, transactions, debut, sens, quantite, latence_ms=L, attente_ms=W, age_max_ms=AGE)


def test_l_ordre_est_servi_quand_les_transactions_ont_mange_la_file_devant_lui():
    j = _jambe(_carnet(BASE), _tr((600, 100.0, 3.0, -1), (700, 100.0, 3.0, -1)))
    assert j == F.Jambe(prix_moyen=100.0, part_passive=1.0, fin_ms=700)


def test_un_ordre_servi_en_partie_prend_le_reste_au_preneur_apres_l_annulation():
    c = _carnet(BASE, (58_000, [(99.9, 5.0)], [(100.2, 5.0)]))
    j = _jambe(c, _tr((600, 100.0, 5.5, -1)))
    assert j.part_passive == pytest.approx(0.5)
    assert j.prix_moyen == pytest.approx((0.5 * 100.0 + 0.5 * 100.2) / 1.0)
    assert j.fin_ms == W + 2 * L


def test_une_transaction_a_travers_son_prix_sert_tout_l_ordre_a_son_prix():
    j = _jambe(_carnet(BASE), _tr((600, 99.9, 0.1, -1)))
    assert j == F.Jambe(prix_moyen=100.0, part_passive=1.0, fin_ms=600)


def test_une_annulation_devant_l_ordre_ne_le_fait_jamais_avancer():
    c = _carnet(BASE, (400, [(100.0, 1.0)], [(100.1, 5.0)]), FRAIS)
    j = _jambe(c, _tr((600, 100.0, 2.0, -1)))
    assert j.part_passive == 0.0
    assert j.prix_moyen == pytest.approx(100.1)


def test_seules_comptent_les_transactions_pendant_que_l_ordre_vit():
    trop_tot = _jambe(_carnet(BASE, FRAIS), _tr((L, 100.0, 50.0, -1), (W + L + 1, 100.0, 50.0, -1)))
    assert trop_tot.part_passive == 0.0
    a_la_limite = _jambe(_carnet(BASE), _tr((W + L, 100.0, 50.0, -1)))
    assert a_la_limite.part_passive == 1.0


def test_les_achats_au_preneur_ne_servent_pas_un_ordre_d_achat():
    j = _jambe(_carnet(BASE, FRAIS), _tr((600, 100.0, 50.0, 1), (700, 99.0, 50.0, 1)))
    assert j.part_passive == 0.0


def test_un_ordre_qui_croiserait_le_carnet_a_son_arrivee_est_refuse_et_pris_au_preneur():
    c = _carnet(BASE, (200, [(99.8, 5.0)], [(99.9, 5.0)]))
    j = _jambe(c, _tr((600, 99.8, 50.0, -1)))
    assert j == F.Jambe(prix_moyen=99.9, part_passive=0.0, fin_ms=L)


def test_le_prix_est_choisi_au_moment_de_la_decision_et_la_file_lue_a_l_arrivee():
    c = _carnet(BASE, (100, [(100.05, 2.0), (100.0, 7.0)], [(100.1, 5.0)]), FRAIS)
    sept = _jambe(c, _tr((600, 100.0, 7.5, -1)), debut=50)
    assert sept.part_passive == pytest.approx(0.5)
    assert _jambe(c, _tr((600, 100.0, 8.0, -1)), debut=50).part_passive == 1.0


def test_un_prix_devenu_vide_dans_le_carnet_met_l_ordre_en_tete():
    c = _carnet(BASE, (100, [(100.05, 2.0), (99.9, 7.0)], [(100.1, 5.0)]))
    assert _jambe(c, _tr((600, 100.0, 1.0, -1)), debut=50).part_passive == 1.0


def test_un_prix_sorti_des_cinq_niveaux_visibles_n_est_servi_qu_a_travers():
    c = _carnet(BASE, (100, [(100.5, 1.0), (100.4, 1.0)], [(100.6, 5.0)]), FRAIS)
    assert _jambe(c, _tr((600, 100.0, 1e9, -1)), debut=50).part_passive == 0.0
    assert _jambe(c, _tr((600, 99.9, 0.1, -1)), debut=50).part_passive == 1.0


def test_un_carnet_trop_vieux_ne_produit_aucune_jambe():
    assert _jambe(_carnet(BASE), _tr(), debut=AGE + 1) is None
    assert F.jambe_preneur(_carnet(BASE), AGE + 1, 1, 1.0, latence_ms=L, age_max_ms=AGE) is None


def test_la_vente_est_le_miroir_de_l_achat():
    j = _jambe(_carnet(BASE), _tr((600, 100.1, 6.0, 1)), sens=-1)
    assert j == F.Jambe(prix_moyen=100.1, part_passive=1.0, fin_ms=600)
    assert _jambe(_carnet(BASE), _tr((600, 100.2, 0.1, 1)), sens=-1).part_passive == 1.0
    assert _jambe(_carnet(BASE, FRAIS), _tr((600, 100.1, 60.0, -1)), sens=-1).part_passive == 0.0


def test_le_preneur_remonte_les_niveaux_du_carnet():
    c = _carnet((0, [(100.0, 1.0)], [(100.1, 1.0), (100.2, 1.0), (100.3, 5.0)]))
    assert F.prendre(c, 0, 1, 2.5) == pytest.approx((100.1 + 100.2 + 0.5 * 100.3) / 2.5)
    assert F.prendre(c, 0, 1, 7.5) is None
    assert F.prendre(c, 0, -1, 1.0) == pytest.approx(100.0)


def test_le_preneur_part_apres_la_latence():
    c = _carnet(BASE, (200, [(100.0, 5.0)], [(100.3, 5.0)]))
    assert F.jambe_preneur(c, 0, 1, 1.0, latence_ms=L, age_max_ms=AGE) == F.Jambe(100.3, 0.0, L)


def _constant(fin_ms):
    return _carnet(*[(t, [(100.0, 5.0)], [(100.1, 5.0)]) for t in range(0, fin_ms + 5_000, 5_000)])


def test_l_aller_retour_au_preneur_coute_l_ecart_et_deux_frais():
    tenue = 30 * 60_000
    r = F.aller_retour(_constant(tenue + 120_000), _tr(), 0, 1, taille_usd=350.0, tenue_ms=tenue, passif=False,
                       attente_ms=W, latence_ms=L, age_max_ms=AGE, frais_passif_pb=1.5, frais_preneur_pb=4.5)
    demi = 0.05 / 100.05 * 1e4
    assert r.cout_pb == pytest.approx(2 * demi + 9.0)
    assert r.net_pb == pytest.approx((100.0 - 100.1) / 100.1 * 1e4 - 9.0)
    assert r.mouvement_pb == 0.0 and r.part_passive == 0.0
    assert r.ecart_pb == pytest.approx(0.1 / 100.05 * 1e4)


def test_l_aller_retour_passif_servi_des_deux_cotes_gagne_l_ecart_moins_deux_frais_passifs():
    tenue = 30 * 60_000
    tr = _tr((1_000, 100.0, 100.0, -1), (tenue + 1_000, 100.1, 100.0, 1))
    r = F.aller_retour(_constant(tenue + 120_000), tr, 0, 1, taille_usd=350.0, tenue_ms=tenue, passif=True,
                       attente_ms=W, latence_ms=L, age_max_ms=AGE, frais_passif_pb=1.5, frais_preneur_pb=4.5)
    assert r.part_passive == 1.0
    assert r.cout_pb == pytest.approx(-2 * 0.05 / 100.05 * 1e4 + 3.0)
    assert r.net_pb == pytest.approx(0.1 / 100.0 * 1e4 - 3.0)


def test_la_tenue_doit_laisser_l_entree_finir():
    with pytest.raises(ValueError):
        F.aller_retour(_constant(10_000), _tr(), 0, 1, taille_usd=350.0, tenue_ms=W, passif=True, attente_ms=W,
                       latence_ms=L, age_max_ms=AGE, frais_passif_pb=1.5, frais_preneur_pb=4.5)


def test_l_index_du_carnet_respecte_l_age_maximal_et_ne_regarde_jamais_apres():
    c = _carnet(BASE, (5_000, [(100.0, 1.0)], [(100.1, 1.0)]))
    assert c.indice(4_999, AGE) == 0 and c.indice(5_000, AGE) == 1
    assert c.indice(-1, AGE) is None and c.indice(15_001, AGE) is None
    assert math.isclose(c.milieu(0), 100.05)
