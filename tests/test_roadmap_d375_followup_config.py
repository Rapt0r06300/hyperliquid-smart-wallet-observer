"""Regression tests for the frozen causal configuration used by Copy-Vault follow-up."""

from __future__ import annotations

import pandas as pd
import pytest

from hl_observer.backtesting import copy_vault_champion_challenger as CC
from hl_observer.backtesting import copy_vault_decouverte as D


def _candidate() -> dict:
    return {
        "id": "cellule-test",
        "direction": "suivre",
        "horizon_h": 4,
        "predicats": [["consensus", "accompagne"]],
        "exploration": {"moyenne_bps": 2.0, "ecart_bps": 1.0},
    }


def _table(*, closure_ms: int = 62_000) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "unit": ["episode-1"],
            "coin": ["BTC"],
            "signe": [1],
            "t0": [1_000],
            "t_last": [2_000],
            "obs": [2_500],
            "aggregation_closed_at_ms": [closure_ms],
            "t_available": [closure_ms],
            "entree_suivi": [1],
            "entree": [122_000],
            "jour": [0],
            "consensus": ["accompagne"],
            "net_suivre_4h": [3.0],
            "observe_en_direct": [True],
        }
    )


def _frozen(config: D.DecouverteConfig) -> dict:
    return CC.enregistrer_geles(
        CC.etat_initial(), [_candidate()], gel_ms=10_000, campagne="campagne-test",
        methode_version=1, config=config,
    )


def test_suivi_reutilise_le_gap_gelee_jusqua_la_limite_incluse():
    config = D.DecouverteConfig(gap_ms=60_000, retard_observation_ms=0, tirages=20)
    table = _table()
    challenger = _frozen(config)["challengers"]["cellule-test"]

    assert CC.masque_de_suivi(table, challenger, now_ms=4 * D.HEURE_MS + 200_000, config=config).tolist() == [True]
    assert CC.masque_de_suivi(
        table, challenger, now_ms=4 * D.HEURE_MS + 200_000, config=D.DecouverteConfig()
    ).tolist() == [False]
    assert CC.masque_de_suivi(
        _table(closure_ms=61_999), challenger, now_ms=4 * D.HEURE_MS + 200_000, config=config
    ).tolist() == [False]


def test_evaluer_transmet_config_au_suivi_et_au_recu():
    config = D.DecouverteConfig(gap_ms=60_000, retard_observation_ms=0, tirages=20)
    etat, evenements = CC.evaluer(
        _frozen(config), _table(), now_ms=4 * D.HEURE_MS + 200_000, config=config
    )
    candidat = etat["challengers"]["cellule-test"]

    assert candidat["suivi"]["n_jours"] == 1
    assert candidat["recus"]["forward_freeze"]["verdict"] == "FORWARD_AFTER_FREEZE"
    assert candidat["recus"]["forward_freeze"]["configuration_gel_sha256"] == candidat[
        "configuration_gel_sha256"
    ]
    assert not any(event["evenement"] == "PERIME_CONFIGURATION" for event in evenements)


@pytest.mark.parametrize("corrompue", [False, True])
def test_absence_ou_corruption_de_configuration_gelee_refuse_le_suivi(corrompue: bool):
    config = D.DecouverteConfig(gap_ms=60_000, retard_observation_ms=0, tirages=20)
    etat = _frozen(config)
    challenger = etat["challengers"]["cellule-test"]
    if corrompue:
        challenger["configuration_gel"]["gap_ms"] += 1
    else:
        challenger.pop("configuration_gel")
        challenger.pop("configuration_gel_sha256")

    resultat, evenements = CC.evaluer(etat, _table(), now_ms=4 * D.HEURE_MS + 200_000, config=config)

    assert resultat["challengers"]["cellule-test"]["etat"] == "CONFIGURATION_NON_VERIFIEE"
    assert resultat["challengers"]["cellule-test"]["suivi"]["verdict"] == "MORE_DATA"
    assert resultat["research_leader"] is None
    evenement_attendu = "CONFIGURATION_GEL_CORROMPUE" if corrompue else "CONFIGURATION_NON_VERIFIEE"
    assert resultat["challengers"]["cellule-test"]["suivi"]["raison"] == evenement_attendu
    assert any(event["evenement"] == "CONFIGURATION_NON_VERIFIEE" for event in evenements)


def test_evaluer_perime_un_suivi_si_la_configuration_courante_differe_du_gel():
    gelee = D.DecouverteConfig(gap_ms=60_000, retard_observation_ms=0, tirages=20)
    actuelle = D.DecouverteConfig(gap_ms=120_000, retard_observation_ms=0, tirages=20)

    resultat, evenements = CC.evaluer(
        _frozen(gelee), _table(), now_ms=4 * D.HEURE_MS + 200_000, config=actuelle
    )

    assert resultat["challengers"]["cellule-test"]["etat"] == "PERIME_CONFIGURATION"
    assert resultat["challengers"]["cellule-test"]["suivi"]["verdict"] == "MORE_DATA"
    assert any(event["evenement"] == "PERIME_CONFIGURATION" for event in evenements)


def test_changement_de_config_cree_un_gel_distinct_sans_ecraser_l_ancien():
    initiale = D.DecouverteConfig(gap_ms=60_000, retard_observation_ms=0, tirages=20)
    modifiee = D.DecouverteConfig(gap_ms=120_000, retard_observation_ms=0, tirages=20)
    etat = _frozen(initiale)

    resultat = CC.enregistrer_geles(
        etat, [_candidate()], gel_ms=20_000, campagne="campagne-bis", methode_version=1, config=modifiee
    )

    assert resultat["challengers"]["cellule-test"]["configuration_gel"]["gap_ms"] == 60_000
    nouveaux_ids = [key for key in resultat["challengers"] if key.startswith("cellule-test@gel-")]
    assert len(nouveaux_ids) == 1
    assert resultat["challengers"][nouveaux_ids[0]]["configuration_gel"]["gap_ms"] == 120_000
    assert len(resultat["challengers"]) == 2


def test_changement_de_methode_cree_un_gel_separe_et_exact_repeat_est_idempotent():
    config = D.DecouverteConfig(gap_ms=60_000, retard_observation_ms=0, tirages=20)
    candidat_v1 = _candidate()
    etat = CC.enregistrer_geles(
        CC.etat_initial(), [candidat_v1], gel_ms=10_000, campagne="campagne-a", methode_version=1,
        sources="sources-v1", config=config,
    )
    etat["challengers"]["cellule-test"]["suivi"] = {"n_jours": 3}
    repete = CC.enregistrer_geles(
        etat, [candidat_v1], gel_ms=20_000, campagne="campagne-a", methode_version=1,
        sources="sources-v1", config=config,
    )
    assert len(repete["challengers"]) == 1

    candidat_v2 = {**_candidate(), "selection": {"moyenne_bps": 9.0, "ecart_bps": 2.0}}
    v2 = CC.enregistrer_geles(
        repete, [candidat_v2], gel_ms=30_000, campagne="campagne-b", methode_version=2,
        sources="sources-v1", config=config,
    )
    nouveaux_ids = [key for key in v2["challengers"] if key.startswith("cellule-test@gel-")]

    assert len(nouveaux_ids) == 1
    nouveau = v2["challengers"][nouveaux_ids[0]]
    assert v2["challengers"]["cellule-test"]["reference_moyenne_bps"] == 2.0
    assert nouveau["reference_moyenne_bps"] == 9.0
    assert nouveau["identite_gel"]["methode_version"] == 2
    assert "suivi" not in nouveau

