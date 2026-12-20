from tools.codex_seuil_signal import comparer, montant


def test_total_futur_ne_justifie_pas_un_seuil_au_signal():
    base = {"action": "ADD", "causal_forward_eligible": True, "signal_source": "LIVE_POLL",
            "signal_time_basis": "LOCAL_RECEIPT"}
    ordres = [dict(base, leader_notional_usd=150, leader_notional_usd_at_signal=50),
              dict(base, leader_notional_usd=150, leader_notional_usd_at_signal=120),
              dict(base, leader_notional_usd=150, leader_notional_usd_at_signal=None),
              dict(base, leader_notional_usd=150, leader_notional_usd_at_signal=120, signal_source="REST_BACKFILL")]
    assert comparer(ordres, (100,))["100"] == {"montant_non_prouve": 1, "ordres": 3,
                                              "retenu_par_total_seulement": 1, "retenus_deux": 1}


def test_montant_non_fini_ou_booleen_inconnu():
    for valeur in (None, True, 0, -1, float("nan"), float("inf")):
        assert montant(valeur) is None
