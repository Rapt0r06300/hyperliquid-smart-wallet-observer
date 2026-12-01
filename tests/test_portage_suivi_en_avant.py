"""Suivi EN AVANT des portages declares le 1/12/2026 (DRV, NVDA, reference HYPE) : comptes exacts, sur une fausse API."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import portage_suivi_en_avant as P  # noqa: E402

T0 = 1_800_000_000_000                       # instant de la capture (ms)
HEURE, JOUR = 3_600_000, 86_400_000


def _capture(tmp_path: Path, **pistes) -> Path:
    defaut = {"DRV": {"comptant": "@700", "contrat": "para:DRV", "achat_comptant_au_vendeur": 0.40,
                      "vente_contrat_a_l_acheteur": 0.40, "frais_aller_retour_pct": 0.32, "lu_a_ms": T0},
              "HYPE (reference)": {"comptant": "@107", "contrat": "HYPE", "achat_comptant_au_vendeur": 68.0,
                                   "vente_contrat_a_l_acheteur": 68.0, "frais_aller_retour_pct": 0.23, "lu_a_ms": T0}}
    defaut.update(pistes)
    chemin = tmp_path / P.CAPTURE
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps({"capture_pour_suivi_en_avant": defaut}), encoding="utf-8")
    return chemin


def _poster(funding: dict, carnets: dict, heures: int, appels: list | None = None, panne: str | None = None):
    """Fausse API : ``heures`` heures de funding constant par contrat, pages de 500 ; un carnet par marche."""
    def poster(charge):
        if appels is not None:
            appels.append(charge)
        if charge.get("coin") == panne:
            raise OSError("source illisible")
        if charge["type"] == "fundingHistory":
            toutes = [{"time": T0 + (k + 1) * HEURE, "fundingRate": str(funding[charge["coin"]])} for k in range(heures)]
            return [x for x in toutes if x["time"] >= charge["startTime"]][:500]
        if charge["type"] == "l2Book":
            acheteur, vendeur = carnets[charge["coin"]]
            return {"levels": [[{"px": str(acheteur), "sz": "100"}], [{"px": str(vendeur), "sz": "100"}]]}
        raise AssertionError(charge)
    return poster


CARNETS = {"@700": (0.399, 0.401), "para:DRV": (0.399, 0.401), "@107": (68.0, 68.0), "HYPE": (68.0, 68.0)}


def test_le_net_additionne_le_funding_les_prix_de_sortie_et_les_frais(tmp_path):
    _capture(tmp_path)
    poster = _poster({"para:DRV": 1e-4, "HYPE": 1.25e-5}, CARNETS, heures=720)
    r = P.suivre(tmp_path, poster=poster, maintenant_ms=T0 + 30 * JOUR, dormir=lambda _s: None, ecrire=False)
    drv = r["pistes"]["DRV"]
    # 720 h a 0,01 % = 7,2 % ; comptant revendu 0,399 pour 0,40 : -0,25 % ; contrat rachete 0,401 pour 0,40 : -0,25 %
    assert abs(drv["funding_pct"] - 7.2) < 1e-9 and drv["heures_de_funding"] == 720
    assert abs(drv["comptant_pct"] + 0.25) < 1e-9 and abs(drv["contrat_pct"] + 0.25) < 1e-9
    assert abs(drv["net_pct_du_notionnel"] - (7.2 - 0.25 - 0.25 - 0.32)) < 1e-9
    assert abs(drv["net_pct_du_capital"] - (7.2 - 0.25 - 0.25 - 0.32) / 2) < 1e-9
    assert abs(drv["jours"] - 30.0) < 1e-9


def test_la_pagination_du_funding_ne_perd_ni_ne_double_aucune_heure(tmp_path):
    _capture(tmp_path)
    appels: list = []
    poster = _poster({"para:DRV": 1e-5, "HYPE": 1e-5}, CARNETS, heures=1200, appels=appels)
    r = P.suivre(tmp_path, poster=poster, maintenant_ms=T0 + 50 * JOUR, dormir=lambda _s: None, ecrire=False)
    assert r["pistes"]["DRV"]["heures_de_funding"] == 1200 and abs(r["pistes"]["DRV"]["funding_pct"] - 1.2) < 1e-9
    pages = [c for c in appels if c["type"] == "fundingHistory" and c["coin"] == "para:DRV"]
    assert len(pages) == 3                                        # 500 + 500 + 200


def test_le_funding_posterieur_a_l_instant_du_suivi_ne_compte_pas(tmp_path):
    _capture(tmp_path)
    poster = _poster({"para:DRV": 1e-4, "HYPE": 1e-5}, CARNETS, heures=720)
    r = P.suivre(tmp_path, poster=poster, maintenant_ms=T0 + 10 * JOUR, dormir=lambda _s: None, ecrire=False)
    assert r["pistes"]["DRV"]["heures_de_funding"] == 240


def test_avant_28_jours_c_est_trop_court_et_rien_n_est_consigne(tmp_path):
    _capture(tmp_path)
    poster = _poster({"para:DRV": 1e-4, "HYPE": 1e-5}, CARNETS, heures=240)
    r = P.suivre(tmp_path, poster=poster, maintenant_ms=T0 + 10 * JOUR, dormir=lambda _s: None, ecrire=True)
    assert r["pistes"]["DRV"]["etat"] == "TROP_COURT" and r["etat"] == "TROP_COURT"
    assert (tmp_path / P.SUIVI).is_file() and not (tmp_path / P.VERDICT).exists()
    assert len((tmp_path / P.JOURNAL).read_text(encoding="utf-8").splitlines()) == 1


def test_a_28_jours_le_verdict_compare_a_la_reference_et_s_ecrit_une_seule_fois(tmp_path):
    _capture(tmp_path, FAIBLE={"comptant": "@1", "contrat": "FAIBLE", "achat_comptant_au_vendeur": 1.0,
                               "vente_contrat_a_l_acheteur": 1.0, "frais_aller_retour_pct": 0.3, "lu_a_ms": T0})
    carnets = {**CARNETS, "@1": (1.0, 1.0), "FAIBLE": (1.0, 1.0)}
    poster = _poster({"para:DRV": 1e-4, "HYPE": 1.25e-5, "FAIBLE": 1e-6}, carnets, heures=720)
    r = P.suivre(tmp_path, poster=poster, maintenant_ms=T0 + 30 * JOUR, dormir=lambda _s: None, ecrire=True)
    assert r["etat"] == "JUGE"
    assert r["pistes"]["DRV"]["etat"] == "CANDIDAT"                # net > 0 et au-dessus de la reference
    assert r["pistes"]["FAIBLE"]["etat"] == "CLOSE"                # sous la reference
    assert r["pistes"]["HYPE (reference)"]["etat"] == "REFERENCE"
    avant = (tmp_path / P.VERDICT).read_bytes()
    pire = _poster({"para:DRV": -1e-4, "HYPE": 1.25e-5, "FAIBLE": 1e-6}, carnets, heures=900)
    P.suivre(tmp_path, poster=pire, maintenant_ms=T0 + 37 * JOUR, dormir=lambda _s: None, ecrire=True)
    assert (tmp_path / P.VERDICT).read_bytes() == avant            # le premier jugement n'est jamais remplace
    assert len((tmp_path / P.JOURNAL).read_text(encoding="utf-8").splitlines()) == 2


def test_une_source_illisible_est_dite_et_ne_fabrique_aucun_chiffre(tmp_path):
    _capture(tmp_path)
    poster = _poster({"para:DRV": 1e-4, "HYPE": 1e-5}, CARNETS, heures=720, panne="HYPE")
    r = P.suivre(tmp_path, poster=poster, maintenant_ms=T0 + 30 * JOUR, dormir=lambda _s: None, ecrire=True)
    assert "erreur" in r["pistes"]["HYPE (reference)"] and "net_pct_du_capital" not in r["pistes"]["HYPE (reference)"]
    assert r["pistes"]["DRV"]["etat"] == "NON_MESURABLE"           # sans reference, aucun verdict
    assert r["etat"] == "NON_MESURABLE" and not (tmp_path / P.VERDICT).exists()


# --------------------------------------------------------------------------- branchement au labo (1/12 au soir)

def test_sans_source_donnee_l_outil_lit_l_api_publique_du_labo(tmp_path, monkeypatch):
    _capture(tmp_path)
    import collecter_spot_ctx as S
    monkeypatch.setattr(S, "_post_info", _poster({"para:DRV": 1e-4, "HYPE": 1e-5}, CARNETS, heures=24))
    r = P.suivre(tmp_path, maintenant_ms=T0 + JOUR, dormir=lambda _s: None, ecrire=False)
    assert r["pistes"]["DRV"]["heures_de_funding"] == 24


def test_le_resume_tient_en_une_ligne_lisible(tmp_path):
    _capture(tmp_path)
    poster = _poster({"para:DRV": 1e-4, "HYPE": 1.25e-5}, CARNETS, heures=720)
    r = P.suivre(tmp_path, poster=poster, maintenant_ms=T0 + 30 * JOUR, dormir=lambda _s: None, ecrire=False)
    ligne = P.resume(r)
    assert ligne.startswith("JUGE") and "DRV CANDIDAT +3.19 %" in ligne and "HYPE (reference) REFERENCE +0.34 %" in ligne
    panne = P.suivre(tmp_path, poster=_poster({"para:DRV": 1e-4, "HYPE": 1e-5}, CARNETS, heures=720, panne="para:DRV"),
                     maintenant_ms=T0 + 30 * JOUR, dormir=lambda _s: None, ecrire=False)
    assert "DRV illisible" in P.resume(panne)


# --------------------------------------------------------------------------- plusieurs lots de pistes (PURR, 1/12 au soir)

def test_chaque_lot_de_pistes_a_ses_propres_fichiers_et_son_propre_jugement(tmp_path):
    _capture(tmp_path)                                               # lot d'origine, capture a T0
    lot2 = tmp_path / P.SORTIE / "PISTES_A_SUIVRE_EN_AVANT_2026-12-01-PURR.json"
    lot2.write_text(json.dumps({"capture_pour_suivi_en_avant": {
        "PURR": {"comptant": "PURR/USDC", "contrat": "PURR", "achat_comptant_au_vendeur": 0.08,
                 "vente_contrat_a_l_acheteur": 0.08, "frais_aller_retour_pct": 0.23, "lu_a_ms": T0 + 5 * JOUR},
        "HYPE (reference)": {"comptant": "@107", "contrat": "HYPE", "achat_comptant_au_vendeur": 68.0,
                             "vente_contrat_a_l_acheteur": 68.0, "frais_aller_retour_pct": 0.23, "lu_a_ms": T0 + 5 * JOUR}}}),
        encoding="utf-8")
    assert [c.name for c in P.captures(tmp_path)] == [P.CAPTURE.name, lot2.name]
    carnets = {**CARNETS, "PURR/USDC": (0.08, 0.08), "PURR": (0.08, 0.08)}
    poster = _poster({"para:DRV": 1e-4, "HYPE": 1.25e-5, "PURR": 3e-5}, carnets, heures=720)
    r = P.suivre_tout(tmp_path, poster=poster, maintenant_ms=T0 + 30 * JOUR, dormir=lambda _s: None, ecrire=True)
    assert sorted(r) == ["2026-12-01", "2026-12-01-PURR"]
    assert r["2026-12-01"]["etat"] == "JUGE" and r["2026-12-01-PURR"]["etat"] == "TROP_COURT"      # 30 jours contre 25
    assert (tmp_path / P.VERDICT).is_file()                                                       # le lot d'origine garde ses noms
    assert (tmp_path / P.SORTIE / "SUIVI_PISTES_EN_AVANT_2026-12-01-PURR.json").is_file()
    assert not (tmp_path / P.SORTIE / "VERDICT_PISTES_EN_AVANT_2026-12-01-PURR.json").exists()
    assert r["2026-12-01-PURR"]["pistes"]["PURR"]["heures_de_funding"] == 600                      # depuis SA capture, pas celle du lot 1
    ligne = P.resume_tout(r)
    assert "2026-12-01 : JUGE" in ligne and "2026-12-01-PURR : TROP_COURT" in ligne and "PURR TROP_COURT" in ligne


def test_les_requetes_sont_espacees_pour_laisser_le_debit_aux_collecteurs(tmp_path):
    """L'adresse IP est partagee avec les collecteurs (1 200 unites par minute en tout) : une page de funding en coute 45."""
    _capture(tmp_path)
    pauses: list[float] = []
    appels: list = []
    P.suivre(tmp_path, poster=_poster({"para:DRV": 1e-4, "HYPE": 1e-5}, CARNETS, heures=24, appels=appels),
             maintenant_ms=T0 + JOUR, dormir=pauses.append, ecrire=False)
    assert len(pauses) == len(appels) and set(pauses) == {P.PAUSE_S}       # une pause avant CHAQUE requete
    assert P.PAUSE_S >= 2.0
