"""Fusion du 1/12/2026 : le rattrapage vit dans le Certificateur, dans le bon ordre ; RATTRAPAGE.cmd n'est qu'un renvoi.

Demande de Florent : « le fusionner, mettre rattrapage dans certificateur », « tout doit se faire intelligemment dans le
bon ordre ». Avant, un rattrapage lance seul laissait ses donnees non certifiees : le coffre, donc le labo, restait
sans donnees fraiches (le 1/12, les bougies du coffre s'arretaient au 28/11).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
CERTIFICATEUR = RACINE / "Certificateur Coffre Fort.cmd"
RATTRAPAGE = RACINE / "RATTRAPAGE.cmd"


def _lignes_actives(chemin: Path) -> list[str]:
    """Lignes executees (ni vides, ni ``rem``) : un commentaire ne lance rien."""
    return [line.strip() for line in chemin.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().lower().startswith("rem")]


def test_le_certificateur_enchaine_les_cinq_etapes_dans_le_bon_ordre():
    actives = _lignes_actives(CERTIFICATEUR)
    # 4/12/2026 : étape 3bis (compression zstd du coffre, demande de Florent) entre CryptoHFTData et le catalogue,
    # puis étape 3ter (données dérivées du labo déposées dans le coffre : « Toutes les données du dépôt doivent passer
    # par le certificateur ») AVANT le catalogue, qui inscrit le tiroir DERIVES.
    # 4/12/2026 : étape 1bis (Florent : « modifie le certificateur pour que tout cela se fasse avant alinasync ») :
    # publier le code puis AlinaSync, APRÈS le rattrapage et AVANT le scellement (qui vérifie le reçu AlinaSync).
    # 5/12/2026 : étape 0 (Florent : « REPARER_FICHIERS_MORCELES.cmd [...] aurait dû être ajouté à certification
    # coffre.cmd ») : la garde du morcellement des rubans de collecte, AVANT le rattrapage.
    # 5/12/2026 : étape 1ter (« Tout doit passer par certification coffre fort.cmd ») : rubans figés déjà scellés mis de
    # côté AVANT le scellement, qui les compresse.
    # 5/12/2026 : étapes 1.1 à 1.3 (externes, quarantaine, preuves) AVANT le scellement ; 2bis (sessions finies mises
    # de côté puis compressées) APRÈS lui.
    outils = ["garde_morcellement.py", "rattrapage_complet.py", "coffre_donnees_externes.py", "reparer_quarantaine.py",
              "prouver_scellement.py", "certif_publication.py", "coffre_externe_telechargements.py",
              "sceller_coffre_local.py", "archiver_tapes.py",
              "cryptohftdata_compacteur.py", "coffre_zstd.py", "coffre_derives.py", "catalogue_labo.py",
              "conduire_labo_par_tranches.py"]
    rangs = []
    for outil in outils:
        appels = [i for i, line in enumerate(actives) if outil in line and line.startswith('"%CV_PYTHON%"')]
        assert len(appels) == 1, f"{outil} doit etre lance exactement une fois : {appels}"
        rangs.append(appels[0])
    assert rangs == sorted(rangs), f"ordre des etapes : {dict(zip(outils, rangs, strict=True))}"
    etapes = [line for line in actives if line.startswith("echo === ETAPE ")]
    assert [e.split("ETAPE ")[1].split(" ")[0] for e in etapes] == ["0", "1/5", "1.1", "1.2", "1.3", "1bis", "1ter", "2/5", "2bis", "3/5", "3bis", "3ter",
                                                                     "4/5", "5/5"]


def test_le_rattrapage_ne_scelle_pas_lui_meme_et_s_arrete_proprement():
    texte = CERTIFICATEUR.read_text(encoding="utf-8")
    ligne = next(line for line in _lignes_actives(CERTIFICATEUR)
                 if "rattrapage_complet.py" in line and line.startswith('"%CV_PYTHON%"'))
    # 5/12/2026 : « une passe complète [...] sans rien oublier » : --jusqu-au-bout remplace %RATTRAPAGE_BUDGET% (40 min)
    assert "--sans-scellement" in ligne and "--appel-par-certificateur" in ligne and "--jusqu-au-bout" in ligne
    # un Ctrl+C pendant l'etape 1 est explique (ce n'est pas une panne) et n'est jamais pris pour un succes muet
    assert 'if "!RC_RATT!"=="130" (' in texte and "AUCUNE DONNEE PERDUE" in texte
    assert 'else if "!RC_RATT!"=="3" (' in texte, "un rattrapage deja en cours doit etre dit"
    # les trois budgets : 40 min par defaut, 6 h, 12 h (l'ancien « --long » de RATTRAPAGE.cmd)
    assert 'set "RATTRAPAGE_BUDGET=2400"' in texte
    assert '"--rattrapage-long" set "RATTRAPAGE_BUDGET=21600"' in texte
    assert '"--rattrapage-tres-long" set "RATTRAPAGE_BUDGET=43200"' in texte


def test_le_plan_seul_s_arrete_avant_tout_scellement():
    actives = _lignes_actives(CERTIFICATEUR)
    plan = next(i for i, line in enumerate(actives) if line.startswith("if defined PLAN_SEUL"))
    sortie = next(i for i in range(plan, len(actives)) if "exit /b 0" in actives[i])
    scellement = next(i for i, line in enumerate(actives) if "sceller_coffre_local.py" in line)
    assert plan < sortie < scellement, "--plan doit sortir AVANT de sceller quoi que ce soit"


def test_un_rattrapage_incomplet_ne_peut_pas_etre_annonce_comme_termine():
    texte = CERTIFICATEUR.read_text(encoding="utf-8")
    actives = _lignes_actives(CERTIFICATEUR)
    actives_avant_aide = actives[:actives.index(":plan_sans_rattrapage")]
    assert 'set "RC_RATT=0"' in texte
    assert 'set "RC_RATT=2"' in texte, "un script de rattrapage absent doit rester un echec visible"
    assert 'set "RC_CAT=0"' in texte
    assert 'set "RC_CAT=2"' in texte, "un catalogue absent doit rester un echec visible"
    assert "[INCOMPLET] Le scellement local a reussi" in texte
    assert "[INCOMPLET] Les donnees locales ont ete scellees" in texte
    assert "[OK] Certification locale terminee ; rattrapage non demande." in texte
    assert "--plan exige le rattrapage" in texte
    assert 'if "%RC%"=="0" if not "%RC_RATT%"=="0" set "RC=%RC_RATT%"' in texte
    assert 'if "%RC%"=="0" if not "%RC_CAT%"=="0" set "RC=%RC_CAT%"' in texte
    assert "[ERREUR] Catalogue du labo non actualise" in texte
    assert actives_avant_aide[-1] == "endlocal & exit /b %RC%", "le code combine doit atteindre l'appelant"
    assert actives.index(":plan_sans_rattrapage") < actives.index(":help")


def test_un_plan_de_rattrapage_en_echec_ne_renvoie_pas_zero():
    texte = CERTIFICATEUR.read_text(encoding="utf-8")
    plan = texte.index("if defined PLAN_SEUL")
    echec = texte.index('if not "!RC_RATT!"=="0"', plan)
    succes = texte.index('endlocal & exit /b 0', echec)
    scellement = texte.index("sceller_coffre_local.py", plan)
    assert echec < succes < scellement
    assert "echo [ERREUR] Le plan de rattrapage a echoue" in texte


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("rattrapage_rc,catalogue_rc,catalogue_present,sceller_rc,expected_rc", [
    (0, 0, True, 0, 0),
    (7, 0, True, 0, 7),
    (130, 0, True, 0, 130),
    (0, 7, True, 0, 7),
    (0, 0, False, 0, 2),
    (0, 0, True, 5, 5),
    (0, 0, True, 4, 4),
])
def test_le_certificateur_propage_les_echecs_des_etapes_obligatoires(
    tmp_path, rattrapage_rc, catalogue_rc, catalogue_present, sceller_rc, expected_rc,
):
    """Exécute le vrai CMD avec des scripts Python factices confinés au répertoire temporaire."""
    shutil.copy(CERTIFICATEUR, tmp_path / CERTIFICATEUR.name)
    tools = tmp_path / "tools"
    tools.mkdir()
    for launcher in ("launcher_lifecycle.cmd", "launcher_log.cmd"):
        (tools / launcher).write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")

    stub = """import os
from pathlib import Path
name = Path(__file__).name
with Path(os.environ['FAKE_CERT_CALLS']).open('a', encoding='utf-8') as calls:
    calls.write(name + '\\n')
code = 0
if name == 'rattrapage_complet.py':
    code = int(os.environ['FAKE_RATTRAPAGE_RC'])
elif name == 'sceller_coffre_local.py':
    code = int(os.environ['FAKE_SCELLER_RC'])
elif name == 'catalogue_labo.py':
    code = int(os.environ['FAKE_CATALOGUE_RC'])
raise SystemExit(code)
"""
    scripts = (
        "rattrapage_complet.py", "sceller_coffre_local.py", "cryptohftdata_compacteur.py",
        "catalogue_labo.py", "conduire_labo_par_tranches.py",
        # 10/12/2026 : le vrai dépôt a l'outil des dérivés ; scellé sans lui, le plan est bloqué (code 35)
        "coffre_derives.py",
    )
    for script in scripts:
        if script == "catalogue_labo.py" and not catalogue_present:
            continue
        (tools / script).write_text(stub, encoding="utf-8")

    calls = tmp_path / "calls.txt"
    env = {
        **os.environ,
        "CV_NO_OPEN": "1",
        "CV_NO_PAUSE": "1",
        "FAKE_RATTRAPAGE_RC": str(rattrapage_rc),
        "FAKE_SCELLER_RC": str(sceller_rc),
        "FAKE_CATALOGUE_RC": str(catalogue_rc),
        "FAKE_CERT_CALLS": str(calls),
        "PATH": os.pathsep.join((str(Path(sys.executable).parent), str(Path(os.environ["SYSTEMROOT"]) / "System32"), os.environ.get("PATH", ""))),
    }
    result = subprocess.run(
        ["cmd", "/c", str(tmp_path / CERTIFICATEUR.name)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )

    assert result.returncode == expected_rc, result.stdout[-1600:]
    called = calls.read_text(encoding="utf-8").splitlines()
    assert called[0] == "rattrapage_complet.py"
    assert "sceller_coffre_local.py" in called
    success = (sceller_rc == 0 and rattrapage_rc == 0 and catalogue_rc == 0 and catalogue_present)
    assert success == ("[OK] Passe de rattrapage et certification locale terminee." in result.stdout)
    if sceller_rc == 5:
        assert "[INCOMPLET] Les donnees locales ont ete scellees" in result.stdout
        assert "Certification interrompue (code 5)" not in result.stdout
    elif sceller_rc == 4:
        assert "[INCOMPLET] Le coffre LOCAL presente une incoherence" in result.stdout
        assert "aucun shard non indexe n'est admis comme certifie" in result.stdout
        assert "Certification interrompue (code 4)" not in result.stdout
    elif sceller_rc == 0 and not success:
        assert "[INCOMPLET] Le scellement local a reussi" in result.stdout
        assert "Certification interrompue" not in result.stdout
    if rattrapage_rc:
        assert "[INCOMPLET]" in result.stdout
    if catalogue_rc or not catalogue_present:
        assert "[ERREUR] Catalogue du labo" in result.stdout


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
def test_sans_rattrapage_est_affiche_honnetement_et_plan_exige_le_rattrapage(tmp_path):
    shutil.copy(CERTIFICATEUR, tmp_path / CERTIFICATEUR.name)
    tools = tmp_path / "tools"
    tools.mkdir()
    for launcher in ("launcher_lifecycle.cmd", "launcher_log.cmd"):
        (tools / launcher).write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")

    stub = """import os
from pathlib import Path
name = Path(__file__).name
with Path(os.environ['FAKE_CERT_CALLS']).open('a', encoding='utf-8') as calls:
    calls.write(name + '\\n')
code = int(os.environ.get('FAKE_RATTRAPAGE_RC', '0')) if name == 'rattrapage_complet.py' else 0
raise SystemExit(code)
"""
    for name in (
        "rattrapage_complet.py", "sceller_coffre_local.py", "cryptohftdata_compacteur.py",
        "catalogue_labo.py", "conduire_labo_par_tranches.py",
        # 10/12/2026 : le vrai dépôt a l'outil des dérivés ; scellé sans lui, le plan est bloqué (code 35)
        "coffre_derives.py",
    ):
        (tools / name).write_text(stub, encoding="utf-8")

    calls = tmp_path / "calls.txt"
    env = {
        **os.environ,
        "CV_NO_OPEN": "1",
        "CV_NO_PAUSE": "1",
        "FAKE_CERT_CALLS": str(calls),
        "PATH": os.pathsep.join((
            str(Path(sys.executable).parent),
            str(Path(os.environ["SYSTEMROOT"]) / "System32"),
            os.environ.get("PATH", ""),
        )),
    }
    env.pop("RATTRAPAGE", None)
    cmd = ["cmd", "/c", str(tmp_path / CERTIFICATEUR.name)]
    skipped = subprocess.run(
        [*cmd, "--sans-rattrapage"], cwd=tmp_path, env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert skipped.returncode == 0, skipped.stdout[-1200:]
    assert "[OK] Certification locale terminee ; rattrapage non demande." in skipped.stdout
    assert "[OK] Passe de rattrapage et certification locale terminee." not in skipped.stdout
    first_calls = calls.read_text(encoding="utf-8").splitlines()
    assert "rattrapage_complet.py" not in first_calls
    assert "sceller_coffre_local.py" in first_calls

    calls.write_text("", encoding="utf-8")
    plan = subprocess.run(
        [*cmd, "--sans-rattrapage", "--plan"], cwd=tmp_path, env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert plan.returncode == 2, plan.stdout[-1200:]
    assert "[ERREUR] --plan exige le rattrapage" in plan.stdout
    assert not calls.read_text(encoding="utf-8")
    env["FAKE_RATTRAPAGE_RC"] = "7"
    calls.write_text("", encoding="utf-8")
    plan_failed = subprocess.run(
        [*cmd, "--plan"], cwd=tmp_path, env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert plan_failed.returncode == 7, plan_failed.stdout[-1200:]
    assert "[ERREUR] Le plan de rattrapage a echoue" in plan_failed.stdout
    assert calls.read_text(encoding="utf-8").splitlines() == ["rattrapage_complet.py"]


def test_rattrapage_cmd_n_est_plus_qu_un_renvoi_vers_le_certificateur():
    # 13/12/2026 — PÉRIMÉ EN PARTIE (Florent : « Il faut vraiment que ce CMD rattrape absolument toutes les données
    # qu'on a besoin pour le labo. Et on doit récupérer ces données ultra rapidement ») : par défaut, RATTRAPAGE.cmd
    # est la VOIE RAPIDE DU LABO (tests/test_rattrapage_voie_rapide.py) ; le renvoi au Certificateur entier reste pour
    # --complet, --plan, --court et --long. Ce qui ne change pas : un rattrapage lancé d'ici est TOUJOURS scellé
    # ensuite par le scelleur du Certificateur, jamais laissé non certifié.
    actives = _lignes_actives(RATTRAPAGE)
    appels = [line for line in actives if line.lower().startswith("call ") and "launcher_log.cmd" not in line]
    assert appels == ['call "%~dp0Certificateur Coffre Fort.cmd" %A_BUDGET% %A_PLAN%']
    rattrapage = next(i for i, line in enumerate(actives) if "rattrapage_complet.py" in line)
    assert any("sceller_coffre_local.py" in line for line in actives[rattrapage:]), (
        "un rattrapage lancé d'ici doit être scellé ensuite : sinon il ne serait pas certifié")
    texte = RATTRAPAGE.read_text(encoding="utf-8")
    assert "FUSIONNE LE 1/12/2026" in texte and "TEXTE D'ORIGINE, CONSERVE" in texte     # rien n'est efface


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("options, attendu", [
    # 13/12/2026 : sans option, c'est la voie rapide du labo ; l'ancien défaut (6 h puis tout) est --complet
    (["--complet"], "--rattrapage-long"),                        # 6 h : l'ancien defaut de RATTRAPAGE.cmd
    (["--court"], ""),                                           # 40 min : le defaut du Certificateur
    (["--long"], "--rattrapage-tres-long"),                      # 12 h
    (["--plan"], "--rattrapage-long --plan"),
    (["--court", "--plan"], "--plan"),
])
def test_la_correspondance_des_options_est_executee_pour_de_vrai(tmp_path, options, attendu):
    """Le VRAI RATTRAPAGE.cmd, copie a cote d'un faux Certificateur qui repete ce qu'il recoit."""
    shutil.copy(RATTRAPAGE, tmp_path / "RATTRAPAGE.cmd")
    (tmp_path / "Certificateur Coffre Fort.cmd").write_bytes(
        b"@echo off\r\necho RECU=[%*]\r\nexit /b 7\r\n")
    env = {**os.environ, "CV_NO_PAUSE": "1"}
    r = subprocess.run(["cmd", "/c", str(tmp_path / "RATTRAPAGE.cmd"), *options], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env, timeout=60, cwd=tmp_path)
    assert f"RECU=[{attendu}]" in r.stdout, r.stdout[-600:]
    assert r.returncode == 7, "le code du Certificateur doit etre rendu tel quel"
    if "--plan" in options:
        assert "[PLAN]" in r.stdout and "[OK]" not in r.stdout       # un plan n'est jamais annonce comme une certification


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("sceller_rc,lances", [(0, True), (5, True), (4, False), (1, False)])
def test_zstd_et_derives_tournent_quand_le_local_est_scelle_meme_si_seul_alinasync_est_perime(tmp_path, sceller_rc,
                                                                                               lances):
    """4/12/2026 : le passage de 14:50 a fini en code 5 (seul le reçu AlinaSync périmé, LOCAL scellé) et a SAUTÉ la
    compression zstd et le dépôt des données dérivées, qui n'acceptaient que 0. Le code 5 ne masquant plus un défaut
    d'intégrité (le 4 passe en premier), 3bis et 3ter tournent sur 0 ou 5, jamais sur 4 ni sur une panne."""
    shutil.copy(CERTIFICATEUR, tmp_path / CERTIFICATEUR.name)
    tools = tmp_path / "tools"
    tools.mkdir()
    for launcher in ("launcher_lifecycle.cmd", "launcher_log.cmd"):
        (tools / launcher).write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")
    stub = """import os
from pathlib import Path
name = Path(__file__).name
with Path(os.environ['FAKE_CERT_CALLS']).open('a', encoding='utf-8') as calls:
    calls.write(name + '\\n')
raise SystemExit(int(os.environ['FAKE_SCELLER_RC']) if name == 'sceller_coffre_local.py' else 0)
"""
    for script in ("rattrapage_complet.py", "sceller_coffre_local.py", "cryptohftdata_compacteur.py", "coffre_zstd.py",
                   "coffre_derives.py", "catalogue_labo.py", "conduire_labo_par_tranches.py"):
        (tools / script).write_text(stub, encoding="utf-8")
    calls = tmp_path / "calls.txt"
    env = {**os.environ, "CV_NO_OPEN": "1", "CV_SANS_PUBLICATION": "1", "FAKE_CERT_CALLS": str(calls),
           "FAKE_SCELLER_RC": str(sceller_rc),
           "PATH": os.pathsep.join((str(Path(sys.executable).parent), str(Path(os.environ["SYSTEMROOT"]) / "System32"),
                                    os.environ.get("PATH", "")))}
    r = subprocess.run(["cmd", "/c", str(tmp_path / CERTIFICATEUR.name)], cwd=tmp_path, env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=60)
    vus = calls.read_text(encoding="utf-8").splitlines()
    assert ("coffre_zstd.py" in vus) is lances and ("coffre_derives.py" in vus) is lances, r.stdout[-1200:]
    assert r.returncode == sceller_rc, "le code du scellement reste celui rendu à l'appelant"
