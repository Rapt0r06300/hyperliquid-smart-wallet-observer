import pytest

from tools import codex_diagnostic_couverture as diagnostic


def test_refus_et_candidats_sont_comptes_par_marche_et_heure():
    appels = []

    def executer(ordre, livres, **options):
        appels.append((ordre["coin"], livres, options))
        return (None, "L2_CONNECTION_GAP_CROSSED") if ordre["coin"] == "BTC" else ({}, "OK")

    base = {"signal_ts_ms": 1_800_000_000_000, "signal_source": "LIVE_WS",
            "signal_time_basis": "LOCAL_RECEIPT", "causal_forward_eligible": True}
    ordres = [{**base, "coin": "BTC"}, {**base, "coin": "ETH"},
              {**base, "coin": "SOL", "signal_source": "EXTERNAL"},
              {**base, "coin": "SOL", "causal_forward_eligible": False}, {"coin": "BTC"}]
    resultat = diagnostic.diagnostiquer(ordres, {"BTC": [1]}, delai=60_000, horizon=120_000, executer=executer)
    assert resultat["total"] == {"EXECUTION_CANDIDATE": 1, "L2_CONNECTION_GAP_CROSSED": 1,
                                 "NON_LOCAL_FORWARD_SOURCE": 1, "NON_CAUSAL_FORWARD_SIGNAL": 1,
                                 "SIGNAL_IDENTITE_OU_HEURE_INVALIDE": 1}
    assert resultat["par_marche"]["BTC"] == {"L2_CONNECTION_GAP_CROSSED": 1}
    assert sum(sum(x.values()) for x in resultat["par_heure_utc"].values()) == 4
    assert len(appels) == 2 and appels[0][2]["require_causal_books"] is True
    assert appels[0][2]["copy_delay_ms"] == 60_000


def test_le_decompte_doit_retrouver_les_refus_et_admissions_du_replay():
    resultat = {"total": {"EXECUTION_CANDIDATE": 3, "L2_CONNECTION_GAP_CROSSED": 2}}
    reference = {"metaorders_considered": 5, "completed_positions": 2, "capital_margin_rejected": 1,
                 "L2_CONNECTION_GAP_CROSSED": 2}
    diagnostic.verifier_decompte(resultat, reference)
    with pytest.raises(ValueError, match="refus"):
        diagnostic.verifier_decompte(resultat, {**reference, "L2_CONNECTION_GAP_CROSSED": 1})
    with pytest.raises(ValueError, match="candidats"):
        diagnostic.verifier_decompte(resultat, {**reference, "completed_positions": 1})


def test_priorites_historiques_excluent_les_candidats_et_agregent_les_refus():
    tranches = [{"par_marche": {"BTC": {"L2_CONNECTION_GAP_CROSSED": 2, "EXECUTION_CANDIDATE": 99}}},
                {"par_marche": {"BTC": {"L2_CONNECTION_GAP_CROSSED": 3},
                                "ETH": {"FUNDING_RATES_UNAVAILABLE": 1}}}]
    priorites = diagnostic.priorites_observees(tranches)
    assert [(p["marche"], p["signaux"]) for p in priorites] == [("BTC", 5), ("ETH", 1)]
    assert all(p["action"] for p in priorites)


@pytest.mark.parametrize("connexions,epoques,raison,transition", [
    (("a", "b", "b"), (0, 0, 0), "L2_CONNECTION_GAP_CROSSED", "REFERENCE_VERS_ENTREE"),
    (("a", "a", "b"), (0, 0, 0), "L2_CONNECTION_GAP_CROSSED", "ENTREE_VERS_SORTIE"),
    (("a", "b", "a"), (0, 0, 0), "L2_CONNECTION_GAP_CROSSED", "DEUX_TRANSITIONS"),
    (("a", "a", "a"), (0, 0, 1), "L2_GAP_EPOCH_CROSSED", "ENTREE_VERS_SORTIE"),
])
def test_localisation_des_transitions_sur_les_carnets_selectionnes(connexions, epoques, raison, transition):
    livres = [{"ts_ms": ts, "connection_id": cid, "l2_gap_epoch": ep}
              for ts, cid, ep in zip((990, 1_100, 1_300), connexions, epoques, strict=True)]
    assert diagnostic.decomposer_rupture({"signal_ts_ms": 1_000}, livres,
                                         delai=100, horizon=200, raison=raison) == transition


def test_transition_non_reproduite_refusee():
    livres = [{"ts_ms": ts, "connection_id": "a", "l2_gap_epoch": 0} for ts in (990, 1_100, 1_300)]
    with pytest.raises(ValueError, match="non reproduit"):
        diagnostic.decomposer_rupture({"signal_ts_ms": 1_000}, livres, delai=100, horizon=200,
                                     raison="L2_CONNECTION_GAP_CROSSED")
