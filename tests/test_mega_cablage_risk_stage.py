"""[CABLAGE étage E] risk_stage : garde-fous pretrade (notional cap + drawdown + verrou module)."""

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from hl_observer.mega_cablage.risk_stage import filtrer_risque  # noqa: E402
from hl_observer.risk_gates.account_equity_max_drawdown import MaxDrawdownCooldown  # noqa: E402
from hl_observer.risk_gates.low_profit_module_lock import VerrouFaibleProfit  # noqa: E402

CAND = {"valide": True, "coin": "BTC", "cote": "BUY", "quantite": 0.001,
        "prix": 60000.0, "type_exec": "TAKER", "notional": 60.0}


def test_dans_plafond_autorise():
    result = filtrer_risque(CAND, notional_max=100.0, coin="BTC", now_ms=0,
                            existing_gross_exposure_usd=0.0, available_capital_usd=100.0,
                            cost_reserve_bps=4.5)
    assert result["autorise"] is True


def test_notional_depasse_refuse():
    r = filtrer_risque({**CAND, "notional": 120.0}, notional_max=100.0, coin="BTC", now_ms=0,
                       existing_gross_exposure_usd=0.0, available_capital_usd=100.0,
                       cost_reserve_bps=4.5)
    assert r["autorise"] is False and r["raison"] == "NOTIONAL_DEPASSE_LIMITE"


def test_drawdown_halte_et_verrou_module():
    dd = MaxDrawdownCooldown(seuil_drawdown_pct=10.0)
    dd.evaluer(1000.0, now_ms=0)                       # pic 1000
    r = filtrer_risque(CAND, notional_max=100.0, coin="BTC", now_ms=1000,
                       drawdown_gate=dd, equity=800.0, existing_gross_exposure_usd=0.0,
                       available_capital_usd=100.0, cost_reserve_bps=4.5)  # -20% -> HALTED
    assert r["autorise"] is False and r["raison"] == "MAX_DRAWDOWN_HALTED"
    v = VerrouFaibleProfit(min_episodes=1, seuil_net=0.0, cooldown_s=1000.0)
    v.enregistrer_episode("BTC", -5.0, t=0)            # verrouille jusqu'à 1000
    r2 = filtrer_risque(CAND, notional_max=100.0, coin="BTC", now_ms=10, verrou=v,
                        existing_gross_exposure_usd=0.0, available_capital_usd=100.0,
                        cost_reserve_bps=4.5)
    assert r2["autorise"] is False and r2["raison"] == "MODULE_VERROUILLE"


def test_plafond_superieur_au_contrat_refuse():
    r = filtrer_risque(CAND, notional_max=500.0, coin="BTC", now_ms=0,
                       existing_gross_exposure_usd=0.0, available_capital_usd=100.0,
                       cost_reserve_bps=4.5)
    assert r["autorise"] is False and r["raison"] == "CAPITAL_PAPER_CONTRACT_INVALID"


def test_exposition_ouverte_et_frais_bloquent_une_nouvelle_entree():
    r = filtrer_risque(CAND, notional_max=100.0, coin="ETH", now_ms=0,
                       existing_gross_exposure_usd=50.0, available_capital_usd=40.0,
                       cost_reserve_bps=4.5)
    assert r["autorise"] is False and r["raison"] == "CAPITAL_PAPER_INSUFFISANT"


def test_reduction_est_autorisee_sans_exiger_de_marge_dentree():
    r = filtrer_risque(CAND, notional_max=100.0, coin="BTC", now_ms=0,
                       existing_gross_exposure_usd=80.0, available_capital_usd=1.0,
                       cost_reserve_bps=4.5, is_reduction=True,
                       reducible_notional_usd=80.0)
    assert r["autorise"] is True


def test_reduction_superieure_a_la_position_est_refusee():
    r = filtrer_risque({**CAND, "notional": 90.0}, notional_max=100.0, coin="BTC", now_ms=0,
                       existing_gross_exposure_usd=80.0,
                       available_capital_usd=10.0, is_reduction=True,
                       cost_reserve_bps=4.5,
                       reducible_notional_usd=80.0)
    assert r["autorise"] is False and r["raison"] == "CAPITAL_PAPER_INSUFFISANT"
