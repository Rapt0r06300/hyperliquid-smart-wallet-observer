"""Fusion du 1/12/2026 : le rattrapage vit dans le Certificateur, dans le bon ordre ; RATTRAPAGE.cmd n'est qu'un renvoi.

Demande de Florent : « le fusionner, mettre rattrapage dans certificateur », « tout doit se faire intelligemment dans le
bon ordre ». Avant, un rattrapage lance seul laissait ses donnees non certifiees : le coffre, donc le labo, restait
sans donnees fraiches (le 1/12, les bougies du coffre s'arretaient au 28/11).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
CERTIFICATEUR = RACINE / "Certificateur Coffre Fort.cmd"
RATTRAPAGE = RACINE / "RATTRAPAGE.cmd"


def _lignes_actives(chemin: Path) -> list[str]:
    """Lignes executees (ni vides, ni ``rem``) : un commentaire ne lance rien."""
    return [l.strip() for l in chemin.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.strip().lower().startswith("rem")]


def test_le_certificateur_enchaine_les_cinq_etapes_dans_le_bon_ordre():
    actives = _lignes_actives(CERTIFICATEUR)
    outils = ["rattrapage_complet.py", "sceller_coffre_local.py", "cryptohftdata_compacteur.py", "catalogue_labo.py",
              "conduire_labo_par_tranches.py"]
    rangs = []
    for outil in outils:
        appels = [i for i, l in enumerate(actives) if outil in l and l.startswith('"%CV_PYTHON%"')]
        assert len(appels) == 1, f"{outil} doit etre lance exactement une fois : {appels}"
        rangs.append(appels[0])
    assert rangs == sorted(rangs), f"ordre des etapes : {dict(zip(outils, rangs))}"
    etapes = [l for l in actives if l.startswith("echo === ETAPE ")]
    assert [e.split("ETAPE ")[1][:3] for e in etapes] == ["1/5", "2/5", "3/5", "4/5", "5/5"]


def test_le_rattrapage_ne_scelle_pas_lui_meme_et_s_arrete_proprement():
    texte = CERTIFICATEUR.read_text(encoding="utf-8")
    ligne = next(l for l in _lignes_actives(CERTIFICATEUR)
                 if "rattrapage_complet.py" in l and l.startswith('"%CV_PYTHON%"'))
    assert "--sans-scellement" in ligne and "--appel-par-certificateur" in ligne and "%RATTRAPAGE_BUDGET%" in ligne
    # un Ctrl+C pendant l'etape 1 est explique (ce n'est pas une panne) et n'est jamais pris pour un succes muet
    assert 'if "!RC_RATT!"=="130" (' in texte and "AUCUNE DONNEE PERDUE" in texte
    assert 'else if "!RC_RATT!"=="3" (' in texte, "un rattrapage deja en cours doit etre dit"
    # les trois budgets : 40 min par defaut, 6 h, 12 h (l'ancien « --long » de RATTRAPAGE.cmd)
    assert 'set "RATTRAPAGE_BUDGET=2400"' in texte
    assert '"--rattrapage-long" set "RATTRAPAGE_BUDGET=21600"' in texte
    assert '"--rattrapage-tres-long" set "RATTRAPAGE_BUDGET=43200"' in texte


def test_le_plan_seul_s_arrete_avant_tout_scellement():
    actives = _lignes_actives(CERTIFICATEUR)
    plan = next(i for i, l in enumerate(actives) if l.startswith("if defined PLAN_SEUL"))
    sortie = next(i for i in range(plan, len(actives)) if "exit /b 0" in actives[i])
    scellement = next(i for i, l in enumerate(actives) if "sceller_coffre_local.py" in l)
    assert plan < sortie < scellement, "--plan doit sortir AVANT de sceller quoi que ce soit"


def test_rattrapage_cmd_n_est_plus_qu_un_renvoi_vers_le_certificateur():
    actives = _lignes_actives(RATTRAPAGE)
    appels = [l for l in actives if l.lower().startswith("call ")]
    assert appels == ['call "%~dp0Certificateur Coffre Fort.cmd" %A_BUDGET% %A_PLAN%']
    assert not [l for l in actives if "rattrapage_complet.py" in l or "python" in l.lower()], (
        "le rattrapage ne doit plus etre lance d'ici : il ne serait pas certifie")
    texte = RATTRAPAGE.read_text(encoding="utf-8")
    assert "FUSIONNE LE 1/12/2026" in texte and "TEXTE D'ORIGINE, CONSERVE" in texte     # rien n'est efface


@pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")
@pytest.mark.parametrize("options, attendu", [
    ([], "--rattrapage-long"),                                   # 6 h : l'ancien defaut de RATTRAPAGE.cmd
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
