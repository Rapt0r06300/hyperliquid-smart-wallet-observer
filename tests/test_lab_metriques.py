"""[LAB α] lab_metriques : métriques (PF, drawdown, ES, LCB, HHI, turnover) + gate de promotion dure."""

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.contrat_paper import PAPER_EQUITY_USD  # noqa: E402
from hl_observer.ops.lab_metriques import (  # noqa: E402
    drawdown,
    hhi,
    metriques_candidat,
    profit_factor,
    turnover,
    verdict_promotion,
)


def test_metriques_de_base():
    assert profit_factor([2.0, 1.0, -1.0]) == 3.0
    assert drawdown([100.0, 110.0, 90.0, 105.0]) == 20.0
    assert hhi({"BTC": 8.0, "ETH": 2.0}) == round(0.8 ** 2 + 0.2 ** 2, 6)
    assert turnover(500.0, 1000.0) == 0.5


def test_promotion_promu():
    seg = {"IS": {"net": 10.0, "roi": 0.01}, "OOS": {"net": 4.0}, "FORWARD": {"net": 3.0},
           "ADVERSE_P95": {"net": 1.0}, "ADVERSE_P99": {"net": 0.5}}
    # contributions DIVERSIFIÉES (HHI 0.5 ≤ 0.6) + placebo REJETÉ (net inversé négatif).
    m = metriques_candidat(segments=seg, nets_episodes=[1.0] * 40,
                           courbe_equity=[PAPER_EQUITY_USD, PAPER_EQUITY_USD + 10.0],
                           notional_traite=50.0, equity_finale=PAPER_EQUITY_USD + 10.0, fees=0.5,
                           contributions_coin={"BTC": 5.0, "ETH": 5.0}, capacite=250.0, reconcilie=True,
                           placebo_net=-2.0, economic_evidence_complete=True,
                           forward_evidence_verified=True, capacity_evidence_verified=True,
                           closed_episode_evidence_complete=True)
    assert m["lcb"] > 0 and verdict_promotion(m) == "PROMU"


def test_promotion_refuse_pnl_sans_preuve_economique_explicite():
    seg = {"IS": {"net": 10.0, "roi": 0.01}, "OOS": {"net": 4.0}, "FORWARD": {"net": 3.0},
           "ADVERSE_P95": {"net": 1.0}}
    m = metriques_candidat(segments=seg, nets_episodes=[1.0] * 40,
                          courbe_equity=[PAPER_EQUITY_USD, PAPER_EQUITY_USD + 10.0],
                          notional_traite=50.0, equity_finale=PAPER_EQUITY_USD + 10.0, fees=0.5,
                          contributions_coin={"BTC": 1.0, "ETH": 1.0}, capacite=50.0,
                          reconcilie=True, placebo_net=-1.0)
    assert m["economic_evidence_complete"] is False
    assert verdict_promotion(m) == "UNMEASURABLE"


def test_promotion_kill_more_data_unmeasurable():
    base = {"reconcilie": True, "economic_evidence_complete": True, "capacite": PAPER_EQUITY_USD,
            "forward_evidence_verified": True, "capacity_evidence_verified": True,
            "closed_episode_evidence_complete": True,
            "n_episodes": 40, "net_pnl": 10.0,
            "oos_net": -1.0, "forward_net": 3.0, "lcb": 1.0, "adverse_p95_net": 1.0,
            "concentration_hhi": 0.3, "placebo_net": -1.0}
    assert verdict_promotion(base) == "KILL"                          # OOS négatif
    assert verdict_promotion({**base, "n_episodes": 3}) == "MORE_DATA"
    assert verdict_promotion({**base, "capacite": "UNMEASURABLE"}) == "UNMEASURABLE"
    assert verdict_promotion({**base, "capacite": 0.0}) == "UNMEASURABLE"
    assert verdict_promotion({**base, "reconcilie": False}) == "KILL"


def test_promotion_gate_placebo_et_concentration(monkeypatch):
    # item 8/18 : même avec net/oos/forward/lcb/adverse positifs, PROMU exige placebo rejeté + HHI valide.
    bon = {"reconcilie": True, "economic_evidence_complete": True, "capacite": PAPER_EQUITY_USD,
           "forward_evidence_verified": True, "capacity_evidence_verified": True,
           "closed_episode_evidence_complete": True,
           "n_episodes": 40, "net_pnl": 10.0, "oos_net": 4.0,
           "forward_net": 3.0, "lcb": 1.0, "adverse_p95_net": 1.0, "concentration_hhi": 0.3,
           "placebo_net": -1.0}
    assert verdict_promotion(bon) == "PROMU"
    assert verdict_promotion({key: value for key, value in bon.items()
                              if key != "economic_evidence_complete"}) == "UNMEASURABLE"
    assert verdict_promotion({**bon, "placebo_net": 5.0}) == "KILL"          # placebo profitable -> refusé
    assert verdict_promotion({**bon, "concentration_hhi": 0.95}) == "KILL"   # tout sur un coin -> refusé
    assert verdict_promotion({**bon, "concentration_hhi": "UNMEASURABLE"}) == "UNMEASURABLE"


def test_promotion_refuse_holdout_historique_sans_forward_causal_verifie():
    bon = {"reconcilie": True, "economic_evidence_complete": True, "capacite": 100.0,
           "capacity_evidence_verified": True, "n_episodes": 40,
           "closed_episode_evidence_complete": True,
           "net_pnl": 10.0, "oos_net": 4.0, "forward_net": 3.0, "lcb": 1.0,
           "adverse_p95_net": 1.0, "concentration_hhi": 0.3, "placebo_net": -1.0,
           "forward_evidence_verified": False}
    assert verdict_promotion(bon) == "UNMEASURABLE"


def test_promotion_refuse_indicateurs_textuels_booleens_et_nombres_non_finis():
    bon = {"reconcilie": True, "economic_evidence_complete": True, "capacite": 100.0,
           "capacity_evidence_verified": True, "n_episodes": 40,
           "closed_episode_evidence_complete": True, "forward_evidence_verified": True,
           "net_pnl": 10.0, "oos_net": 4.0, "forward_net": 3.0, "lcb": 1.0,
           "adverse_p95_net": 1.0, "concentration_hhi": 0.3, "placebo_net": -1.0}
    assert verdict_promotion({**bon, "net_pnl": float("inf")}) == "UNMEASURABLE"
    assert verdict_promotion({**bon, "net_pnl": float("nan")}) == "UNMEASURABLE"
    assert verdict_promotion({**bon, "net_pnl": True}) == "UNMEASURABLE"
    assert verdict_promotion({**bon, "economic_evidence_complete": "false"}) == "UNMEASURABLE"
    assert verdict_promotion({**bon, "forward_evidence_verified": "true"}) == "UNMEASURABLE"
    assert verdict_promotion({**bon, "placebo_net": None}) == "UNMEASURABLE"
    assert verdict_promotion({**bon, "closed_episode_evidence_complete": "false"}) == "UNMEASURABLE"


def test_metriques_conserve_les_deux_composantes_du_stress():
    segments = {"ADVERSE_P95": {"net": 2.0, "net_oos": 3.0, "net_forward": 2.0}}
    metrics = metriques_candidat(
        segments=segments, nets_episodes=[], courbe_equity=[PAPER_EQUITY_USD],
        notional_traite=0.0, equity_finale=PAPER_EQUITY_USD, fees=0.0,
    )
    assert metrics["adverse_p95_oos"] == 3.0
    assert metrics["adverse_p95_forward"] == 2.0


def test_metriques_non_finies_ne_sont_pas_filtrees_comme_si_elles_nexistaient_pas():
    metrics = metriques_candidat(
        segments={"IS": {"net": float("inf"), "roi": 0.1}},
        nets_episodes=[1.0, float("nan")], courbe_equity=[PAPER_EQUITY_USD, float("inf")],
        notional_traite=10.0, equity_finale=PAPER_EQUITY_USD, fees=float("nan"),
        reconcilie=True, economic_evidence_complete=True,
    )
    assert metrics["net_pnl"] == "UNMEASURABLE"
    assert metrics["fees"] == "UNMEASURABLE"
    assert metrics["profit_factor"] == "UNMEASURABLE"
    assert metrics["drawdown"] == "UNMEASURABLE"
    assert metrics["n_episodes"] == 0
