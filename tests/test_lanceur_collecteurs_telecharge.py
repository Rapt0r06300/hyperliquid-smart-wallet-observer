"""13/12/2026 (Florent) : « je ne veux plus qu'on collecte manuellement », « quand on va ouvrir lancer collecteur,
ça va télécharger », puis à 23:4x : « Lancer collecteurs cmd lancera les téléchargements ». Double-cliquer
LANCER_COLLECTEURS_COPY_VAULT.cmd TÉLÉCHARGE donc (TELECHARGER_DONNEES.cmd), et la fenêtre reste ouverte comme la
collecte : un nouveau passage toutes les 6 h (30 min si un autre téléchargement tient déjà le verrou), jusqu'à ce
qu'on la ferme. La collecte en direct ne démarre qu'avec --direct (ou une option propre à la collecte : --once,
--duration, --copyvault-seul) ; --stop, --arreter, --status et --help gardent leur sens.

Le lanceur est exécuté pour de vrai (cmd.exe, comme un double-clic) dans un dossier temporaire où
TELECHARGER_DONNEES.cmd est un faux qui note ses arguments : rien de réel n'est téléchargé ni collecté.
``CV_TOURS_MAX`` borne le nombre de passages (sans lui, la fenêtre relance jusqu'à sa fermeture).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
LANCEUR = RACINE / "LANCER_COLLECTEURS_COPY_VAULT.cmd"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="lanceur Windows")

#: note ses arguments ET si la pause finale est coupée (sinon la fenêtre attendrait une touche entre deux passages)
FAUX = (b"@echo off\r\n"
        b"echo FAUX-TELECHARGEMENT [%CV_NO_PAUSE%] %*>> \"%~dp0appel.txt\"\r\n"
        b"if defined FAUX_CODE exit /b %FAUX_CODE%\r\n"
        b"exit /b 7\r\n")


def _executer(tmp_path: Path, *args: str, **env: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    shutil.copyfile(LANCEUR, tmp_path / LANCEUR.name)
    (tmp_path / "TELECHARGER_DONNEES.cmd").write_bytes(FAUX)
    environnement = {**os.environ, "CV_TOURS_MAX": "1", **env}
    r = subprocess.run(["cmd.exe", "/d", "/c", str(tmp_path / LANCEUR.name), *args], cwd=tmp_path,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=120, env=environnement)
    appel = tmp_path / "appel.txt"
    lignes = [x.strip() for x in appel.read_text(encoding="utf-8", errors="replace").splitlines()] \
        if appel.is_file() else []
    return r, lignes


def test_un_double_clic_telecharge_et_rend_le_code_du_telechargement(tmp_path):
    r, lignes = _executer(tmp_path)
    assert lignes == ["FAUX-TELECHARGEMENT [1]"], r.stdout.decode("utf-8", "replace")[-2000:]
    assert r.returncode == 7
    assert not (tmp_path / "runtime").exists()          # rien de la collecte n'a démarré (ni bail, ni journal)


def test_les_options_du_telechargeur_lui_sont_passees(tmp_path):
    r, lignes = _executer(tmp_path, "--jobs", "sqd", "positions")
    assert lignes == ["FAUX-TELECHARGEMENT [1] --jobs sqd positions"]


def test_la_fenetre_relance_les_telechargements_tant_qu_elle_est_ouverte(tmp_path):
    r, lignes = _executer(tmp_path, CV_TOURS_MAX="3", CV_PAUSE_S="1")
    assert lignes == ["FAUX-TELECHARGEMENT [1]"] * 3
    sortie = r.stdout.decode("cp850", "replace")
    assert sortie.count("Prochain telechargement a ") == 2          # l'écran dit quand, jamais figé sans raison
    assert "Fermez-la pour arreter" in sortie


def test_un_telechargement_deja_en_cours_est_retente_plus_tot(tmp_path):
    debut = time.monotonic()
    # attente normale de 90 s seulement (< délai de 120 s du test) : si la règle régresse, le test échoue sans laisser
    # de veille PowerShell orpheline (vu le 13/12 avec 3 600 s : la console tuée, sa veille survivait une heure)
    r, lignes = _executer(tmp_path, CV_TOURS_MAX="2", CV_PAUSE_S="90", CV_PAUSE_OCCUPE_S="1", FAUX_CODE="2")
    assert lignes == ["FAUX-TELECHARGEMENT [1]"] * 2 and r.returncode == 2
    assert time.monotonic() - debut < 45                            # 1 s d'attente, pas celle du passage normal


def test_par_defaut_un_passage_toutes_les_6_h_et_30_min_si_deja_en_cours():
    texte = LANCEUR.read_bytes().decode("utf-8")
    tete = texte[:texte.index("launcher_lifecycle.cmd")]
    assert 'if not defined CV_PAUSE_S set "CV_PAUSE_S=21600"' in tete
    assert 'if not defined CV_PAUSE_OCCUPE_S set "CV_PAUSE_OCCUPE_S=1800"' in tete


@pytest.mark.parametrize("option", ["--direct", "--once", "--duration", "--copyvault-seul", "--stop", "--arreter",
                                    "--status", "--help", "-h"])
def test_les_options_de_la_collecte_ne_telechargent_pas(option):
    # texte du lanceur : chaque option de la collecte (et --direct) renvoie vers l'ancien chemin, AVANT tout appel
    texte = LANCEUR.read_bytes().decode("utf-8")
    tete = texte[:texte.index("launcher_lifecycle.cmd")]
    assert f'if /I "%~1"=="{option}" set "CV_DIRECT=1"' in tete
    assert 'call "%~dp0TELECHARGER_DONNEES.cmd" %*' in tete


def test_direct_est_retire_avant_les_options_de_la_collecte():
    texte = LANCEUR.read_bytes().decode("utf-8")
    assert texte.index('if /I "%~1"=="--direct" shift') < texte.index("launcher_lifecycle.cmd")
    aide = texte[texte.index(":help\r\n"):]
    assert "--direct" in aide and "TELECHARGER_DONNEES.cmd" in aide


@pytest.mark.parametrize("option", ["--status", "--help"])
def test_une_option_de_la_collecte_ne_lance_aucun_telechargement(tmp_path, option):
    r, lignes = _executer(tmp_path, option, HYPERSMART_PUSH_NO_PAUSE="1")
    assert lignes == []
