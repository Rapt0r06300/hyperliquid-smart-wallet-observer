from copy import deepcopy

import pandas as pd
import pytest

from hl_observer.backtesting import copy_vault_champion_challenger as CC
from hl_observer.backtesting import copy_vault_decouverte as D


def _etat_gele():
    cellule = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    cellule.update(selection={"moyenne_bps": 3.0, "ecart_bps": 2.0}, dsr=0.98)
    return CC.enregistrer_geles(CC.etat_initial(), [cellule], gel_ms=1000,
                                campagne="test", methode_version=1)


@pytest.mark.parametrize("champ,valeur", [
    ("direction", "contrer"), ("horizon_h", 12), ("predicats", []), ("gel_ms", 1), ("id", "autre"),
])
def test_gel_refuse_un_changement_de_politique_ou_de_date(champ, valeur):
    etat = _etat_gele()
    identifiant, candidat = next(iter(etat["challengers"].items()))
    assert CC._contrat_gel(candidat)[1] is None
    candidat[champ] = deepcopy(valeur)
    assert CC._contrat_gel(candidat)[1] == "IDENTITE_GEL_CORROMPUE"
    suivi, _ = CC.evaluer(etat, pd.DataFrame(), now_ms=2000)
    assert suivi["challengers"][identifiant]["etat"] == "IDENTITE_GEL_NON_VERIFIEE"


def test_reenregistrer_un_gel_identique_preserve_sa_date():
    cellule = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    cellule.update(selection={"moyenne_bps": 3.0, "ecart_bps": 2.0}, dsr=0.98)
    etat = CC.enregistrer_geles(_etat_gele(), [cellule], gel_ms=2000, campagne="test", methode_version=1)
    assert len(etat["challengers"]) == 1
    assert next(iter(etat["challengers"].values()))["gel_ms"] == 1000

def test_cle_du_registre_doit_correspondre_a_l_identite_du_candidat():
    etat = _etat_gele()
    identifiant, candidat = next(iter(etat["challengers"].items()))
    etat["challengers"] = {"autre": candidat}
    suivi, _ = CC.evaluer(etat, pd.DataFrame(), now_ms=2000)
    assert suivi["challengers"]["autre"]["etat"] == "IDENTITE_GEL_NON_VERIFIEE"
    assert suivi["research_leader"] is None


def test_un_ancien_gel_sans_politique_et_date_liees_reste_non_verifiable():
    etat = _etat_gele()
    candidat = next(iter(etat["challengers"].values()))
    contrat = candidat["identite_gel"]
    contrat.pop("politique")
    contrat.pop("gel_ms")
    contrat["version"] = 1
    candidat["identite_gel_sha256"] = CC._empreinte_contrat_gel(contrat)
    assert CC._contrat_gel(candidat)[1] == "IDENTITE_GEL_NON_VERIFIEE"

def test_suivi_refuse_entree_avant_disponibilite_et_delai_de_reaction():
    config = D.DecouverteConfig(gap_ms=0, retard_observation_ms=0, reaction_ms=60_000)
    cellule = D._cellule("suivre", 4, (("consensus", "accompagne"),))
    cellule["gel_ms"] = 1000
    table = pd.DataFrame({
        "t0": [1000] * 6, "t_last": [1000] * 6, "obs": [2000] * 6,
        "t_available": [2000] * 6, "aggregation_closed_at_ms": [2000] * 6,
        "observe_en_direct": [True] * 6, "entree_suivi": [1] * 6,
        "entree": [61_999, 62_000, 63_000, 62_000.5, float("nan"), -1],
        "consensus": ["accompagne"] * 6, "net_suivre_4h": [10.0] * 6,
    })
    masque = CC.masque_de_suivi(table, cellule, now_ms=4 * D.HEURE_MS + 62_000, config=config)
    assert masque.tolist() == [False, True, False, False, False, False]


def test_suivi_refuse_predicats_absents_ou_malformes():
    cellule = D._cellule("suivre", 4, ())
    cellule["gel_ms"] = 1000
    table = pd.DataFrame({
        "t0": [1000], "t_last": [1000], "obs": [2000], "t_available": [2000],
        "aggregation_closed_at_ms": [2000], "observe_en_direct": [True],
        "entree_suivi": [1], "entree": [62_000], "net_suivre_4h": [10.0],
    })
    config = D.DecouverteConfig(gap_ms=0, retard_observation_ms=0, reaction_ms=60_000)
    assert CC.masque_de_suivi(table, cellule, now_ms=4 * D.HEURE_MS + 62_000, config=config).tolist() == [True]
    for predicats in (None, ["abc"], [("inconnu", "oui")], [("consensus",)], [("consensus", [])]):
        assert not CC.masque_de_suivi(table, {**cellule, "predicats": predicats},
                                      now_ms=4 * D.HEURE_MS + 62_000, config=config).any()


def test_temps_textuels_et_booleens_ne_sont_pas_des_millisecondes():
    for colonne in (pd.Series(["2000"], dtype="string"), pd.Series([True]), pd.Series([2000 + 1j]),
                    pd.Series([True, "2000", None], dtype=object)):
        _, valides = CC._temps_numeriques(colonne)
        assert not valides.any()


def test_preuve_directe_refuse_timestamps_convertis_implicitement():
    base = {"t0": 1000, "t_last": 1000, "obs": 2000, "t_available": 2000,
            "aggregation_closed_at_ms": 2000, "observe_en_direct": True}
    config = D.DecouverteConfig(gap_ms=0, retard_observation_ms=0)
    assert D.masque_observation_directe(pd.DataFrame([base]), config).tolist() == [True]
    for champ in ("t0", "t_last", "obs", "t_available", "aggregation_closed_at_ms"):
        for invalide in (str(base[champ]), True, 1.5, None):
            assert not D.masque_observation_directe(pd.DataFrame([{**base, champ: invalide}]), config).any()
