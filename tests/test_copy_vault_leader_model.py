"""Modèle de sélection des leaders : il apprend un effet réel, n'invente rien sur du bruit, ne voit jamais le futur."""
from __future__ import annotations

import numpy as np

from hl_observer.backtesting import copy_vault_leader_model as M
from hl_observer.backtesting import copy_vault_persistence as P

DAY = 86_400_000
SEMAINE = 7 * DAY
W0 = (1_780_000_000_000 // SEMAINE + 1) * SEMAINE


def _courbes(n_vaults=50, semaines=110, *, effet=0.0, seed=3):
    """Courbes hebdomadaires. ``effet`` < 0 : le rendement suivant s'oppose au précédent (retour à la moyenne)."""
    rng = np.random.default_rng(seed)
    courbes = {}
    for i in range(n_vaults):
        valeur, pnl, precedent, points = 100_000.0, 0.0, 0.0, []
        for j in range(semaines + 1):
            points.append((W0 + j * SEMAINE, valeur, pnl))
            rendement = effet * precedent + rng.normal(0.0, 0.03)
            gain = valeur * rendement
            valeur, pnl, precedent = valeur + gain, pnl + gain, rendement
        courbes[f"0x{i:040x}"] = points
    return courbes


def _persistance():
    return P.PersistenceConfig(bootstrap_samples=300, permutation_samples=300)


def test_le_modele_apprend_un_retour_a_la_moyenne_sans_qu_on_lui_donne_le_signe():
    etude = M.run_leader_model_study(_courbes(effet=-0.5), turnover_per_day={}, persistence=_persistance())
    resume = etude["summary"]
    assert resume["dates"] >= 60 and resume["ic_intervalle"][0] > 0          # classement juste hors apprentissage
    assert etude["coefficients_moyens"]["rendement_1"] < 0                   # signe APPRIS : après une hausse, baisse
    assert etude["stabilite_du_signe"]["rendement_1"] > 0.95
    # rotation inconnue : le net de réplication reste inconnu, donc pas de verdict « prometteur »
    assert resume["tete_nette_bps_jour"] is None and etude["verdict"]["status"] == "MORE_DATA"
    lents = {f"0x{i:040x}": 0.01 for i in range(50)}
    avec_cout = M.run_leader_model_study(_courbes(effet=-0.5), turnover_per_day=lents, persistence=_persistance())
    assert avec_cout["verdict"]["status"] == "PROMISING" and avec_cout["economically_proven"] is False


def test_sur_du_bruit_pur_le_modele_ne_trouve_rien():
    etude = M.run_leader_model_study(_courbes(effet=0.0, seed=9), turnover_per_day={}, persistence=_persistance())
    assert etude["verdict"]["status"] in {"REJECTED", "MORE_DATA"}
    assert abs(etude["summary"]["ic_moyen"]) < 0.06


def test_les_notes_d_une_date_n_utilisent_aucune_donnee_de_cette_date_ni_d_apres():
    """Métamorphique : truquer tout ce qui se passe à partir de la date notée ne change aucune note."""
    panel = M.build_panel(_courbes(n_vaults=30, semaines=60, effet=-0.3), period_days=7)
    notes, _ = M.walk_forward_model(panel)
    cible = sorted(notes)[5]
    truque = {**panel, "ret": panel["ret"].copy(), "flux": panel["flux"].copy()}
    truque["ret"][:, cible:] = 9.0
    truque["flux"][:, cible:] = 9.0
    notes_truquees, _ = M.walk_forward_model(truque)
    np.testing.assert_array_equal(notes_truquees[cible], notes[cible])
    X, _ = M.features_at(panel, cible)
    X_truque, _ = M.features_at(truque, cible)
    np.testing.assert_array_equal(X, X_truque)
    # et la date suivante, elle, a bien appris la période truquée (le test détecte une vraie dépendance)
    assert not np.array_equal(notes_truquees[cible + 1], notes[cible + 1], equal_nan=True)


def test_pas_assez_d_historique_pas_de_note():
    court = M.run_leader_model_study(_courbes(n_vaults=30, semaines=15), turnover_per_day={})
    assert court["summary"]["dates"] == 0 and court["verdict"]["status"] == "MORE_DATA"
    assert M.run_leader_model_study({}, turnover_per_day={})["verdict"]["status"] == "MORE_DATA"


def test_un_vault_sans_ses_quatre_dernieres_periodes_n_est_pas_note():
    panel = M.build_panel(_courbes(n_vaults=12, semaines=30), period_days=7)
    panel["ret"][0, 20] = np.nan                       # un trou dans l'historique récent du vault 0
    _, notables = M.features_at(panel, 22)
    assert not notables[0] and notables[1:].all()
    _, plus_tard = M.features_at(panel, 26)            # le trou est sorti de la fenêtre des 4 dernières
    assert plus_tard[0]


def test_un_flux_inconnu_ou_infini_ne_devient_pas_un_flux_nul():
    panel = M.build_panel(_courbes(n_vaults=12, semaines=30), period_days=7)
    panel["flux"][0, 20] = np.nan
    panel["flux"][1, 20] = np.inf
    X, notables = M.features_at(panel, 22)
    assert not notables[:2].any() and notables[2:].all()
    assert np.isnan(X[:2]).all()
    _, plus_tard = M.features_at(panel, 26)
    assert plus_tard[:2].all()


def test_un_flux_nul_observe_reste_admissible():
    panel = M.build_panel(_courbes(n_vaults=12, semaines=30), period_days=7)
    panel["flux"][:, 18:22] = 0.0
    X, notables = M.features_at(panel, 22)
    assert notables.all() and (X[:, 7] == 0.0).all()


def test_absence_du_pnl_futur_ne_modifie_pas_l_univers_au_signal():
    courbes = _courbes(n_vaults=12, semaines=35)
    panneau = M.build_panel(courbes, period_days=7)
    vault = sorted(courbes)[0]
    temps = W0 + 23 * SEMAINE
    courbes[vault] = [(t, v, None if t == temps else p) for t, v, p in courbes[vault]]
    incomplet = M.build_panel(courbes, period_days=7)
    cible = panneau["periodes"].index(temps // SEMAINE - 1)
    assert np.isnan(incomplet["ret"][0, cible])
    assert np.isfinite(incomplet["valeur_debut"][0, cible])
    X, notables = M.features_at(panneau, cible)
    X_inc, notables_inc = M.features_at(incomplet, cible)
    np.testing.assert_array_equal(notables, notables_inc)
    np.testing.assert_allclose(X, X_inc, equal_nan=True)


def test_une_semaine_absente_reste_un_trou_sur_la_grille():
    courbes = _courbes(n_vaults=12, semaines=35)
    manque = W0 + 20 * SEMAINE
    courbes = {v: [(t, valeur, None if t == manque else pnl) for t, valeur, pnl in points]
               for v, points in courbes.items()}
    panneau = M.build_panel(courbes, period_days=7)
    j = panneau["periodes"].index(manque // SEMAINE)
    assert panneau["periodes"][j + 1] == panneau["periodes"][j] + 1
    assert np.isnan(panneau["ret"][:, j]).all()
    _, notables = M.features_at(panneau, j + 2)
    assert not notables.any()


def test_capital_nul_ou_non_fini_ne_reprend_pas_une_ancienne_valeur():
    config = P.PersistenceConfig()
    semaine = 7 * P.DAY_MS
    for valeur in (0.0, -1.0, float("inf")):
        courbe = [(0, 1000.0, 0.0), (semaine - 1, valeur, 0.0), (semaine, valeur, 0.0)]
        assert np.isnan(P.valeurs_debut_periodes(courbe, [1], period_days=7, config=config)[0])
    assert not P.period_returns([(0, 1000.0, 0.0), (semaine, 1000.0, float("inf"))], period_days=7)


def test_cout_inconnu_du_temoin_ne_devient_pas_un_temoins_partiel():
    config = P.PersistenceConfig(min_vaults_per_date=3)
    rendements = np.array([[0.01], [0.02], [0.03]])
    notes = {0: np.array([1.0, 2.0, 3.0])}
    ligne = P.evaluer_notes(rendements, notes, config=config, cout_par_periode=np.array([np.inf, 0.0, 0.0]))[0]
    assert ligne["tete_nette"] == 0.03 and ligne["univers_net"] is None
    ligne = P.evaluer_notes(rendements, notes, config=config, cout_par_periode=np.array([0.0, 0.0, np.inf]))[0]
    assert ligne["tete_nette"] is None and ligne["univers_net"] is None
