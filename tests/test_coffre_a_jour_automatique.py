"""Coffre toujours à jour sans gêner le PC (Florent, 12/12/2026) : tools/coffre_a_jour_automatique.py."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import psutil
import pytest

from tools import coffre_a_jour_automatique as A

CMD = "Certificateur Coffre Fort.cmd"
#: le faux porte un AUTRE nom : un gardien réel (qui abaisse toute console « Certificateur Coffre Fort.cmd ») ne doit
#: pas pouvoir rendre ce test vert à la place de l'outil (vu le 12/12 : un mutant sans drapeau ni gardien passait).
FAUX = "Faux lanceur de test.cmd"


def test_un_passage_du_certificateur_en_cours_est_reconnu():
    assert A.certificateur_en_cours([("cmd.exe", rf'C:\Windows\system32\cmd.exe /c "C:\x y\{CMD}"')])
    assert A.certificateur_en_cours([("python.exe", r"python.exe -u C:\x\tools\rattrapage_complet.py --root .")])
    assert A.certificateur_en_cours([("python.exe", r"python.exe C:\x\tools\sceller_coffre_local.py --tout")])
    # un éditeur ouvert sur le fichier, la fenêtre de suivi ou un autre outil ne comptent pas
    assert not A.certificateur_en_cours([("notepad.exe", rf'notepad.exe "C:\x\{CMD}"')])
    assert not A.certificateur_en_cours([("cmd.exe", r'cmd /c ""C:\x\SUIVI_COFFRE.cmd" --suivre-le-passage"')])
    assert not A.certificateur_en_cours([("python.exe", r"python.exe tools\collecter_native_venues.py")])
    assert not A.certificateur_en_cours([])


def test_decision_jamais_deux_passages_et_la_memoire_d_abord_au_labo():
    assert A.decider(en_cours=True, memoire_disponible_o=30 << 30) == (False, "DEJA_EN_COURS")
    assert A.decider(en_cours=False, memoire_disponible_o=A.SEUIL_MEMOIRE_O - 1) == (False, "MEMOIRE_INSUFFISANTE")
    assert A.decider(en_cours=False, memoire_disponible_o=A.SEUIL_MEMOIRE_O) == (True, "LANCE")


def test_environnement_sans_fenetre_sans_publication_sans_pause():
    env = A.environnement({"PATH": "x", "CV_SANS_PUBLICATION": "0"})
    assert env["PATH"] == "x"
    assert env["CV_NO_OPEN"] == "1" and env["CV_NO_PAUSE"] == "1" and env["CV_SANS_PUBLICATION"] == "1"
    assert env["CV_AUTOMATIQUE"] == "1"


def test_xml_de_la_tache_planifiee():
    texte = A.xml_tache(pythonw=Path(r"C:\a b\pythonw.exe"), script=Path(r"C:\a b\tools\outil.py"),
                        racine=Path(r"C:\a b"), heures=6, debut="2026-12-12T18:30:00")
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    racine = ET.fromstring(texte.split("?>", 1)[1])
    assert racine.find(".//t:Repetition/t:Interval", ns).text == "PT6H"
    assert racine.find(".//t:StartBoundary", ns).text == "2026-12-12T18:30:00"
    assert racine.find(".//t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
    assert racine.find(".//t:LogonType", ns).text == "InteractiveToken"
    assert racine.find(".//t:ExecutionTimeLimit", ns).text == "PT0S"
    assert racine.find(".//t:DisallowStartIfOnBatteries", ns).text == "false"
    assert racine.find(".//t:Exec/t:Command", ns).text == r"C:\a b\pythonw.exe"
    assert racine.find(".//t:Exec/t:Arguments", ns).text == r'"C:\a b\tools\outil.py" --root "C:\a b"'


def test_rendre_discret_abaisse_processeur_disque_et_memoire(tmp_path):
    enfant = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        p = psutil.Process(enfant.pid)
        p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        bilan = A.rendre_discret([p], fils_deja=set())
        assert p.nice() == psutil.IDLE_PRIORITY_CLASS
        assert p.ionice() == psutil.IOPRIO_VERYLOW
        assert bilan["fils"] >= 1 and bilan["refus"] == 0
    finally:
        enfant.kill()
        enfant.wait(10)


def _faux_certificateur(racine: Path, sortie: Path, code: int) -> None:
    racine.mkdir(parents=True)
    (racine / FAUX).write_text(
        "@echo off\r\n"
        f'"{sys.executable}" -c "import os,sys,time,psutil; time.sleep(1.5); '
        "open(sys.argv[1],'w').write(str(int(psutil.Process().nice()))+'|'+str(int(psutil.Process().ionice()))+'|'"
        "+os.environ.get('CV_NO_OPEN','')+os.environ.get('CV_NO_PAUSE','')+os.environ.get('CV_SANS_PUBLICATION',''))\" "
        f'"{sortie}"\r\n'
        f"exit /b {code}\r\n",
        encoding="ascii",
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows seulement")
def test_un_passage_est_lance_discret_et_son_etat_ecrit(tmp_path):
    racine = tmp_path / "dossier avec espace"
    sortie = tmp_path / "vu_par_le_certificateur.txt"
    _faux_certificateur(racine, sortie, code=3)
    moi = psutil.Process()
    avant = moi.nice()
    moi.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)          # sans le drapeau, l'enfant hériterait de « sous la normale »
    try:
        # gardien espacé (30 s) : l'enfant né APRÈS le premier passage du gardien doit hériter de la classe IDLE
        # de sa console (drapeau à la création + console abaissée au premier passage) ; sans les deux : échec.
        etat = A.passage(racine, processus=[], memoire_disponible_o=A.SEUIL_MEMOIRE_O, pas_s=30, nom_lanceur=FAUX)
    finally:
        moi.nice(avant)
    assert etat["dernier_passage"]["code"] == 3
    assert etat["dernier_passage"]["fin_ms"] >= etat["dernier_passage"]["debut_ms"]
    nice, ionice, drapeaux = sortie.read_text(encoding="ascii").split("|")
    assert int(nice) == int(psutil.IDLE_PRIORITY_CLASS)
    assert int(ionice) == int(psutil.IOPRIO_VERYLOW)          # disque très bas : posé par le gardien sur la console
    assert drapeaux == "111"
    lu = json.loads((racine / A.ETAT).read_text(encoding="utf-8"))
    assert lu["derniere_decision"]["raison"] == "LANCE" and lu["dernier_passage"]["code"] == 3
    assert Path(lu["dernier_passage"]["journal"]).is_file()


def test_rien_n_est_lance_si_un_passage_tourne_deja(tmp_path):
    racine = tmp_path / "r"
    sortie = tmp_path / "jamais.txt"
    _faux_certificateur(racine, sortie, code=0)
    deja = [("cmd.exe", f'cmd.exe /c "{racine / CMD}"')]
    debut = time.time()
    etat = A.passage(racine, processus=deja, memoire_disponible_o=A.SEUIL_MEMOIRE_O * 4, pas_s=0.2, nom_lanceur=FAUX)
    assert time.time() - debut < 5
    assert etat["derniere_decision"]["raison"] == "DEJA_EN_COURS"
    assert "dernier_passage" not in etat
    assert not sortie.exists()


def test_un_saut_n_efface_pas_le_dernier_passage(tmp_path):
    racine = tmp_path / "r"
    racine.mkdir()
    chemin = racine / A.ETAT
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps({"dernier_passage": {"code": 0, "fin_ms": 1}}), encoding="utf-8")
    etat = A.passage(racine, processus=[], memoire_disponible_o=0)
    assert etat["derniere_decision"]["raison"] == "MEMOIRE_INSUFFISANTE"
    assert etat["dernier_passage"] == {"code": 0, "fin_ms": 1}


# --- 13/12/2026 : RATTRAPAGE.cmd, voie rapide du labo, rattrape et scelle lui-même ---------------------------------
def test_la_voie_rapide_de_rattrapage_compte_comme_un_passage_en_cours():
    """La tâche de 6 h ne lance pas un Certificateur entier à côté d'un RATTRAPAGE.cmd qui tourne (mémoire, disque)."""
    assert A.certificateur_en_cours([("cmd.exe", r'C:\Windows\system32\cmd.exe /c ""C:\x y\RATTRAPAGE.cmd" "')])
    assert not A.certificateur_en_cours([("notepad.exe", r'notepad.exe "C:\x\RATTRAPAGE.cmd"')])


def test_en_cours_dit_le_passage_qui_tourne_et_rend_3_sans_se_compter_lui_meme(monkeypatch, capsys):
    exclus: list[set[int]] = []

    def faux(exclure=()):
        exclus.append(set(exclure))
        return [("python.exe", r"python.exe C:\x\tools\sceller_coffre_local.py --root ."),
                ("python.exe", r"python.exe tools\collecter_native_venues.py")]

    monkeypatch.setattr(A, "_processus_du_systeme", faux)
    assert A.main(["--en-cours"]) == A.CODE_DEJA_EN_COURS == 3
    sortie = capsys.readouterr().out
    assert "[DEJA EN COURS]" in sortie and "sceller_coffre_local.py" in sortie and "collecter_native" not in sortie
    assert os.getppid() in exclus[0], "la console qui lance le contrôle (RATTRAPAGE.cmd lui-même) ne compte pas"
    monkeypatch.setattr(A, "_processus_du_systeme", lambda exclure=(): [])
    assert A.main(["--en-cours"]) == 0
    assert "[LIBRE]" in capsys.readouterr().out


def test_les_processus_exclus_ne_sont_pas_listes():
    marque = "marque_du_test_13_12_voie_rapide"
    enfant = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep(60)  # {marque}"])
    try:
        time.sleep(0.5)
        assert any(marque in ligne for _, ligne in A._processus_du_systeme())
        assert not any(marque in ligne for _, ligne in A._processus_du_systeme(exclure={enfant.pid}))
    finally:
        enfant.kill()
        enfant.wait(timeout=30)
