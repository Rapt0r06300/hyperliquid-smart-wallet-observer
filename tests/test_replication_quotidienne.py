"""Réplication quotidienne : positions lues sans rien deviner, frais et funding comptés, choix des leaders sur le passé seul."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import replication_quotidienne as R  # noqa: E402


def test_les_fills_donnent_la_position_d_ouverture_et_de_cloture_du_jour_meme_lus_en_desordre():
    etat: dict = {}
    k = (0, 0, 5)
    R.absorber(etat, k, 300, 12.0, -1.0, 2.0)                        # dernier fill du jour : vend 2, finit à 10
    R.absorber(etat, k, 100, 5.0, 1.0, 3.0)                          # premier ordre, servi en deux fois au même instant
    R.absorber(etat, k, 100, 8.0, 1.0, 4.0)
    R.absorber(etat, k, 100, 5.0, 1.0, 3.0)                          # le même fill relu : sans effet
    assert etat[k] == [100, 5.0, 300, 10.0]                          # ouverture 5, clôture 10
    R.absorber(etat, k, 300, 10.0, -1.0, 1.0)                        # suite du dernier ordre vendeur au même instant
    assert etat[k][3] == 9.0


def test_une_position_n_est_reportee_que_si_la_transaction_suivante_la_confirme():
    jours, debut, fin = np.array([10, 13, 16]), np.array([0.0, 4.0, 9.0]), np.array([4.0, 6.0, 7.0])
    p = R.serie_des_positions(jours, debut, fin, 8, 12)              # jours 8 à 19
    assert np.isnan(p[:2]).all()                                     # avant la première transaction : inconnue
    assert p[2:5].tolist() == [4.0, 4.0, 4.0]                        # 10 → 12 : le jour 13 ouvre bien à 4
    assert p[5] == 6.0 and np.isnan(p[6:8]).all()                    # 13 finit à 6 mais 16 ouvre à 9 : des fills manquent, inconnue
    assert p[8:].tolist() == [7.0, 7.0, 7.0, 7.0]                    # après la dernière : reportée (l'appelant borne)


def test_le_net_du_copieur_compte_le_prix_le_funding_et_les_frais_sur_ce_qui_change():
    close = np.array([[100.0, 50.0], [101.0, 50.0], [101.0, 49.0], [101.0, 49.0]])
    positions = np.array([[1.0, 0.0], [1.0, 0.0], [0.0, 0.0], [np.nan, np.nan]])     # acheteur du coin 0, puis à plat
    funding = np.full((4, 2), 0.0005)
    net = R.net_du_copieur(positions, close, funding, np.array([0.001, 0.002]))
    np.testing.assert_allclose(net[0], 0.01 - 0.0005 - 0.001)        # +1 % de prix, funding payé, frais d'entrée
    np.testing.assert_allclose(net[1], 0.0 - 0.0005 - 0.0)           # rien ne change : pas de frais
    np.testing.assert_allclose(net[2], -0.001)                       # sortie : le coût est compté le jour où l'on vend
    assert np.isnan(net[3])
    vendeur = R.net_du_copieur(-positions, close, funding, np.array([0.001, 0.002]))
    np.testing.assert_allclose(vendeur[0], -0.01 + 0.0005 - 0.001)   # le vendeur encaisse le funding positif


def test_la_marche_avant_ne_choisit_les_leaders_que_sur_le_passe():
    rng = np.random.default_rng(11)
    n_l, n_j = 40, 180
    net = rng.normal(0.0, 0.01, (n_l, n_j))
    net[:10, :90] += 0.01                                            # dix leaders excellents... seulement dans le passé
    net[:10, 90:] -= 0.01                                            # ... puis mauvais
    net[10:20] += 0.004                                              # dix leaders vraiment bons du début à la fin
    s = R.marche_avant(net, fenetre=90, pas=30, jours_min=30)
    assert np.isnan(s["meilleurs"][:90]).all() and np.isfinite(s["meilleurs"][90:]).all()
    assert s["meilleurs"][90:120].mean() < 0                         # choisis sur leur passé, ils perdent : aucun regard vers le futur
    assert s["meilleurs"][150:].mean() > s["pires"][150:].mean()     # une fois le passé corrigé, les vrais bons ressortent
    assert R.resume(s["tous"])["jours"] == 90
