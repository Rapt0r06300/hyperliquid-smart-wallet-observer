"""Verdicts du jour : chaque verdict porte sa date ; un suivi absent ou illisible le dit au lieu de disparaître."""
from __future__ import annotations

import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import verdicts_du_jour as V  # noqa: E402


def test_dates_absents_et_illisibles(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"calcule_a": 0.0, "etat": "MESURE", "derniere_barre": "2026-11-28"}), encoding="utf-8")
    (tmp_path / "b.json").write_text("{pas du json", encoding="utf-8")
    s = ((("a", Path("a.json"), lambda d: d["etat"]), ("b", Path("b.json"), lambda d: d["etat"]), ("c", Path("c.json"), lambda d: "x")))
    a, b, c = V.tableau(tmp_path, now=7200.0, suivis=s)
    assert a["verdict"] == "MESURE" and a["calcule_le"] == "1970-01-01 00:00" and a["age_du_calcul_h"] == 2.0 and a["donnees_jusqu_au"] == "2026-11-28"
    assert b["verdict"].startswith("ILLISIBLE") and c["verdict"] == "ABSENT"


# --------------------------------------------------------------------------- 1/12 : garder les resultats prouves

def test_un_jugement_consigne_garde_sa_date_et_sa_periode(tmp_path):
    import datetime as dt
    instant = 1796145657.0
    (tmp_path / "j.json").write_text(json.dumps({"verdict": "CONFIRME", "consigne_a": instant, "au": "2026-11-29"}), encoding="utf-8")
    ligne = V.tableau(tmp_path, now=instant + 7200, suivis=(("jugement", Path("j.json"), lambda d: d["verdict"]),))[0]
    assert ligne["calcule_le"] == dt.datetime.fromtimestamp(instant, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    assert ligne["age_du_calcul_h"] == 2.0 and ligne["donnees_jusqu_au"] == "2026-11-29"


def test_le_tableau_garde_le_resultat_prouve_et_les_pistes_en_avant(tmp_path):
    noms = [s[0] for s in V.SUIVIS]
    assert "portage juge hors echantillon" in noms and "pistes de portage en avant" in noms
    dossier = tmp_path / V.FM / "portage_elargi"
    dossier.mkdir(parents=True)
    (dossier / "PORTAGE_ELARGI_VERDICT_FENETRE.json").write_text(json.dumps({
        "verdict": "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE", "jours": 42, "du": "2026-10-19", "au": "2026-11-29", "consigne_a": 1.0,
        "regle": {"couts_mesures": {"net_total_pct": 0.3996}, "couts_doubles": {"net_total_pct": 0.0099}},
        "reference": {"net_total_pct": 0.5093}}), encoding="utf-8")
    (dossier / "SUIVI_PISTES_EN_AVANT.json").write_text(json.dumps({
        "etat": "TROP_COURT", "calcule_a": 2.0,
        "pistes": {"DRV": {"etat": "TROP_COURT", "net_pct_du_capital": -0.357, "jours": 0.01},
                   "HYPE (reference)": {"etat": "TROP_COURT", "net_pct_du_capital": -0.136, "jours": 0.01},
                   "CASSEE": {"erreur": "OSError: x"}}}), encoding="utf-8")
    lignes = {x["suivi"]: x for x in V.tableau(tmp_path, now=10.0)}
    prouve = lignes["portage juge hors echantillon"]["verdict"]
    assert "CONFIRME_SUR_FENETRE_JAMAIS_REGARDEE" in prouve and "regle +0.40 %" in prouve and "HYPE + ZEC +0.51 %" in prouve and "42 j" in prouve
    assert lignes["portage juge hors echantillon"]["donnees_jusqu_au"] == "2026-11-29"
    pistes = lignes["pistes de portage en avant"]["verdict"]
    assert pistes.startswith("TROP_COURT") and "DRV -0.36 %" in pistes and "CASSEE illisible" in pistes


def test_le_tableau_suit_aussi_le_lot_purr():
    noms = {s[0]: s[1] for s in V.SUIVIS}
    assert noms["portage PURR en avant"].name == "SUIVI_PISTES_EN_AVANT_2026-12-01-PURR.json"
