"""Compte PAPER unique : un seul chiffre, aucune piste supposée, gel écrit une seule fois."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import compte_paper_unique as U  # noqa: E402


def test_le_pnl_additionne_les_pistes_et_signale_celles_qui_ne_sont_pas_mesurees():
    pistes = {"hlp": {"rendement_pct": 1.0}, "portage_couvert": {"rendement_pct": -0.5}, "surprise_de_volume_4h": {"rendement_pct": None},
              "reserve": {"rendement_pct": 0.0}}
    e = U.calculer(U.REPARTITION, pistes, 100.0)
    assert abs(sum(U.REPARTITION.values()) - 1.0) < 1e-12
    assert e["pnl_usdc"] == round(40 * 0.01 - 30 * 0.005, 4) == 0.25
    assert e["pistes_non_mesurees"] == ["surprise_de_volume_4h"]
    assert e["pistes"]["surprise_de_volume_4h"]["gain_usdc"] == 0.0 and e["pistes"]["surprise_de_volume_4h"]["rendement_pct"] is None


def test_le_gel_s_ecrit_une_fois_et_le_trente_jours_attend_trente_jours(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "rendements_des_pistes", lambda root: {"hlp": {"rendement_pct": 2.0}, "portage_couvert": {"rendement_pct": 1.0},
                                                                  "surprise_de_volume_4h": {"rendement_pct": 0.0}, "reserve": {"rendement_pct": 0.0}})
    jour = 86_400.0
    e1 = U.mettre_a_jour(tmp_path, now=1000 * jour)
    assert e1["pnl_usdc"] == 1.1 and e1["pnl_30_jours_usdc"] is None and e1["capital_usdc"] == 100.0
    gel = (tmp_path / U.GEL).read_text(encoding="utf-8")
    monkeypatch.setattr(U, "REPARTITION", {"hlp": 1.0})                   # changer la répartition après coup ne change rien
    e2 = U.mettre_a_jour(tmp_path, now=1031 * jour)
    assert (tmp_path / U.GEL).read_text(encoding="utf-8") == gel and e2["pnl_usdc"] == 1.1
    assert e2["pnl_30_jours_usdc"] == 0.0 and e2["jours_depuis_le_gel"] == 31.0
    assert len((tmp_path / U.JOURNAL).read_text(encoding="utf-8").splitlines()) == 2
    assert U.mettre_a_jour(tmp_path / "vide", ecrire=False) == {"gel": "ABSENT"}


def _etat(pnl, gains):
    return {"pnl_usdc": pnl, "capital_usdc": 100.0, "pistes_non_mesurees": [],
            "pistes": {n: {"gain_usdc": g, "rendement_pct": r} for n, (g, r) in gains.items()}}


def test_les_variations_sont_inconnues_tant_que_le_journal_est_trop_court_puis_se_detaillent_par_piste():
    import compte_paper_unique as C

    jour = 86_400.0
    t = 100 * jour
    etat = _etat(1.5, {"hlp": (0.9, 2.25), "portage_couvert": (0.6, 2.0)})
    journal = [{"ts": t - 8 * jour, "pnl_usdc": 0.2},                                        # ligne ancienne, sans détail par piste
               {"ts": t - 2 * jour, "pnl_usdc": 1.0, "gains": {"hlp": 0.7, "portage_couvert": 0.3}},
               {"ts": t - 0.2 * jour, "pnl_usdc": 1.4, "gains": {"hlp": 0.9, "portage_couvert": 0.5}}]
    v = C.ecarts(journal, etat, t)
    assert v["30 j"] is None                                                                 # jamais une variation supposée
    assert v["1 j"] == {"pnl_usdc": 0.5, "par_piste_usdc": {"hlp": 0.2, "portage_couvert": 0.3}}   # contre la ligne d'il y a 2 jours
    assert v["7 j"] == {"pnl_usdc": 1.3, "par_piste_usdc": None}                             # ligne sans détail : total seulement
    etat["variations"] = v
    assert "hier +0.50 USDC" in C.ligne_du_jour(etat) and "30 jours pas encore mesurable" in C.ligne_du_jour(etat)


def test_les_alertes_suivent_les_regles_ecrites_a_l_avance_et_ne_font_rien_d_autre():
    import compte_paper_unique as C

    etat = _etat(-6.0, {"hlp": (-1.0, -2.5), "surprise_de_volume_4h": (-5.0, -25.0)})
    etat["variations"] = {"30 j": {"pnl_usdc": -5.2, "par_piste_usdc": None}}
    a = C.alertes(etat, C.REGLES_DE_RISQUE)
    assert len(a) == 2 and a[0].startswith("ARRET TOTAL") and "surprise_de_volume_4h" in a[1]
    etat["variations"] = {"30 j": None}
    etat["pistes"]["surprise_de_volume_4h"]["rendement_pct"] = None                           # piste non mesurée : aucune alerte inventée
    assert C.alertes(etat, C.REGLES_DE_RISQUE) == []
