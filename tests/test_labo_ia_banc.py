"""Le banc d'essai de l'IA du labo : noter une facon de questionner le modele local, sur la vraie tache (3/12/2026).

Florent, le 3/12/2026 : « je pense que la l'ia n'est vraiment pas performante, ameliore la le maximum possible », puis
« on ameliore celui qu'on a ! » (pas d'autre modele : la place manque). On ameliore donc la CONSIGNE et les reglages du
modele, et on ne garde un changement que s'il se mesure meilleur. Ce fichier verifie les NOTES du banc, sur de petits
cas ecrits a la main (aucun modele n'est appele ici) :
  * la part des propositions qui restent dans le meilleur groupe quand un reglage a un effet net ;
  * la part qui evite les valeurs qui ne produisent presque aucun trade ;
  * la variete des valeurs sur les reglages sans effet net ;
  * le « chemin vers le meilleur » : 0 = comme le hasard, 1 = la valeur que les essais preferent, sur chaque reglage.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("labo_ia_banc", RACINE / "tools" / "labo_ia_banc.py")
banc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = banc
_spec.loader.exec_module(banc)

DOMAINES = {"duree": (30, 60, 120, 300, 900, 1800), "stop": (30.0, 60.0, 90.0, 120.0), "limite": (2, 3, 4)}
LECONS = {
    "duree": {"net": True, "meilleur": 1, "pire": 2, "groupes": [
        {"valeurs": [30, 60], "mediane": -15.0, "essais": 40, "essayes": 40, "sans_resultat": 0.0},
        {"valeurs": [120, 300], "mediane": -12.0, "essais": 40, "essayes": 40, "sans_resultat": 0.0},
        {"valeurs": [900, 1800], "mediane": -22.0, "essais": 12, "essayes": 40, "sans_resultat": 0.7}]},
    "stop": {"net": False, "meilleur": 0, "pire": 3, "groupes": [
        {"valeurs": [v], "mediane": -15.0, "essais": 30, "essayes": 30, "sans_resultat": 0.0} for v in (30.0, 60.0, 90.0, 120.0)]},
}
PROFIL = {"duree": [-1.0, -1.0, 2.0, 2.0, -3.0, -3.0], "stop": [0.0, 0.0, 0.0, 0.0], "limite": [0.0, 1.0, -1.0]}


def test_la_part_dans_le_meilleur_groupe_ne_regarde_que_les_reglages_a_effet_net() -> None:
    propositions = [{"duree": 120, "stop": 30.0}, {"duree": 300, "stop": 120.0}, {"duree": 60, "stop": 30.0}, {"duree": 1800, "stop": 30.0}]
    assert banc.part_dans_le_meilleur_groupe(propositions, LECONS) == pytest.approx(0.5)
    assert banc.part_dans_le_meilleur_groupe([{"stop": 30.0}], LECONS) is None, "aucun reglage net propose : rien a noter"
    assert banc.part_dans_le_meilleur_groupe([], LECONS) is None


def test_la_part_hors_des_valeurs_qui_ne_produisent_rien() -> None:
    propositions = [{"duree": 120}, {"duree": 900}, {"duree": 1800}, {"duree": 30}]
    assert banc.part_hors_des_groupes_muets(propositions, LECONS) == pytest.approx(0.5), "900 et 1800 : sept essais sur dix sans trade"
    assert banc.part_hors_des_groupes_muets([{"stop": 30.0}], LECONS) == pytest.approx(1.0)


def test_la_variete_se_mesure_sur_les_reglages_sans_effet_net() -> None:
    toutes_pareilles = [{"duree": 120, "stop": 30.0}] * 4
    variees = [{"duree": 120, "stop": s} for s in (30.0, 60.0, 90.0, 120.0)]
    assert banc.variete(toutes_pareilles, LECONS, DOMAINES) == pytest.approx(0.25)
    assert banc.variete(variees, LECONS, DOMAINES) == pytest.approx(1.0)
    assert banc.variete([{"duree": 120}], LECONS, DOMAINES) is None, "aucun reglage sans effet net propose"


def test_le_chemin_vers_le_meilleur_vaut_zero_pour_le_hasard_et_un_pour_le_meilleur_choix() -> None:
    meilleures = [{"duree": 120, "limite": 3}, {"duree": 300, "limite": 3}]
    assert banc.chemin_vers_le_meilleur(meilleures, PROFIL, DOMAINES) == pytest.approx(1.0)
    pires = [{"duree": 900, "limite": 4}]
    assert banc.chemin_vers_le_meilleur(pires, PROFIL, DOMAINES) < -0.5
    au_hasard = [{"duree": duree, "limite": limite} for duree in DOMAINES["duree"] for limite in DOMAINES["limite"]]
    assert banc.chemin_vers_le_meilleur(au_hasard, PROFIL, DOMAINES) == pytest.approx(0.0, abs=1e-9)
    assert banc.chemin_vers_le_meilleur([{"stop": 30.0}], PROFIL, DOMAINES) is None, "un reglage sans aucun penchant ne note rien"
    assert banc.chemin_vers_le_meilleur([], PROFIL, DOMAINES) is None


def test_le_resume_d_une_facon_de_questionner_fait_la_moyenne_de_ses_appels() -> None:
    appels = [{"valides": 16, "demandees": 16, "distinctes": 16, "meilleur_groupe": 1.0, "hors_muets": 1.0, "variete": 0.5, "chemin": 0.6, "duree_s": 40.0},
              {"valides": 8, "demandees": 16, "distinctes": 8, "meilleur_groupe": 0.5, "hors_muets": 1.0, "variete": 0.7, "chemin": 0.2, "duree_s": 60.0},
              {"valides": 0, "demandees": 16, "distinctes": 0, "meilleur_groupe": None, "hors_muets": None, "variete": None, "chemin": None, "duree_s": 300.0}]
    resume = banc.resumer(appels)
    assert resume["appels"] == 3 and resume["valides"] == pytest.approx(0.5), "24 propositions valides sur 48 demandees"
    assert resume["meilleur_groupe"] == pytest.approx(0.75) and resume["chemin"] == pytest.approx(0.4)
    assert resume["duree_s"] == pytest.approx(400.0 / 3) and resume["muets"] == 1, "un appel sans aucune proposition valide est compte"
    assert banc.resumer([]) == {"appels": 0}


def test_le_resume_borne_les_taux_et_signale_les_propositions_hors_quota() -> None:
    resume = banc.resumer([{
        "valides": 2, "distinctes": 2, "demandees": 1, "rendues": 2,
        "meilleur_groupe": 1.0, "hors_muets": 1.0, "variete": 1.0,
        "chemin": 1.0, "duree_s": 1.0, "reponse_forme_valide": True,
    }])

    assert resume["valides"] == 1.0
    assert resume["distinctes"] == 1.0
    assert resume["hors_quota"] == 1


def test_la_note_d_ensemble_exige_des_propositions_valides_et_distinctes_avant_tout() -> None:
    bon = {"appels": 3, "valides": 1.0, "distinctes": 0.9, "meilleur_groupe": 0.9, "hors_muets": 1.0, "variete": 0.6, "chemin": 0.7, "muets": 0}
    recopie = {**bon, "distinctes": 0.3, "variete": 0.1, "chemin": 1.0}
    casse = {**bon, "valides": 0.4, "muets": 2}
    assert banc.note_d_ensemble(bon) > banc.note_d_ensemble(recopie), "seize fois la meme proposition ne sert a rien"
    assert banc.note_d_ensemble(bon) > banc.note_d_ensemble(casse)
    assert banc.note_d_ensemble({"appels": 0}) == 0.0


def test_une_facon_n_est_adoptee_que_si_elle_bat_nettement_celle_en_service() -> None:
    """Le banc ne change la facon de questionner le modele que pour un gain mesure d'au moins ``MARGE_D_ADOPTION`` sur
    la note d'ensemble : trois appels par facon, c'est peu, et changer pour du bruit ferait osciller le labo."""
    service = {"style": "actuel", "temperature": 0.7, "reflexion": True}
    autre = {"style": "voisinage", "temperature": 0.3, "reflexion": True}

    def resultat(reglage: dict, note: float) -> dict:
        resume = {"appels": 3, "appels_mesurables": 3, "valides": note, "distinctes": 1.0,
                  "meilleur_groupe": 1.0, "hors_muets": 1.0, "variete": 1.0, "chemin": 1.0, "muets": 0}
        return {"variante": {"nom": reglage["style"], **reglage}, "resume": resume,
                "note": banc.note_d_ensemble(resume)}

    nettement = [resultat(autre, 0.70), resultat(service, 0.60)]
    assert banc.facon_a_adopter(nettement, service) == autre
    a_peine = [resultat(autre, 0.61), resultat(service, 0.60)]
    assert banc.facon_a_adopter(a_peine, service) is None, "un ecart d'un centieme n'est pas une raison de changer"
    assert banc.facon_a_adopter([resultat(service, 0.60), resultat(autre, 0.20)], service) is None, "celle en service reste la meilleure"
    assert banc.facon_a_adopter([resultat(autre, 0.70)], service) is None, "celle en service n'a pas ete mesuree : pas de comparaison"
    assert banc.facon_a_adopter([], service) is None


@pytest.mark.parametrize("bad_note", [float("inf"), float("nan"), -0.01, 1.01])
def test_une_note_invalide_ne_peut_pas_promouvoir_une_variante(bad_note: float) -> None:
    service = {"style": "actuel", "temperature": 0.7, "reflexion": True}
    autre = {"style": "voisinage", "temperature": 0.3, "reflexion": True}
    resume = {"appels": 3, "appels_mesurables": 3, "valides": 1.0, "distinctes": 1.0,
              "meilleur_groupe": 1.0, "hors_muets": 1.0, "variete": 1.0, "chemin": 1.0, "muets": 0}
    service_result = {"variante": service, "resume": resume, "note": banc.note_d_ensemble(resume)}
    bad_result = {"variante": autre, "resume": resume, "note": bad_note}

    assert banc.facon_a_adopter([service_result, bad_result], service) is None


def test_une_note_sans_recu_reproductible_ou_reference_mesuree_ne_peut_pas_etre_adoptee() -> None:
    service = {"style": "actuel", "temperature": 0.7, "reflexion": True}
    autre = {"style": "voisinage", "temperature": 0.3, "reflexion": True}
    resume = {"appels": 3, "appels_mesurables": 3, "valides": 1.0, "distinctes": 1.0,
              "meilleur_groupe": 1.0, "hors_muets": 1.0, "variete": 1.0, "chemin": 1.0, "muets": 0}
    actual = {"variante": service, "resume": resume, "note": banc.note_d_ensemble(resume)}
    non_reproductible = {"variante": autre, "resume": resume, "note": 0.9}

    assert banc.facon_a_adopter([actual, non_reproductible], service) is None
    assert banc.facon_a_adopter([non_reproductible], service) is None


def test_un_classement_n_invente_pas_de_meilleure_variante_sur_des_scores_nuls_ex_aequo() -> None:
    variantes = [
        {"variante": {"style": style, "temperature": 0.3, "reflexion": True},
         "resume": {"appels": 3, "appels_mesurables": 3, "valides": 0.0, "distinctes": 0.0,
                    "meilleur_groupe": None, "hors_muets": None, "variete": None,
                    "chemin": None, "muets": 3},
         "note": 0.0}
        for style in ("actuel", "voisinage")
    ]

    assert banc._interpreter_classement(variantes)["statut"] == "NO_DISCRIMINATING_SCORE"


@pytest.mark.parametrize("response", [None, 42, {"propositions": 42}, {"propositions": {"x": 1}}])
def test_reponse_mal_formee_est_rejetee_sans_exception(response) -> None:
    import labo_cerveau

    valid, rejected, returned, shape_ok = banc._propositions_reponse(response, ["duree"], DOMAINES, labo_cerveau)

    assert valid == []
    assert rejected == 0
    assert returned == 0
    assert shape_ok is False


def test_reponse_valide_sans_proposition_est_un_zero_mesure_pas_une_absence_de_donnees() -> None:
    import labo_cerveau

    valid, rejected, returned, shape_ok = banc._propositions_reponse(
        {"propositions": []}, ["duree"], DOMAINES, labo_cerveau
    )
    resume = banc.resumer([{
        "demandees": 1, "valides": len(valid), "distinctes": len(valid),
        "reponse_forme_valide": shape_ok, "meilleur_groupe": None, "hors_muets": None,
        "variete": None, "chemin": None, "duree_s": 0.1,
    }])

    assert valid == [] and rejected == 0 and returned == 0 and shape_ok
    assert resume["appels_mesurables"] == 1
    assert banc.note_d_ensemble(resume) == 0.0


def test_la_facon_en_service_est_toujours_mesuree_dans_le_banc() -> None:
    """Sans elle, aucune comparaison n'est possible (`facon_a_adopter` refuse) : le banc l'ajoute si elle manque."""
    en_service = {"style": "actuel", "temperature": 0.3, "reflexion": True}
    variantes = banc.variantes_a_mesurer(en_service)
    assert sum(1 for v in variantes if banc._cle(v) == banc._cle(en_service)) == 1, "présente une fois, pas deux"
    inedite = {"style": "voisinage", "temperature": 0.9, "reflexion": False}
    variantes = banc.variantes_a_mesurer(inedite)
    assert banc._cle(variantes[0]) == banc._cle(inedite) and variantes[0]["nom"].startswith("en service")
    assert len(variantes) == len(banc.VARIANTES) + 1


def test_chaque_facon_du_banc_est_une_consigne_que_le_labo_sait_donner() -> None:
    """Le banc mesure les consignes du LABO (labo_cerveau_textes.STYLES), pas des copies : sinon la façon adoptée ne
    serait pas celle qui a été mesurée."""
    import labo_cerveau

    assert {v["style"] for v in banc.VARIANTES} <= set(labo_cerveau.textes.STYLES)


def test_adopter_ecrit_le_reglage_que_le_cerveau_relit(tmp_path: Path) -> None:
    import labo_cerveau

    choix = {"style": "actuel", "temperature": 0.3, "reflexion": True}
    fichier = banc.ecrire_le_reglage(tmp_path, choix, note=0.795, banc_json="runtime/reports/labo_ia/BANC_x.json", modele="qwen3:8b")
    assert fichier == tmp_path / labo_cerveau.REGLAGE and fichier.is_file()
    assert labo_cerveau.reglage_de_l_ia(tmp_path) == choix
    contenu = json.loads(fichier.read_text(encoding="utf-8"))
    assert contenu["note"] == 0.795 and contenu["modele"] == "qwen3:8b" and contenu["mesure_le"]
    assert not list(fichier.parent.glob("*.tmp")), "écriture atomique : aucun fichier provisoire ne reste"

def test_le_banc_mesure_le_modele_et_le_contexte_choisis_par_le_runtime(tmp_path: Path, monkeypatch) -> None:
    import contextlib
    import labo_cerveau as cerveau
    import labo_ia_locale as ia
    from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant

    racine = tmp_path
    espace = racine / "espace"
    campagne = racine / "campagne"
    campagne.mkdir()
    etat = racine / "runtime" / "labo_autonome" / "ETAT.json"
    etat.parent.mkdir(parents=True)
    etat.write_text(json.dumps({"exploration": {"espace": str(espace)}}), encoding="utf-8")
    appels: list[dict] = []

    monkeypatch.setattr(cerveau, "moteur_du_labo", lambda: (DOMAINES, None))
    monkeypatch.setattr(cerveau.juge, "campagne_de", lambda _espace, _racine: campagne)
    monkeypatch.setattr(cerveau, "lire_la_campagne", lambda _path: [])
    monkeypatch.setattr(cerveau, "_lecons", lambda _essais, _domaines: (LECONS, ["duree"]))
    monkeypatch.setattr(cerveau, "noms_pour_l_ia", lambda _lecons, _domaines: ["duree"])
    monkeypatch.setattr(cerveau, "meilleurs_essais", lambda *_args: [])
    monkeypatch.setattr(cerveau, "domaines_utiles", lambda domaines: domaines)
    monkeypatch.setattr(cerveau, "campagnes_du_passe", lambda *_args: [])
    monkeypatch.setattr(apprenant, "profil_des_reglages", lambda *_args, **_kwargs: PROFIL)
    monkeypatch.setattr(ia, "place_suffisante", lambda: (True, ""))
    monkeypatch.setattr(ia, "meilleur_modele", lambda: "qwen3:14b")
    monkeypatch.setattr(cerveau.juge, "indices_choisis", lambda _espace: set())
    monkeypatch.setattr(cerveau, "lire_le_registre", lambda _espace: [])
    monkeypatch.setattr(cerveau, "reglages_geles", lambda _root: [])
    monkeypatch.setattr(cerveau, "voisins_des_gels", lambda *_args: [])

    def composer(**kwargs):
        assert kwargs["taille"] == 64
        assert kwargs["propositions_ia"]
        assert all(proposition["duree"] == 120 for proposition in kwargs["propositions_ia"])
        return {"parts": {"ia": 1}, "ia": {"proposees": len(kwargs["propositions_ia"]),
                                                "retenues": int(bool(kwargs["propositions_ia"]))}}

    monkeypatch.setattr(cerveau, "composer_le_lot", composer)

    @contextlib.contextmanager
    def serveur(**_kwargs):
        yield True

    monkeypatch.setattr(ia, "serveur_a_la_demande", serveur)

    def demander(*_args, **kwargs):
        appels.append(kwargs)
        if len(appels) == 1:
            return 42  # un appel de forme invalide ne doit pas arrêter les suivants
        if len(appels) == 2:
            raise RuntimeError("réponse IA simulée absente")
        return {"propositions": [{"duree": 120}, {"duree": 900}], "idee": "hypothèse de test"}

    monkeypatch.setattr(ia, "demander", demander)
    monkeypatch.setattr(cerveau.textes, "consigne_pour_l_ia", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(cerveau.textes, "schema_des_propositions", lambda *_args, **_kwargs: {})

    assert banc.main(["--mesurer", "--root", str(racine), "--combien", "1"]) == 0
    assert appels
    assert len(appels) == len(banc.VARIANTES) * len(banc.GRAINES)
    assert all(appel.get("modele") == "qwen3:14b" for appel in appels)
    assert all(appel.get("contexte") == ia.contexte_pour("qwen3:14b") for appel in appels)
    rapports = list((racine / banc.SORTIE).glob("BANC_*.json"))
    assert len(rapports) == 1
    recu = json.loads(rapports[0].read_text(encoding="utf-8"))
    assert recu["modele"] == "qwen3:14b" and recu["contexte"] == ia.contexte_pour("qwen3:14b")
    assert recu["statut"] == "MEASURED"
    en_service = next(r for r in recu["resultats"] if r["variante"]["style"] == "actuel")
    assert any(appel["erreur_forme"] == "int" for resultat in recu["resultats"] for appel in resultat["appels"])
    assert any(appel["erreur_appel"] and "RuntimeError" in appel["erreur_appel"]
               for resultat in recu["resultats"] for appel in resultat["appels"])
    assert en_service["selection"]["retenues_dans_le_lot"] == 1
    assert en_service["selection"]["propositions_conformes_domaine"] == 2
    assert en_service["selection"]["gardees_par_le_garde"] == 1
    assert en_service["selection"]["rejetees_par_le_garde"] == 1


def test_aucun_reglage_testable_ne_demarre_pas_l_ia_et_est_classe_non_applicable(tmp_path: Path, monkeypatch) -> None:
    import labo_cerveau as cerveau
    import labo_ia_locale as ia

    etat = tmp_path / "runtime" / "labo_autonome" / "ETAT.json"
    etat.parent.mkdir(parents=True)
    etat.write_text(json.dumps({"exploration": {"espace": str(tmp_path / "espace")}}), encoding="utf-8")
    campagne = tmp_path / "campagne"
    campagne.mkdir()
    monkeypatch.setattr(cerveau, "moteur_du_labo", lambda: ({"duree": (30, 60)}, lambda _i: None))
    monkeypatch.setattr(cerveau.juge, "campagne_de", lambda *_args: campagne)
    monkeypatch.setattr(cerveau, "lire_la_campagne", lambda _path: [])
    monkeypatch.setattr(cerveau, "_lecons", lambda *_args: ({}, []))
    monkeypatch.setattr(cerveau, "noms_pour_l_ia", lambda *_args: [])
    monkeypatch.setattr(ia, "place_suffisante", lambda: (_ for _ in ()).throw(AssertionError("IA should not start")))

    assert banc.main(["--mesurer", "--root", str(tmp_path)]) == 3

    rapports = list((tmp_path / banc.SORTIE).glob("BANC_*.json"))
    assert len(rapports) == 1
    recu = json.loads(rapports[0].read_text(encoding="utf-8"))
    assert recu["statut"] == "NOT_APPLICABLE_NO_TESTABLE_AXES"
    assert recu["resultats"] == []


def test_aucune_reponse_valide_ne_produit_pas_de_classement_ni_de_note_zero(tmp_path: Path, monkeypatch) -> None:
    import contextlib
    import labo_cerveau as cerveau
    import labo_ia_locale as ia
    from hl_observer.backtesting import copy_vault_labo_apprenant as apprenant

    etat = tmp_path / "runtime" / "labo_autonome" / "ETAT.json"
    etat.parent.mkdir(parents=True)
    etat.write_text(json.dumps({"exploration": {"espace": str(tmp_path / "espace")}}), encoding="utf-8")
    campagne = tmp_path / "campagne"
    campagne.mkdir()
    monkeypatch.setattr(cerveau, "moteur_du_labo", lambda: (DOMAINES, lambda _i: None))
    monkeypatch.setattr(cerveau.juge, "campagne_de", lambda *_args: campagne)
    monkeypatch.setattr(cerveau, "lire_la_campagne", lambda _path: [])
    monkeypatch.setattr(cerveau, "_lecons", lambda *_args: (LECONS, ["duree"]))
    monkeypatch.setattr(cerveau, "noms_pour_l_ia", lambda *_args: ["duree"])
    monkeypatch.setattr(cerveau, "meilleurs_essais", lambda *_args: [])
    monkeypatch.setattr(cerveau, "domaines_utiles", lambda domaines: domaines)
    monkeypatch.setattr(cerveau, "campagnes_du_passe", lambda *_args: [])
    monkeypatch.setattr(apprenant, "profil_des_reglages", lambda *_args, **_kwargs: PROFIL)
    monkeypatch.setattr(cerveau.juge, "indices_choisis", lambda _espace: set())
    monkeypatch.setattr(cerveau, "lire_le_registre", lambda _espace: [])
    monkeypatch.setattr(cerveau, "reglages_geles", lambda _root: [])
    monkeypatch.setattr(cerveau, "voisins_des_gels", lambda *_args: [])
    monkeypatch.setattr(ia, "place_suffisante", lambda: (True, ""))
    monkeypatch.setattr(ia, "meilleur_modele", lambda: "qwen3:8b")
    monkeypatch.setattr(ia, "contexte_pour", lambda _model: 8192)

    @contextlib.contextmanager
    def serveur():
        yield True

    monkeypatch.setattr(ia, "serveur_a_la_demande", serveur)
    monkeypatch.setattr(ia, "demander", lambda *_args, **_kwargs: {"propositions": 42})
    monkeypatch.setattr(cerveau.textes, "consigne_pour_l_ia", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(cerveau.textes, "schema_des_propositions", lambda *_args, **_kwargs: {})

    assert banc.main(["--mesurer", "--root", str(tmp_path), "--combien", "1"]) == 3

    rapports = list((tmp_path / banc.SORTIE).glob("BANC_*.json"))
    assert len(rapports) == 1
    recu = json.loads(rapports[0].read_text(encoding="utf-8"))
    assert recu["statut"] == "UNMEASURABLE_NO_VALID_RESPONSES"
    assert all(result["note"] is None for result in recu["resultats"])
