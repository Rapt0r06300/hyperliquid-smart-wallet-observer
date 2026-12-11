"""Decomposition d'un rejeu : d'ou vient la perte -- des couts, ou du sens du trade ?

MESURE DU 2/12/2026 : les trois candidats du 19/11 perdent hors echantillon -22, -36 et -60 points de base du
notionnel par trade, pour environ 9 points de base de frais. Le verdict est rendu ; reste a comprendre. L'evaluateur
du labo calcule deja, pour chaque trade, son jumeau en sens inverse (le « placebo ») : l'outil ne fait que lire ce
qu'il rend, apres avoir verifie qu'il retrouve le net du verdict publie.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import decomposition_du_rejeu as outil  # noqa: E402


def _trade(coin: str, notionnel: float, brut: float, *, frais: float = 0.04, ecart: float = 0.02,
           glissement: float = 0.01, latence: float = 0.0, sortie: str = "LIFECYCLE_FALLBACK",
           sortie_inverse: str = "LIFECYCLE_FALLBACK") -> dict:
    net_avant_funding = brut - frais - ecart - glissement - latence
    return {
        "coin": coin, "notional_usd": notionnel, "gross_pnl_usd": brut, "fees_usd": frais, "spread_cost_usd": ecart,
        "slippage_cost_usd": glissement, "latency_cost_usd": latence,
        "net_pnl_usd": net_avant_funding, "funding_pnl_usd": 0.0,
        "net_after_funding_usd": net_avant_funding, "funding_reconciliation_ok": True,
        "risk_exit_trigger": sortie, "placebo_risk_exit_trigger": sortie_inverse,
    }


def test_la_decomposition_separe_le_brut_de_chaque_cout_et_les_rapporte_au_notionnel() -> None:
    trades = [_trade("BTC", 40.0, -0.10), _trade("ETH", 60.0, +0.05, sortie="EXECUTABLE_NET_STOP")]
    d = outil.decomposer(trades)

    assert d["trades"] == 2 and d["notionnel_total_usd"] == pytest.approx(100.0)
    assert d["brut_usd"] == pytest.approx(-0.05)
    assert d["couts_usd"] == pytest.approx({"fees_usd": 0.08, "spread_cost_usd": 0.04,
                                           "slippage_cost_usd": 0.02, "latency_cost_usd": 0.0})
    assert d["couts_total_usd"] == pytest.approx(0.14)
    assert d["net_usd"] == pytest.approx(-0.19), "net = brut - couts, au centime pres"
    assert d["net_avant_funding_usd"] == pytest.approx(-0.19)
    assert d["funding_pnl_usd"] == pytest.approx(0.0), "un funding nul est admis uniquement comme mesure explicite"
    assert d["net_apres_funding_usd"] == pytest.approx(-0.19)
    assert d["brut_bps"] == pytest.approx(-5.0) and d["couts_bps"] == pytest.approx(14.0)
    assert d["net_bps"] == pytest.approx(-19.0)
    assert d["gagnants"] == 0
    assert d["sorties"] == {"LIFECYCLE_FALLBACK": 1, "EXECUTABLE_NET_STOP": 1}


def test_le_jumeau_inverse_lit_son_propre_motif_de_sortie() -> None:
    """L'evaluateur range le motif du trade suivi dans `risk_exit_trigger` pour les DEUX listes ; celui du jumeau
    est dans `placebo_risk_exit_trigger`. Les confondre attribuerait au sens inverse les stops du sens suivi."""
    inverses = [_trade("BTC", 40.0, +0.10, sortie="EXECUTABLE_NET_STOP", sortie_inverse="EXECUTABLE_NET_TAKE_PROFIT")]
    assert outil.decomposer(inverses, inverse=True)["sorties"] == {"EXECUTABLE_NET_TAKE_PROFIT": 1}
    assert outil.decomposer(inverses)["sorties"] == {"EXECUTABLE_NET_STOP": 1}


def test_les_coins_sont_ranges_par_poids_dans_le_resultat() -> None:
    trades = [_trade("BTC", 40.0, -0.01), _trade("DOGE", 40.0, -0.50), _trade("DOGE", 40.0, -0.40),
              _trade("ETH", 40.0, +0.30)]
    par_coin = outil.decomposer(trades, coins_max=2)["par_coin"]
    assert [c["coin"] for c in par_coin] == ["DOGE", "ETH"], "les plus gros ecarts d'abord, en valeur absolue"
    assert par_coin[0]["trades"] == 2 and par_coin[0]["brut_usd"] == pytest.approx(-0.90)


def test_le_net_par_jour_suit_la_date_de_sortie() -> None:
    jour = 86_400_000
    trades = [dict(_trade("BTC", 40.0, -0.10), exit_ts_ms=3 * jour + 5), dict(_trade("BTC", 40.0, +0.30), exit_ts_ms=3 * jour + 9),
              dict(_trade("ETH", 40.0, -0.20), exit_ts_ms=5 * jour + 1)]
    par_jour = outil.decomposer(trades)["par_jour_usd"]
    assert [j["jour_utc"] for j in par_jour] == ["1970-01-04", "1970-01-06"]
    assert par_jour[0]["trades"] == 2 and par_jour[0]["net_usd"] == pytest.approx(0.06)
    assert par_jour[1]["net_usd"] == pytest.approx(-0.27)


def test_une_liste_vide_se_dit_vide_sans_division() -> None:
    d = outil.decomposer([])
    assert d["trades"] == 0 and d["net_usd"] == 0.0 and d["brut_bps"] is None and d["par_coin"] == []


def test_un_trade_sans_decomposition_lisible_est_compte_et_ne_fausse_pas_les_sommes() -> None:
    trades = [_trade("BTC", 40.0, -0.10), {"coin": "ETH", "notional_usd": 40.0, "net_pnl_usd": -0.2, "gross_pnl_usd": None}]
    d = outil.decomposer(trades)
    assert d["trades"] == 2 and d["illisibles"] == 1
    assert d["notionnel_total_usd"] == pytest.approx(40.0), "seuls les trades decomposables entrent dans les sommes"


def test_le_rejeu_doit_retrouver_le_net_du_verdict_publie() -> None:
    publie = {"trades": 2, "net": -0.19}
    trades = [_trade("BTC", 40.0, -0.10), _trade("ETH", 60.0, +0.05)]
    assert outil.ecart_avec_le_verdict(trades, publie) is None
    assert "net" in outil.ecart_avec_le_verdict(trades, {"trades": 2, "net": -0.25})
    assert "trades" in outil.ecart_avec_le_verdict(trades, {"trades": 3, "net": -0.19})


def test_le_funding_signe_peut_inverser_le_net_du_jour_et_du_coin() -> None:
    jour_ms = 86_400_000
    debit = dict(_trade("BTC", 100.0, 0.27), exit_ts_ms=jour_ms + 1)
    debit.update({"funding_pnl_usd": -0.30, "net_after_funding_usd": -0.10})

    resultat = outil.decomposer([debit])

    assert resultat["net_avant_funding_usd"] == pytest.approx(0.20)
    assert resultat["funding_pnl_usd"] == pytest.approx(-0.30)
    assert resultat["net_apres_funding_usd"] == pytest.approx(-0.10)
    assert resultat["net_usd"] == pytest.approx(-0.10) and resultat["gagnants"] == 0
    assert resultat["par_coin"][0]["net_usd"] == pytest.approx(-0.10)
    assert resultat["par_jour_usd"][0]["net_usd"] == pytest.approx(-0.10)
    assert outil.lecture(resultat, {"trades": 0}) == "FUNDING_INVERSE_LE_SENS_NET"
    assert outil.ecart_avec_le_verdict([debit], {"trades": 1, "net": -0.10}) is None


def test_un_credit_funding_peut_aussi_inverser_un_net_pre_funding_negatif() -> None:
    credit = _trade("ETH", 50.0, -0.13)
    credit.update({"funding_pnl_usd": 0.30, "net_after_funding_usd": 0.10})

    resultat = outil.decomposer([credit])

    assert resultat["net_avant_funding_usd"] == pytest.approx(-0.20)
    assert resultat["funding_pnl_usd"] == pytest.approx(0.30)
    assert resultat["net_usd"] == pytest.approx(0.10)
    assert resultat["gagnants"] == 1
    assert outil.lecture(resultat, {"trades": 0}) == "FUNDING_INVERSE_LE_SENS_NET"


def test_funding_absent_ou_incoherent_refuse_le_net_le_signe_et_le_verdict() -> None:
    sans_reglement = _trade("BTC", 100.0, 0.30)
    sans_reglement.pop("funding_pnl_usd")
    sans_reglement.pop("net_after_funding_usd")
    inconherent = _trade("ETH", 100.0, 0.30)
    inconherent.update({"funding_pnl_usd": -0.30, "net_after_funding_usd": 0.20})
    sans_reglement["exit_ts_ms"] = 86_400_001
    inconherent["exit_ts_ms"] = 86_400_001

    for trade in (sans_reglement, inconherent):
        resultat = outil.decomposer([trade])
        assert resultat["net_avant_funding_usd"] == pytest.approx(0.23)
        assert resultat["funding_non_mesure"] == 1 and not resultat["financement_reconcilie"]
        assert resultat["net_usd"] is None and resultat["gagnants"] is None and resultat["net_bps"] is None
        assert resultat["par_coin"][0]["net_usd"] is None
        assert resultat["par_jour_usd"][0]["net_usd"] is None
        assert outil.lecture(resultat, {"trades": 0}) == "FUNDING_NON_MESURE"
        assert outil.ecart_avec_le_verdict([trade], {"trades": 1, "net": 0.0}).startswith("funding non mesure")


def test_la_lecture_dit_si_la_perte_depasse_les_couts() -> None:
    """Trois cas, sans seuil arbitraire : le brut est positif mais mange par les couts ; le brut est negatif mais
    moins que les couts (inverser perdrait aussi) ; le brut est negatif au-dela des couts (inverser aurait gagne)."""
    def cas(brut_suivi: float, couts: float) -> str:
        suivi = {"trades": 10, "brut_usd": brut_suivi, "couts_total_usd": couts, "net_usd": brut_suivi - couts}
        inverse = {"trades": 10, "brut_usd": -brut_suivi, "couts_total_usd": couts, "net_usd": -brut_suivi - couts}
        return outil.lecture(suivi, inverse)

    assert cas(+1.0, 3.0) == "BRUT_POSITIF_MANGE_PAR_LES_COUTS"
    assert cas(-1.0, 3.0) == "BRUT_NEGATIF_MAIS_SOUS_LES_COUTS"
    assert cas(-5.0, 3.0) == "SENS_INVERSE_POSITIF_APRES_COUTS"
    assert cas(+5.0, 3.0) == "SENS_SUIVI_POSITIF_APRES_COUTS"
    assert outil.lecture({"trades": 0}, {"trades": 0}) == "AUCUN_TRADE"


def test_chaque_candidat_decompose_est_sauvegarde_une_fois(tmp_path: Path) -> None:
    outil.sauvegarder_etape(tmp_path, {"trial_number": 7, "suivi": {"trades": 1}})
    with pytest.raises(FileExistsError):
        outil.sauvegarder_etape(tmp_path, {"trial_number": 7, "suivi": {"trades": 9}})
    assert outil.etapes_faites(tmp_path) == {7: {"trial_number": 7, "suivi": {"trades": 1}}}
    assert json.loads(next(tmp_path.glob("DECOMPOSITION_ETAPE_CANDIDAT_7.json")).read_text(encoding="utf-8"))["trial_number"] == 7


def test_les_etapes_d_une_autre_etiquette_ne_se_melangent_pas(tmp_path: Path) -> None:
    """Le controle de robustesse sur le corpus complet (chargeur corrige le 2/12/2026) rejoue les memes candidats :
    ses fichiers ne doivent ni ecraser ni etre pris pour ceux de la decomposition du verdict."""
    outil.sauvegarder_etape(tmp_path, {"trial_number": 7, "suivi": {"trades": 1}})
    outil.sauvegarder_etape(tmp_path, {"trial_number": 7, "suivi": {"trades": 2}}, etiquette="ROBUSTESSE_CORPUS_COMPLET")
    assert outil.etapes_faites(tmp_path)[7]["suivi"]["trades"] == 1
    assert outil.etapes_faites(tmp_path, etiquette="ROBUSTESSE_CORPUS_COMPLET")[7]["suivi"]["trades"] == 2
    assert sorted(f.name for f in tmp_path.iterdir()) == [
        "DECOMPOSITION_ETAPE_CANDIDAT_7.json", "ROBUSTESSE_CORPUS_COMPLET_ETAPE_CANDIDAT_7.json"]


def test_le_fichier_final_porte_son_etiquette_et_une_etiquette_fantaisiste_est_refusee(tmp_path: Path) -> None:
    assert outil.fichier_final(tmp_path).name == "DECOMPOSITION_DU_REJEU.json"
    assert outil.fichier_final(tmp_path, "ROBUSTESSE_CORPUS_COMPLET").name == "ROBUSTESSE_CORPUS_COMPLET_DU_REJEU.json"
    with pytest.raises(ValueError):
        outil.fichier_final(tmp_path, "../ailleurs")
