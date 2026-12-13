"""Une passe complète du Certificateur, puis arrêt (5/12/2026).

Florent : « le certificateur doit faire une passe entière et s'arrêter. Pas de boucles. Sans rien oublier une passe
complète avec tous les cmd et tous les modules », puis « coffre données externe doit être lancé via le certificateur »
et « tout doit passer par certificateur ».

Verrouille :
- le rattrapage et les données dérivées vont JUSQU'AU BOUT quand le Certificateur le demande (plus de « la suite au
  passage suivant » après 40 ou 45 minutes) ;
- les rubans de session déjà scellés et figés sont mis de côté APRÈS le scellement, puis compressés sans perte dans le
  même passage ;
- la fenêtre de suivi suit le passage et se ferme quand il est fini (jamais d'orphelin) ;
- COFFRE_DONNEES_EXTERNES.cmd passe par le Certificateur ;
- l'ordre du lanceur : tout ce qui prépare des données tourne AVANT l'unique scellement.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import archiver_tapes  # noqa: E402
import coffre_derives  # noqa: E402
import rattrapage_complet  # noqa: E402
import suivi_coffre  # noqa: E402

LANCEUR = RACINE / "Certificateur Coffre Fort.cmd"


def _lignes_actives(chemin: Path) -> list[str]:
    texte = chemin.read_bytes().decode("utf-8", "replace")
    return [x.strip() for x in texte.splitlines() if x.strip() and not re.match(r"\s*(rem\b|::)", x, re.I)]


def test_le_rattrapage_va_jusqu_au_bout_quand_le_certificateur_le_demande() -> None:
    assert rattrapage_complet.budgets_du_passage(2400.0, jusqu_au_bout=False) == (2400.0, 600.0)
    passage, comptant = rattrapage_complet.budgets_du_passage(2400.0, jusqu_au_bout=True)
    assert passage == comptant == rattrapage_complet.JUSQU_AU_BOUT_S >= 24 * 3600.0
    ligne = next(x for x in _lignes_actives(LANCEUR) if "rattrapage_complet.py" in x and x.startswith('"%CV_PYTHON%"'))
    assert "--jusqu-au-bout" in ligne and "--budget-s" not in ligne


def test_les_donnees_derivees_vont_jusqu_au_bout(tmp_path: Path, monkeypatch) -> None:
    vus: list[tuple[float, bool]] = []

    def deposer(racine, *, budget_s, dire, jusqu_au_bout=False):
        vus.append((budget_s, jusqu_au_bout))
        return {"statut": "TERMINE"}

    monkeypatch.setattr(coffre_derives, "deposer", deposer)
    assert coffre_derives.main(["--root", str(tmp_path), "--jusqu-au-bout"]) == 0
    assert coffre_derives.main(["--root", str(tmp_path)]) == 0
    # 12/12/2026 : « jusqu'au bout » ne coupe plus non plus le nombre de fichiers neufs par famille (plafond de 80 levé).
    assert vus == [(coffre_derives.JUSQU_AU_BOUT_S, True), (2700.0, False)]
    ligne = next(x for x in _lignes_actives(LANCEUR) if "coffre_derives.py" in x and x.startswith('"%CV_PYTHON%"'))
    assert "--jusqu-au-bout" in ligne and "--budget-s" not in ligne


def test_les_rubans_figes_scelles_sont_compresses_dans_le_meme_passage(tmp_path: Path, monkeypatch) -> None:
    import sceller_coffre_local

    appels: list[float] = []

    def compresser(root, *, age_min_s, **_):
        appels.append(age_min_s)
        return {"candidats": 1, "compresses": 1, "conserves_en_clair": [], "octets_avant": 10, "octets_apres": 2}

    monkeypatch.setattr(sceller_coffre_local, "compresser_rubans_figes", compresser)
    assert archiver_tapes.main(["--root", str(tmp_path), "--figes-seulement", "--compresser"]) == 0
    assert appels == [600.0]
    assert archiver_tapes.main(["--root", str(tmp_path), "--figes-seulement"]) == 0
    assert appels == [600.0]                                  # sans --compresser : rien n'est compressé


def test_la_fenetre_de_suivi_se_ferme_quand_le_passage_est_fini(monkeypatch) -> None:
    fini = subprocess.run([sys.executable, "-c", "pass"], check=True)
    assert fini.returncode == 0
    mort = subprocess.Popen([sys.executable, "-c", "pass"])
    mort.wait()
    monkeypatch.setattr(suivi_coffre, "lire_statut", lambda chemin: {"termine": False})
    monkeypatch.setattr(suivi_coffre, "lire_le_plan", lambda racine: None)
    monkeypatch.setattr(suivi_coffre, "lire_couverture", lambda racine: None)
    monkeypatch.setattr(suivi_coffre, "lire_rattrapage_progression", lambda racine: None)
    monkeypatch.setattr(suivi_coffre, "_inspecter_processus_verrou", lambda racine: (None, None))
    monkeypatch.setattr(suivi_coffre, "rendre", lambda *a, **k: ["suivi"])
    monkeypatch.setattr(suivi_coffre.os, "system", lambda *a: 0)
    tours = {"n": 0}

    def quitter(duree):
        tours["n"] += 1
        assert tours["n"] < 50, "la fenêtre de suivi ne s'est pas fermée après la fin du passage"
        return False

    monkeypatch.setattr(suivi_coffre, "_quitter_demande", quitter)
    assert suivi_coffre.boucle(Path("absent.json"), intervalle=0.2, pid_suivi=mort.pid) == 0


def test_la_fenetre_de_suivi_reste_ouverte_tant_que_le_passage_tourne(monkeypatch) -> None:
    """Un ancien « terminé » du scellement précédent ne la ferme plus pendant le rattrapage du passage en cours."""
    import os

    monkeypatch.setattr(suivi_coffre, "lire_statut", lambda chemin: {"termine": True})
    monkeypatch.setattr(suivi_coffre, "lire_le_plan", lambda racine: None)
    monkeypatch.setattr(suivi_coffre, "lire_couverture", lambda racine: None)
    monkeypatch.setattr(suivi_coffre, "lire_rattrapage_progression", lambda racine: None)
    monkeypatch.setattr(suivi_coffre, "_inspecter_processus_verrou", lambda racine: (False, None))
    monkeypatch.setattr(suivi_coffre, "rendre", lambda *a, **k: ["suivi"])
    monkeypatch.setattr(suivi_coffre.os, "system", lambda *a: 0)
    tours = {"n": 0}

    def quitter(duree):
        tours["n"] += 1
        return tours["n"] >= 20                               # « q » au 20e tour : sinon elle serait restée ouverte

    monkeypatch.setattr(suivi_coffre, "_quitter_demande", quitter)
    assert suivi_coffre.boucle(Path("absent.json"), intervalle=0.2, pid_suivi=os.getpid()) == 0
    assert tours["n"] == 20


def test_le_certificateur_ouvre_un_suivi_qui_se_ferme_seul() -> None:
    ligne = next(x for x in _lignes_actives(LANCEUR) if "SUIVI_COFFRE.cmd" in x and x.lower().startswith("if exist"))
    assert "cmd /c" in ligne.lower() and "--suivre-le-passage" in ligne
    suivi = next(x for x in _lignes_actives(RACINE / "SUIVI_COFFRE.cmd") if "suivi_coffre.py" in x)
    assert "%*" in suivi


def test_coffre_donnees_externes_passe_par_le_certificateur() -> None:
    actives = _lignes_actives(RACINE / "COFFRE_DONNEES_EXTERNES.cmd")
    appel = next(i for i, x in enumerate(actives) if "Certificateur Coffre Fort.cmd" in x and x.lower().startswith("call"))
    direct = [i for i, x in enumerate(actives) if "coffre_donnees_externes.py" in x]
    plan = next(i for i, x in enumerate(actives) if x.lower().startswith(":plan_seul"))
    assert all(i > plan for i in direct)                      # l'outil seul : uniquement pour --plan (lecture seule)
    assert appel < plan


def test_tout_ce_qui_prepare_des_donnees_tourne_avant_l_unique_scellement() -> None:
    actives = _lignes_actives(LANCEUR)
    appels = [x for x in actives if x.startswith('"%CV_PYTHON%"')]

    def rang(outil: str) -> int:
        trouves = [i for i, x in enumerate(appels) if f"tools\\{outil}" in x]
        assert len(trouves) == 1, f"{outil} doit être lancé exactement une fois : {trouves}"
        return trouves[0]

    scellement = rang("sceller_coffre_local.py")
    for outil, option in (("rattrapage_complet.py", "--jusqu-au-bout"),
                          ("coffre_donnees_externes.py", "--sans-scellement"),
                          ("reparer_quarantaine.py", "--sans-scellement"),
                          ("prouver_scellement.py", "--sans-scellement")):
        assert rang(outil) < scellement, outil
        assert option in appels[rang(outil)], outil
    archive = rang("archiver_tapes.py")
    assert archive > scellement and "--compresser" in appels[archive] and "--figes-seulement" in appels[archive]
    assert "--budget-ticks-s" in appels[scellement]


def test_le_catalogue_ecrit_une_carte_du_coffre_lisible_par_l_ia_et_le_labo(tmp_path: Path, monkeypatch) -> None:
    """5/12/2026, Florent : « remplir le coffre fort de données compressées sans pertes et facilement lisibles pour l'IA
    et pour le labo ». À chaque passage, l'étape 4 écrit aussi LISEZ_MOI_DU_COFFRE.md : une ligne par famille (tiroir,
    origine, période, volume, où, comment la lire), les règles, et la porte de lecture commune."""
    import catalogue_labo

    faux = {"schema": "x", "genere_ms": 1_795_000_000_000,
            "regles": ["Origine ALINA et origine EXTERNE ne se mélangent jamais."],
            "par_tiroir": {"LOCAL / ALINA": {"familles": 1, "octets": 2_000_000_000}},
            "familles": [{"famille": "asset_ctx", "tiroir": "LOCAL", "origine": "ALINA", "ou": "runtime/coffre_certifie/x/",
                          "format": "lignes JSON compressées sans perte", "lecteur": "tools/magasin_barres.py",
                          "shards": 524, "octets": 562_158_465, "lignes": 13_524_250, "coins": 242,
                          "premier_jour": "2026-11-07", "dernier_jour": "2026-12-04"}]}
    monkeypatch.setattr(catalogue_labo, "construire", lambda root: faux)
    monkeypatch.setattr(catalogue_labo, "inscrire_tiroir_externe", lambda root: False)
    monkeypatch.setattr(catalogue_labo, "inscrire_tiroir_derives", lambda root: False)
    assert catalogue_labo.main(["--root", str(tmp_path)]) == 2, "un catalogue sans état DERIVES prouvé reste bloqué"
    carte = (tmp_path / catalogue_labo.LISEZ_MOI).read_text(encoding="utf-8")
    for attendu in ("asset_ctx", "LOCAL", "ALINA", "2026-11-07", "2026-12-04", "13 524 250", "tools/magasin_barres.py",
                    "ouvrir_lecture", "ne se mélangent jamais", "CATALOGUE_LABO.json"):
        assert attendu in carte, attendu


def test_l_audit_du_rattrapage_parcourt_les_magasins_en_parallele_comme_le_scelleur(tmp_path: Path, monkeypatch) -> None:
    """5/12/2026 (« Fais tout ») : l'audit du rattrapage durait 50 min sur un seul processus alors que le scelleur fait le
    MÊME recensement en parallèle (même fonction, même règle mémoire : `travailleurs_conseilles`)."""
    import scellement_parallele as SP

    from hl_observer.datasets import recensement_donnees as RD

    vus: dict = {}
    monkeypatch.setattr(SP, "travailleurs_conseilles", lambda *a, **k: 6)
    monkeypatch.setattr(RD, "recenser", lambda root, **k: vus.update(k) or {"entrees_parcourues": 0})
    rattrapage_complet.auditer_coffre_complet(tmp_path)
    assert vus.get("travailleurs") == 6


def test_le_journal_du_scelleur_horodate_ses_etapes(capsys) -> None:
    """5/12/2026 (audit de vitesse) : sans heure dans son journal, le détail des 138 min du scellement était impossible à
    mesurer. Les lignes d'étape portent désormais l'heure ; le reste du journal est inchangé."""
    import re as _re

    import sceller_coffre_local as S

    S._log(None, "ETAPE 2/3 - Je certifie chaque fichier (% = progression totale) :")
    S._log(None, "   ... 250,000 lignes lues")
    sortie = capsys.readouterr().out.splitlines()
    assert _re.fullmatch(r"ETAPE 2/3 - Je certifie chaque fichier \(% = progression totale\) :  \[\d\d:\d\d:\d\d\]", sortie[0])
    assert sortie[1] == "   ... 250,000 lignes lues"


def test_les_carnets_ont_une_part_fixe_par_passage_pour_que_la_passe_se_termine() -> None:
    """6/12/2026 : 380 690 heures de carnets sans compte prendraient des jours ; 2 h par passage, la suite au suivant."""
    assert rattrapage_complet.budget_des_carnets(rattrapage_complet.JUSQU_AU_BOUT_S) == 2 * 3600.0
    assert rattrapage_complet.budget_des_carnets(600.0) == 600.0
    texte = (RACINE / "tools" / "rattrapage_complet.py").read_text(encoding="utf-8")
    assert "budget_s=budget_des_carnets(part)" in texte


def test_la_compression_des_sessions_finies_prend_les_processus_que_la_memoire_permet(tmp_path: Path, monkeypatch) -> None:
    """6/12/2026 (vitesse de toutes les étapes) : 3 processus fixes → la règle mémoire du scelleur (jusqu'à 6, 6 Go
    gardés aux collecteurs) ; un fichier compressé est le même quel que soit le nombre de processus."""
    import scellement_parallele as SP
    import sceller_coffre_local

    vus: list[int] = []
    monkeypatch.setattr(SP, "travailleurs_conseilles", lambda *a, **k: 6)
    monkeypatch.setattr(sceller_coffre_local, "compresser_rubans_figes",
                        lambda root, *, age_min_s, travailleurs=3, **_: (vus.append(travailleurs),
                                                                          {"candidats": 0, "compresses": 0})[1])
    assert archiver_tapes.compresser_les_archives(tmp_path, age_min_s=600.0) == 0
    monkeypatch.setattr(SP, "travailleurs_conseilles", lambda *a, **k: 0)          # mémoire juste : comme avant
    archiver_tapes.compresser_les_archives(tmp_path, age_min_s=600.0)
    assert vus == [6, 3]


def test_la_progression_du_rattrapage_n_ecrit_plus_le_disque_a_chaque_tache(tmp_path: Path, monkeypatch) -> None:
    """6/12/2026 (« Un code plus intelligent et plus rapide ») : 2 écritures disque forcées par tâche de réparation
    (3 millions sur un plan de 1,5 million) pour un simple affichage. Le battement d'une seconde publie déjà la valeur la
    plus récente : une mise à jour ne fait que changer la mémoire, sauf un changement d'étape, écrit tout de suite."""
    ecrites: list[dict] = []
    monkeypatch.setattr(rattrapage_complet, "ecrire_progression_live", lambda root, **c: ecrites.append(dict(c)))
    suivi = rattrapage_complet.ProgressionRattrapage(tmp_path, intervalle_s=3600.0)
    suivi.demarrer(stage="INVENTAIRE_TROUS")
    for k in range(1000):
        suivi.mettre_a_jour(stage="RATTRAPAGE_TROUS", sous_etape="TACHE_TERMINEE", rang=k)
    suivi.mettre_a_jour(stage="RATTRAPAGE_TROUS", sous_etape="BUDGET_ECOULE", rang=1000)
    suivi.terminer(stage="FINI")
    assert len(ecrites) <= 4, f"{len(ecrites)} écritures pour 1 001 mises à jour"
    assert ecrites[-1]["stage"] == "FINI" and ecrites[-1]["rang"] == 1000, "la dernière valeur est bien publiée"
    assert any(e.get("sous_etape") == "BUDGET_ECOULE" for e in ecrites), "un changement d'étape s'écrit tout de suite"


def test_la_progression_n_ecrit_pas_le_disque_quand_la_sous_etape_alterne_a_chaque_tache(tmp_path: Path,
                                                                                           monkeypatch) -> None:
    """6/12/2026, MESURÉ en passe réelle (19:50-19:52) : 59 tâches/s au lieu de milliers — chaque tâche publie
    « TACHE_RATTRAPAGE » puis « TACHE_TERMINEE » : la sous-étape ALTERNE, et la règle « écrire à chaque changement de
    sous-étape » faisait encore 2 écritures forcées (fsync) par tâche, même pour une tâche déjà faite sautée (~7 h sur
    1,55 million). Mon premier test gardait la même sous-étape. Désormais : tout de suite au changement d'ÉTAPE ;
    sinon au plus une écriture par intervalle (le battement publie la dernière valeur) ; la valeur finale toujours."""
    ecrites: list[dict] = []
    monkeypatch.setattr(rattrapage_complet, "ecrire_progression_live", lambda root, **c: ecrites.append(dict(c)))
    suivi = rattrapage_complet.ProgressionRattrapage(tmp_path, intervalle_s=3600.0)
    suivi.demarrer(stage="INVENTAIRE_TROUS")
    for k in range(1000):
        suivi.mettre_a_jour(stage="RATTRAPAGE_TROUS", sous_etape="TACHE_RATTRAPAGE", rang=k)
        suivi.mettre_a_jour(stage="RATTRAPAGE_TROUS", sous_etape="TACHE_TERMINEE", rang=k, statut="DEJA_COMBLE")
    suivi.mettre_a_jour(stage="CARNETS", sous_etape="DEBUT")
    suivi.terminer(stage="FINI")
    assert len(ecrites) <= 5, f"{len(ecrites)} écritures pour 2 000 mises à jour qui alternent"
    assert any(e.get("stage") == "CARNETS" for e in ecrites), "un changement d'étape s'écrit tout de suite"
    assert ecrites[-1]["stage"] == "FINI" and ecrites[-1]["rang"] == 999, "la dernière valeur est publiée"


def test_appele_par_le_certificateur_le_rattrapage_ne_reaudite_pas_les_magasins(tmp_path: Path, monkeypatch) -> None:
    """6/12/2026, mesuré : 24 à 27 min d'audit des magasins à CHAQUE lancement du rattrapage, pour un rapport que rien
    ne lit ; le scelleur refait le recensement complet dans le même passage. Appelé par le Certificateur : le parcours
    seul (≈ 10 s), dit dans le rapport. Lancé à la main : l'audit complet, comme avant."""
    from hl_observer.datasets import recensement_donnees as RD

    appels: list[dict] = []
    monkeypatch.setattr(RD, "recenser", lambda root, **k: (appels.append(k), {"totaux": {}, "listes": {}})[1])
    monkeypatch.setattr(rattrapage_complet, "ecrire_progression_live", lambda *a, **k: None)
    par_certificateur = rattrapage_complet.auditer_coffre_complet(tmp_path, appele_par_certificateur=True)
    rattrapage_complet.auditer_coffre_complet(tmp_path, appele_par_certificateur=False)
    assert appels[0]["audit_des_magasins"] is False and appels[1]["audit_des_magasins"] is True
    assert "scelleur" in par_certificateur["audit_des_magasins"]
