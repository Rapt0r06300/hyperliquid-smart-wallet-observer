"""RATTRAPAGE.cmd, voie rapide du labo (13/12/2026).

Florent : « il faudrait que tu trouves une solution pour rattrapage cmd, Il faut vraiment que ce CMD rattrape absolument
toutes les données qu'on a besoin pour le labo. Et on doit récupérer ces données ultra rapidement. »

Mesuré sur le passage complet lancé le 12/12/2026 à 14:19 : rattrapage 8 h 04, réparation de la quarantaine 9 h (pour
570 lignes TWAP), preuves 28 min, puis scellement de tout le projet (~5 h pour 83 Go) : les données du labo attendaient
~20 h. Par défaut, le lanceur ne fait plus que ce qui amène des données au labo ; le reste est REMIS au passage complet du
Certificateur (jamais sauté), et `--complet` garde l'ancien comportement.

18/12/2026 — Florent : « RATTRAPAGE.cmd doit tout réparer tout récupérer et tout envoyer sur le privé pour le labo ».
« la quarantaine et les preuves sont REMISES au passage complet » est PÉRIMÉ : le double-clic les fait aussi, APRÈS les
9 étapes du labo (qui ne les attend pas : la quarantaine a pris 9 h les 12-13/12), scelle ce qu'elles rendent, remet à
jour les magasins et le catalogue du labo, puis ENVOIE au dépôt PRIVÉ GitHub (``labo_envoi_github.py`` : coffre,
téléchargements des tiers, nos ticks ; empreintes vérifiées ; retrait seulement sur autorisation écrite).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
RATTRAPAGE = Path(os.environ.get("RATTRAPAGE_CMD") or RACINE / "RATTRAPAGE.cmd")   # une copie, pour l'essai avant pose

# 14/12/2026 (Florent : « tu me confirmes que rattrapage télécharge toutes les données manquantes ? ») : NON jusque-là,
# il n'admettait que ce que TELECHARGER_DONNEES.cmd avait DÉJÀ téléchargé. L'étape 7 télécharge maintenant elle-même
# (telecharger_donnees.py : SQD, Hydromancer, ProbioticFarmer, CryptoHFTData, gionuibk, photo et reconstruction des
# positions...), APRÈS les scellements du labo (le labo n'attend pas ces heures de réseau), AVANT l'admission au coffre.
ORDRE = ["coffre_a_jour_automatique.py", "garde_morcellement.py", "sceller_coffre_local.py", "rattrapage_complet.py", "coffre_donnees_externes.py",
         "sceller_coffre_local.py", "sceller_coffre_local.py", "telecharger_donnees.py", "cryptohftdata_compacteur.py",
         "coffre_externe_telechargements.py", "coffre_derives.py", "catalogue_labo.py"]
# 18/12/2026 : puis réparer (quarantaine, preuves), sceller ce qu'elles rendent, remettre à jour les magasins et le
# catalogue du labo, et tout envoyer au dépôt PRIVÉ.
LABO_D_ABORD = list(ORDRE)
REPARER_PUIS_ENVOYER = ["reparer_quarantaine.py", "prouver_scellement.py", "sceller_coffre_local.py", "coffre_derives.py",
                        "catalogue_labo.py", "labo_envoi_github.py"]
ORDRE = LABO_D_ABORD + REPARER_PUIS_ENVOYER
# PÉRIMÉ le 18/12/2026 pour reparer_quarantaine.py et prouver_scellement.py (faits par le double-clic, après le labo)
REMIS_AU_PASSAGE_COMPLET = ("archiver_tapes.py", "coffre_zstd.py", "certif_publication.py")


def _lancer(tmp_path: Path, *options: str, codes: dict[str, int] | None = None) -> tuple[subprocess.CompletedProcess,
                                                                                         list[list[str]]]:
    """Le VRAI RATTRAPAGE.cmd, à côté de faux outils qui notent leur nom et leurs arguments, et d'un faux Certificateur."""
    shutil.copy(RATTRAPAGE, tmp_path / RATTRAPAGE.name)
    (tmp_path / "Certificateur Coffre Fort.cmd").write_bytes(b"@echo off\r\necho CERTIFICATEUR=[%*]\r\nexit /b 0\r\n")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "launcher_log.cmd").write_bytes(b"@echo off\r\nexit /b 0\r\n")
    faux = """import os, sys
from pathlib import Path
nom = Path(__file__).name
with Path(os.environ['FAUX_APPELS']).open('a', encoding='utf-8') as f:
    f.write('\\t'.join([nom, *sys.argv[1:]]) + '\\n')
codes = dict(x.split('=') for x in os.environ.get('FAUX_CODES', '').split(';') if x)
raise SystemExit(int(codes.get(nom, '0')))
"""
    for nom in set(ORDRE) | set(REMIS_AU_PASSAGE_COMPLET):
        (tools / nom).write_text(faux, encoding="utf-8")
    appels = tmp_path / "appels.txt"
    env = {**os.environ, "CV_NO_PAUSE": "1", "CV_NO_OPEN": "1", "FAUX_APPELS": str(appels),
           "FAUX_CODES": ";".join(f"{k}={v}" for k, v in (codes or {}).items()),
           "PATH": os.pathsep.join((str(Path(sys.executable).parent), str(Path(os.environ["SYSTEMROOT"]) / "System32"),
                                    os.environ.get("PATH", "")))}
    r = subprocess.run(["cmd", "/c", str(tmp_path / RATTRAPAGE.name), *options], cwd=tmp_path, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                       timeout=120)
    lignes = appels.read_text(encoding="utf-8").splitlines() if appels.exists() else []
    return r, [ligne.split("\t") for ligne in lignes]


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_par_defaut_la_voie_rapide_rattrape_puis_scelle_d_abord_le_labo_sans_les_etapes_de_rangement(tmp_path):
    r, appels = _lancer(tmp_path)
    assert r.returncode == 0, r.stdout[-1500:]
    assert "CERTIFICATEUR=" not in r.stdout, "par défaut, le Certificateur entier (≈ 24 h) n'est plus lancé"
    assert [a[0] for a in appels] == ORDRE, r.stdout[-1500:]
    assert "--en-cours" in appels[0], "d'abord : aucun autre passage ne tourne"
    deja_collecte, rattrapage = appels[2], appels[3]
    assert "--jusqu-au-bout" in rattrapage and "--sans-scellement" in rattrapage, "tout rattraper, sceller ensuite"
    labo, reste = appels[5], appels[6]
    assert deja_collecte == labo, "ce que les collecteurs ont déjà part au coffre AVANT les heures de rattrapage réseau"
    familles = labo[labo.index("--famille") + 1].split(",")
    for f in ("fills_forward", "position", "book_l2", "fills_backfill", "vault_ledger", "position_rattrapee",
              "candle", "candle_comptant", "funding_history"):
        assert f in familles, f"{f} : le labo la lit, elle doit être scellée en premier"
    assert "--famille" not in reste, "puis tout le reste de la collecte, au même passage"
    for scellement in (deja_collecte, labo, reste):
        for option in ("--tout", "--archives", "--recensement", "--reset-affichage",
                       "--vider-flux-vivants-apres-scellage-verifie"):
            assert option not in scellement, f"{option} : pas dans la voie rapide (passage complet seulement)"
    telechargement = appels[7]
    assert telechargement[1:] == ["--racine", str(tmp_path) + os.sep + "."], "tous les jobs, budgets par défaut"
    assert appels[9][0] == "coffre_externe_telechargements.py", "ce qui vient d'être téléchargé entre au coffre"
    assert "--jusqu-au-bout" in appels[10], "les magasins du labo sont mis à jour en entier"
    assert not {a[0] for a in appels} & set(REMIS_AU_PASSAGE_COMPLET)
    assert "[OK]" in r.stdout and "passage complet" in r.stdout, "il dit ce qui reste pour le passage complet"
    # 18/12/2026 : réparer, sceller ce qui est réparé, remettre le labo à jour, puis tout envoyer au dépôt PRIVÉ
    quarantaine, preuves, scellement, derives, catalogue, envoi = appels[len(LABO_D_ABORD):]
    racine = str(tmp_path) + os.sep + "."
    for reparation in (quarantaine, preuves):
        assert reparation[1:] == ["--racine", racine, "--sans-scellement"], "elles préparent, le scelleur scelle"
    assert scellement[1:] == ["--root", racine], "tout ce que les réparations ont rendu, sans rangement"
    assert "--jusqu-au-bout" in derives and catalogue[1:] == ["--root", racine], "le labo voit ce qui est réparé"
    assert envoi[1:] == ["--racine", racine], "le même envoi que le labo : coffre, téléchargements, nos ticks"
    assert "depot prive" in r.stdout.lower(), "il dit où partent les données"


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_si_un_passage_tourne_deja_rien_n_est_lance_en_double(tmp_path):
    r, appels = _lancer(tmp_path, codes={"coffre_a_jour_automatique.py": 3})
    assert [a[0] for a in appels] == ["coffre_a_jour_automatique.py"], "ni rattrapage ni scellement en double"
    assert r.returncode == 3 and "[DEJA EN COURS]" in r.stdout and "[OK]" not in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_un_controle_de_depart_illisible_n_empeche_pas_le_rattrapage_les_verrous_protegent(tmp_path):
    r, appels = _lancer(tmp_path, codes={"coffre_a_jour_automatique.py": 1})
    assert [a[0] for a in appels] == ORDRE and r.returncode == 0


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_un_rattrapage_incomplet_n_empeche_pas_de_sceller_mais_n_est_jamais_annonce_ok(tmp_path):
    r, appels = _lancer(tmp_path, codes={"rattrapage_complet.py": 4})
    assert [a[0] for a in appels] == ORDRE
    assert r.returncode == 4 and "[INCOMPLET]" in r.stdout and "[OK] Termine" not in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_un_telechargement_deja_en_cours_ailleurs_n_est_pas_une_erreur(tmp_path):
    # code 2 = une fenêtre TELECHARGER_DONNEES (ou LANCER_COLLECTEURS) tient déjà le verrou : elle télécharge ces
    # mêmes données ; ce qu'elle a déjà vérifié entre quand même au coffre, ici.
    r, appels = _lancer(tmp_path, codes={"telecharger_donnees.py": 2})
    assert [a[0] for a in appels] == ORDRE
    assert r.returncode == 0 and "[OK] Termine" in r.stdout, r.stdout[-1500:]
    assert "tient deja le verrou" in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_une_source_telechargee_en_echec_n_empeche_pas_l_admission_mais_n_est_jamais_annoncee_ok(tmp_path):
    r, appels = _lancer(tmp_path, codes={"telecharger_donnees.py": 1})
    assert [a[0] for a in appels] == ORDRE, "les autres sources et l'admission continuent"
    assert r.returncode == 1 and "[INCOMPLET]" in r.stdout and "[OK] Termine" not in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_un_scellement_du_labo_en_echec_arrete_les_scellements_et_rend_son_code(tmp_path):
    r, appels = _lancer(tmp_path, codes={"sceller_coffre_local.py": 5})
    noms = [a[0] for a in appels]
    assert noms.count("sceller_coffre_local.py") == 2, "après un échec, on ne scelle pas le reste"
    assert "rattrapage_complet.py" in noms, "un premier scellement en échec n'empêche pas de rattraper"
    assert "coffre_derives.py" not in noms, "pas de magasins dérivés d'un coffre mal scellé"
    # 18/12/2026 : « noms[-1] == catalogue_labo.py » PÉRIMÉ : après le catalogue, les réparations préparent (sans
    # sceller : le scelleur vient d'échouer), puis ce qui est déjà scellé part quand même au dépôt privé.
    assert "catalogue_labo.py" in noms, "le catalogue dit toujours au labo ce qui est au coffre"
    assert noms[noms.index("catalogue_labo.py"):] == ["catalogue_labo.py", "reparer_quarantaine.py",
                                                       "prouver_scellement.py", "labo_envoi_github.py"]
    assert r.returncode == 5 and "[INCOMPLET]" in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_un_envoi_deja_en_cours_ailleurs_n_est_pas_une_erreur(tmp_path):
    # code 4 = le labo (ou une autre fenêtre) envoie déjà vers GitHub : il envoie ces mêmes données au dépôt privé
    r, appels = _lancer(tmp_path, codes={"labo_envoi_github.py": 4})
    assert [a[0] for a in appels] == ORDRE
    assert r.returncode == 0 and "[OK] Termine" in r.stdout and "[DEJA EN COURS]" in r.stdout, r.stdout[-1500:]


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_un_envoi_en_echec_n_est_jamais_annonce_ok(tmp_path):
    r, appels = _lancer(tmp_path, codes={"labo_envoi_github.py": 1})
    assert [a[0] for a in appels] == ORDRE
    assert r.returncode == 1 and "[INCOMPLET]" in r.stdout and "[OK] Termine" not in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("reparation", ["reparer_quarantaine.py", "prouver_scellement.py"])
def test_une_reparation_en_echec_n_empeche_ni_de_sceller_ni_d_envoyer_mais_n_est_jamais_annoncee_ok(tmp_path,
                                                                                                    reparation):
    r, appels = _lancer(tmp_path, codes={reparation: 6})
    assert [a[0] for a in appels] == ORDRE, "l'autre réparation, le scellement et l'envoi continuent"
    assert r.returncode == 6 and "[INCOMPLET]" in r.stdout and "[OK] Termine" not in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_le_labo_n_attend_jamais_les_reparations(tmp_path):
    """La quarantaine a pris 9 h les 12-13/12 : tout ce que le labo lit (scellements, téléchargements, magasins,
    catalogue) est fait AVANT."""
    r, appels = _lancer(tmp_path)
    noms = [a[0] for a in appels]
    assert noms.index("reparer_quarantaine.py") > noms.index("catalogue_labo.py") > noms.index("coffre_derives.py")
    assert noms.index("reparer_quarantaine.py") > noms.index("coffre_externe_telechargements.py")
    assert noms[-1] == "labo_envoi_github.py", "l'envoi en dernier : il emporte aussi ce qui vient d'être réparé"


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("options, attendu", [
    (["--complet"], "--rattrapage-long"),
    (["--court"], ""),
    (["--long"], "--rattrapage-tres-long"),
    (["--plan"], "--rattrapage-long --plan"),
])
def test_complet_court_long_et_plan_gardent_le_certificateur_entier(tmp_path, options, attendu):
    r, appels = _lancer(tmp_path, *options)
    assert f"CERTIFICATEUR=[{attendu}]" in r.stdout, r.stdout[-800:]
    assert appels == [], "rien d'autre n'est lancé à côté du Certificateur"


def test_la_voie_rapide_ouvre_la_fenetre_de_suivi_comme_le_certificateur_apres_le_controle_de_depart():
    """Florent aime VOIR les étapes : même fenêtre de suivi que le Certificateur, sous la même garde CV_NO_OPEN, et
    jamais quand rien n'est lancé (« déjà en cours »)."""
    lignes = [ligne.strip() for ligne in RATTRAPAGE.read_text(encoding="utf-8").splitlines()]
    controle = next(i for i, ligne in enumerate(lignes) if "--en-cours" in ligne and not ligne.lower().startswith("rem"))
    ouverture = next(i for i, ligne in enumerate(lignes) if 'SUIVI_COFFRE.cmd" --suivre-le-passage' in ligne
                     and i > controle)
    assert 'if /I not "%CV_NO_OPEN%"=="1"' in " ".join(lignes[controle:ouverture])
    # 18/12/2026 : « === 1/9 » est devenu « === 1/11 » (réparations et envoi au dépôt privé ajoutés)
    assert ouverture < next(i for i, ligne in enumerate(lignes) if "=== 1/11" in ligne)
