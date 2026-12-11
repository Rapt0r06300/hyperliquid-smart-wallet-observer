"""Piste libre « funding entre places » : la mécanique, sur des relevés synthétiques (jamais sur le vrai coffre)."""
from __future__ import annotations

import calendar
import json
import sys
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "tools"))

import piste_funding_entre_places as P  # noqa: E402

JOUR0 = calendar.timegm(time.strptime("2026-11-10", "%Y-%m-%d"))


def _releve(ts: float, coin: str, hl: float, bn: float, px_hl: float = 100.0, px_bn: float = 100.0) -> dict:
    return {"ts": ts, "coin": coin, "hl_bps_h": hl, "bin_bps_h": bn, "hl_px": px_hl, "bin_px": px_bn}


def _coffre(tmp_path: Path, releves: list[dict]) -> Path:
    dossier = tmp_path / P.FAMILLE
    dossier.mkdir(parents=True)
    with open(dossier / "20261110T000000Z_test__dispersion_venues.jsonl", "w", encoding="utf-8") as h:
        for r in releves:
            h.write(json.dumps(r) + "\n")
    return tmp_path


def _jours(coin: str, *, jours: int, heures: int = 24, hl: float = 0.5, bn: float = 0.125,
           px_hl=lambda j: 100.0, px_bn=lambda j: 100.0) -> list[dict]:
    sortie = []
    for j in range(jours + 1):                       # le jour d'après porte le prix de fin
        for h in range(heures if j < jours else 1):
            ts = JOUR0 + j * 86_400 + h * 3_600 + 30
            sortie.append(_releve(ts, coin, hl, bn, px_hl(j), px_bn(j)))
    return sortie


def test_funding_du_jour_net_du_cout_etale_et_prix_neutre(tmp_path):
    lignes, comptes = P.trades(_coffre(tmp_path, _jours("AAA", jours=2)))
    assert comptes["trades"] == 2 and comptes["facteur_x1"] == 2
    t = lignes[0]
    assert t["sens"] == 1 and t["minute"] == (JOUR0 // 86_400) * 1440
    assert t["funding_pb"] == pytest.approx((0.5 - 0.125) * 24)
    assert t["prix_pb"] == pytest.approx(0.0)
    assert t["net_pb"] == pytest.approx((0.5 - 0.125) * 24 - 22.0 / 30)


def test_un_contrat_binance_a_4_heures_est_remis_a_l_heure(tmp_path):
    # stocké 0,0625 = « taux ÷ 8 » d'un plancher de 0,005 % toutes les 4 h : le vrai taux horaire est 0,125
    lignes, comptes = P.trades(_coffre(tmp_path, _jours("BBB", jours=1, bn=0.0625)))
    assert comptes["facteur_x2"] == 1
    assert lignes[0]["funding_pb"] == pytest.approx((0.5 - 0.125) * 24)


def test_le_prix_compte_vendre_hyperliquid_acheter_binance(tmp_path):
    # Hyperliquid monte de 1 %, Binance de 0,5 % : la jambe vendue perd 100 pb, la jambe achetée gagne 50 pb
    rel = _jours("CCC", jours=1, px_hl=lambda j: 100.0 * (1.01 if j else 1.0), px_bn=lambda j: 100.0 * (1.005 if j else 1.0))
    lignes, _ = P.trades(_coffre(tmp_path, rel))
    assert lignes[0]["prix_pb"] == pytest.approx(-100.0 + 50.0)


def test_refus_jour_trop_court_prix_trop_differents_periode_inconnue(tmp_path):
    rel = (_jours("COURT", jours=1, heures=10)
           + _jours("AUTRE_ACTIF", jours=1, px_bn=lambda j: 95.0)
           + _jours("SANS_PLANCHER", jours=1, bn=0.3))
    lignes, comptes = P.trades(_coffre(tmp_path, rel))
    assert lignes == []
    # le jour COURT, plus le jour d'après de chacune des trois pièces (un seul relevé : le prix de fin)
    assert comptes["refus_moins_de_20_heures"] == 1 + 3
    assert comptes["refus_prix_trop_differents_a_l_entree"] == 1
    assert comptes["refus_periode_binance_inconnue"] == 1


def test_un_releve_en_double_n_est_compte_qu_une_fois_et_hors_fenetre_ignore(tmp_path):
    rel = _jours("AAA", jours=1)
    double = [dict(r, hl_bps_h=50.0) for r in rel[:1]]          # même seconde, même pièce : ignoré
    avant = [_releve(JOUR0 - 86_400 + h * 3_600 + 30, "AAA", 0.5, 0.125) for h in range(24)]
    lignes, comptes = P.trades(_coffre(tmp_path, avant + rel + double))
    assert comptes["trades"] == 1 and lignes[0]["funding_pb"] == pytest.approx((0.5 - 0.125) * 24)
