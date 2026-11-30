"""Règles de survie : constats seulement, test séquentiel honnête, aucun chiffre inventé quand les données manquent."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import regles_de_survie as R  # noqa: E402


def test_la_sequence_de_confiance_se_trompe_rarement_meme_regardee_chaque_jour():
    rng = np.random.default_rng(7)
    faux = 0
    for _ in range(300):
        x = rng.normal(0.0, 1.0, 120)
        if any(R.sequence_de_confiance(x[:n])["verdict"].startswith("PROUVE") for n in range(5, 121, 5)):
            faux += 1
    assert faux / 300 <= 0.08                                      # 5 % promis ; marge pour la variance estimée
    fort = R.sequence_de_confiance(rng.normal(1.0, 1.0, 40))
    assert fort["verdict"] == "PROUVE_POSITIF" and fort["borne_basse"] > 0
    assert R.sequence_de_confiance([0.1, 0.2])["verdict"] == "TROP_COURT"
    assert R.sequence_de_confiance(-np.abs(rng.normal(2.0, 0.5, 40)))["verdict"] == "PROUVE_NEGATIF"


def test_les_series_journalieres_ne_comblent_jamais_un_jour_manquant():
    j = 86_400
    hist = [{"ts": 0 * j + 10, "pnl_usdc": 0.0, "gains": {"a": 0.0}}, {"ts": 0 * j + 50, "pnl_usdc": 1.0, "gains": {"a": 1.0}},
            {"ts": 1 * j + 5, "pnl_usdc": 1.5, "gains": {"a": 1.2}}, {"ts": 3 * j + 5, "pnl_usdc": 9.0, "gains": {"a": 9.0}},
            {"ts": 4 * j + 5, "pnl_usdc": 8.0, "gains": {"a": 8.5}}]
    s = R.series_journalieres(hist)
    assert s["total"] == [0.5, -1.0] and s["a"] == pytest.approx([0.2, -0.5])        # le saut du jour 1 au jour 3 est écarté


def test_mise_pire_jour_taille_plafonds_annonces_et_sources():
    assert R.mises_selon_borne_basse({"a": {"borne_basse": 0.3}, "b": {"borne_basse": 0.1}, "c": {"borne_basse": None}}) == \
        {"a": 0.75, "b": 0.25, "c": 0.0}
    assert R.mises_selon_borne_basse({"a": {"borne_basse": -0.1}}) == {"a": 0.0}
    assert R.pire_jour([1.0, 1.0, 1.0, 1.0, -4.0, 1.0], 3.0)["etat"] == "ALERTE"           # efface 4 jours de gain moyen (0,33)
    assert R.pire_jour([1.0] * 5 + [-0.5], 3.0)["etat"] == "OK"
    assert R.pire_jour([-1.0] * 6, 3.0)["etat"] == "GAIN_MOYEN_NUL_OU_NEGATIF"
    assert R.notionnel_max(100.0, 5.0, 0.5) == pytest.approx(10.0)                         # arrêt à 5 % : 10 USDC au plus
    with pytest.raises(ValueError):
        R.notionnel_max(100.0, 0.0, 0.5)
    assert R.depassements_de_plafond({"BTC": 20.0, "ETH": 35.0}, 100.0, 30.0, 50.0) == \
        ["ETH : 35.0 % du capital > 30 %", "groupe majeurs : 55.0 % du capital > 50 %"]
    t = 1_796_900_000.0                                                                    # 2026-12-10 à 10:53 UTC, 2 h 37 avant le CPI
    assert any("CPI" in a for a in R.annonces_proches(t, 4.0)) and R.annonces_proches(t + 30 * 86_400, 4.0) == []
    assert R.sources_en_retard({"a": 2.0, "b": 31.0, "c": None}, 30.0) == ["b : derniere mesure il y a 31 h", "c : jamais calculee"]
    s = R.stress_des_pires_journees({"hlp": [-1.0, -0.5], "x": []}, {"hlp": 40.0})
    assert s == {"par_piste_usdc": {"hlp": -0.4}, "toutes_le_meme_jour_usdc": -0.4}


def test_les_regles_s_ecrivent_une_seule_fois(tmp_path):
    p = tmp_path / "r.json"
    a = R.ecrire_une_fois(p, 1.0)
    p.write_text(p.read_text(encoding="utf-8").replace('"ecrites_a": 1.0', '"ecrites_a": 1.0, "marque": 1'), encoding="utf-8")
    b = R.ecrire_une_fois(p, 2.0)
    assert a["ecrites_a"] == 1.0 and b["ecrites_a"] == 1.0 and b.get("marque") == 1          # relu, jamais réécrit


def test_parite_de_risque_et_reglage_selon_le_bruit():
    p = R.parite_de_risque({"a": 0.1, "b": 0.3, "c": 0.6})
    assert p == {"a": 0.667, "b": 0.222, "c": 0.111}                    # la piste la plus agitée reçoit le moins
    assert R.parite_de_risque({"a": 0.1, "b": None}) is None
    assert R.reglage_selon_le_bruit([0.1] * 5, 0.2)["etat"] == "TROP_COURT"
    calme = R.reglage_selon_le_bruit([0.1, -0.1] * 10, 0.5)
    agite = R.reglage_selon_le_bruit([1.0, -1.0] * 10, 0.5)
    assert calme["exposition_conseillee"] == 1.0 and agite["exposition_conseillee"] < 0.5
