"""Le garde memoire est branche au lanceur du labo (1/12/2026).

Le 1/12, ``LANCER_LAB_QUANT_COPY_VAULT.cmd once`` a fait tomber la memoire libre de la machine a 0,0 Go a cote des
collecteurs. Le lanceur demarre maintenant un garde qui surveille SA fenetre, et affiche a la fin ce que le garde a
arrete. Deux tests executent pour de vrai le fichier d'aide dans un dossier temporaire.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

RACINE = Path(__file__).resolve().parents[1]
LANCEUR = RACINE / "LANCER_LAB_QUANT_COPY_VAULT.cmd"
AIDE = RACINE / "tools" / "garde_memoire_labo.cmd"
APPEL = 'call "%~dp0tools\\garde_memoire_labo.cmd" "%ALINA_LAB_GARDE_MARQUEUR%"'
RAPPORT = 'if defined ALINA_LAB_GARDE_MARQUEUR call "%~dp0tools\\garde_memoire_labo.cmd" rapport "%ALINA_LAB_GARDE_MARQUEUR%"'


def _actives(chemin: Path) -> list[str]:
    return [x.strip() for x in chemin.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.strip().lower().startswith("rem")]


def test_le_lanceur_demarre_le_garde_avant_toute_etape_du_labo():
    actives = _actives(LANCEUR)
    assert actives.count(APPEL) == 1
    garde = actives.index(APPEL)
    python_resolu = next(i for i, x in enumerate(actives) if x.startswith("if not defined ALINA_LAB_PYTHON ("))
    premiere_etape = next(i for i, x in enumerate(actives) if x.startswith('if /I "%ALINA_LAB_MODE%"=="tests"'))
    assert python_resolu < garde < premiere_etape, "le garde demarre apres Python et avant la premiere etape"
    marqueur = next(i for i, x in enumerate(actives) if x.startswith('set "ALINA_LAB_GARDE_MARQUEUR=%TEMP%'))
    assert marqueur < garde


def test_le_lanceur_affiche_a_la_fin_ce_que_le_garde_a_arrete():
    actives = _actives(LANCEUR)
    assert actives.count(RAPPORT) == 1
    fin = actives.index(":done")
    verdict = next(i for i, x in enumerate(actives) if i > fin and x.startswith("echo [NO_GO]"))    # le message FINAL
    assert fin < actives.index(RAPPORT) < verdict, "l'explication precede le code de sortie affiche"


def test_le_garde_part_en_fond_sans_fenetre_et_sans_retenir_la_sortie():
    lancement = [x for x in _actives(AIDE) if x.lower().startswith("start ")]
    assert len(lancement) == 1
    assert lancement[0].startswith('start "" /B ') and "--parent" in lancement[0] and '--marqueur "%~1"' in lancement[0]
    assert lancement[0].endswith(">nul 2>&1"), "sinon le garde retient le tuyau du lanceur (blocage de 60 min du 20/11)"
    brut = AIDE.read_bytes()
    assert brut.count(b"\n") == brut.count(b"\r\n") > 10, "fichier de commandes Windows : fins de ligne CRLF"


def _arbre(tmp_path: Path) -> Path:
    (tmp_path / "tools").mkdir()
    shutil.copy(AIDE, tmp_path / "tools" / "garde_memoire_labo.cmd")
    shutil.copy(RACINE / "tools" / "garde_memoire_labo.py", tmp_path / "tools" / "garde_memoire_labo.py")
    return tmp_path


@pytest.mark.skipif(os.name != "nt", reason="fichier de commandes Windows")
def test_le_rapport_affiche_le_message_puis_l_efface(tmp_path):
    racine = _arbre(tmp_path)
    marqueur = racine / "marqueur.txt"
    marqueur.write_text("[MEMOIRE] Le labo a ete arrete pour proteger les collecteurs\n", encoding="utf-8")
    aide = str(racine / "tools" / "garde_memoire_labo.cmd")
    r = subprocess.run(["cmd", "/c", aide, "rapport", str(marqueur)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, timeout=60)
    assert r.returncode == 0 and "[MEMOIRE] Le labo a ete arrete" in r.stdout and not marqueur.exists()
    rien = subprocess.run(["cmd", "/c", aide, "rapport", str(marqueur)], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, timeout=60)
    assert rien.returncode == 0 and rien.stdout.strip() == ""            # rien a dire : rien n'est affiche


@pytest.mark.skipif(os.name != "nt", reason="fichier de commandes Windows")
def test_le_garde_surveille_pour_de_vrai_la_fenetre_qui_l_appelle_et_s_arrete_avec_elle(tmp_path):
    racine = _arbre(tmp_path)
    lanceur = racine / "FAUX_LANCEUR.cmd"
    lanceur.write_bytes(b'@echo off\r\ncall "%~dp0tools\\garde_memoire_labo.cmd" "%~dp0marqueur.txt"\r\n'
                        b"ping -n 4 127.0.0.1 >nul\r\necho FIN DU FAUX LANCEUR\r\nexit /b 0\r\n")
    env = {k: v for k, v in os.environ.items() if k != "ALINA_LAB_PY_ARGS"}
    env["ALINA_LAB_PYTHON"] = sys.executable
    debut = time.time()
    proc = subprocess.Popen(["cmd", "/c", str(lanceur)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=env, cwd=racine)
    sortie, _ = proc.communicate(timeout=90)
    assert proc.returncode == 0 and b"FIN DU FAUX LANCEUR" in sortie
    assert time.time() - debut < 60, "le garde ne doit pas retenir la sortie du lanceur"
    journal = racine / "runtime" / "reports" / "copy_vault_quant_lab" / "GARDE_MEMOIRE_LABO.ndjson"
    limite = time.time() + 15
    while not journal.is_file() and time.time() < limite:
        time.sleep(0.2)
    demarrage = json.loads(journal.read_text(encoding="utf-8").splitlines()[0])
    assert demarrage["raison"] == "DEMARRAGE" and demarrage["fenetre"] == proc.pid, "le garde surveille LA fenetre du lanceur"
    while psutil.pid_exists(demarrage["garde"]) and time.time() < limite:
        time.sleep(0.2)
    assert not psutil.pid_exists(demarrage["garde"]), "le garde s'arrete quand la fenetre du lanceur se ferme"
    assert not (racine / "marqueur.txt").exists()                        # memoire suffisante : aucun message
