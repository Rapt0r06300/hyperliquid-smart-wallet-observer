"""A stored research leader is history, not a current recommendation without evidence."""

from __future__ import annotations

import pandas as pd

from hl_observer.backtesting import copy_vault_champion_challenger as CC
from hl_observer.backtesting import copy_vault_decouverte as D

JOUR = 86_400_000


def _candidate() -> dict:
    return {
        "id": "leader-test",
        "direction": "suivre",
        "horizon_h": 4,
        "predicats": [["consensus", "accompagne"]],
        "exploration": {"moyenne_bps": 20.0, "ecart_bps": 5.0},
    }


def _table(days: int) -> pd.DataFrame:
    rows = []
    for day in range(days):
        for unit in range(4):
            t0 = 20_000 + day * JOUR + unit * 1_000
            closed = t0 + D.DecouverteConfig().gap_ms
            rows.append(
                {
                    "unit": f"u{unit}",
                    "coin": "BTC",
                    "signe": 1,
                    "t0": t0,
                    "t_last": t0,
                    "obs": t0,
                    "aggregation_closed_at_ms": closed,
                    "t_available": closed,
                    "entree_suivi": 1,
                    "entree": t0 + D.HEURE_MS,
                    "jour": (t0 + D.HEURE_MS) // JOUR,
                    "consensus": "accompagne",
                    "net_suivre_4h": 18.0 + day % 7 + unit * 0.02,
                    "observe_en_direct": True,
                }
            )
    return pd.DataFrame(rows)


def _initial() -> dict:
    return CC.enregistrer_geles(
        CC.etat_initial(), [_candidate()], gel_ms=10_000, campagne="gel-test", methode_version=1
    )


def test_leader_courant_disparait_sur_table_vide_et_revient_sur_preuve_complete():
    maintenant = 45 * JOUR
    complet, _ = CC.evaluer(_initial(), _table(35), now_ms=maintenant)
    assert complet["research_leader"] == "leader-test"
    assert complet["recommandation_paper"]["statut_recherche_courante"] == (
        "PREUVE_COURANTE_ADMISSIBLE_REPLAY_EXECUTABLE"
    )

    vide, _ = CC.evaluer(complet, pd.DataFrame(), now_ms=maintenant + JOUR)
    assert vide["research_leader"] is None
    assert vide["recommandation_paper"]["research_leader"] is None
    assert vide["recommandation_paper"]["statut_recherche_courante"] == "INDISPONIBLE_AUCUNE_LIGNE_COURANTE"
    assert vide["recommandation_paper"]["research_leader_historique"] == ["leader-test"]

    incomplet, _ = CC.evaluer(vide, _table(5), now_ms=maintenant + 2 * JOUR)
    assert incomplet["research_leader"] is None
    assert incomplet["recommandation_paper"]["statut_recherche_courante"] == (
        "INDISPONIBLE_PREUVE_COURANTE_INSUFFISANTE"
    )

    revenu, _ = CC.evaluer(incomplet, _table(35), now_ms=maintenant + 3 * JOUR)
    assert revenu["research_leader"] == "leader-test"
    assert revenu["recommandation_paper"]["jours_de_preuve_courante"] >= D.GARDE_FOUS["forward_min_jours"]
    assert revenu["recommandation_paper"]["research_leader_historique"] == ["leader-test"]

