"""TÉLÉCHARGEMENTS TOUJOURS À JOUR (13/12/2026) : TELECHARGER_DONNEES.cmd lancé seul, discret, à son propre rythme.

Florent : « je ne veux plus qu'on collecte manuellement… couvrir 100 % des données nécessaires au labo en les
téléchargeant ». La photo des positions par l'API (une par jour UTC) n'ancre la reconstruction que si quelqu'un lance
les téléchargements chaque jour : ce lancement ne doit plus dépendre d'un double-clic.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import psutil
import pytest

from tools import coffre_a_jour_automatique as A
from tools import telechargements_a_jour_automatique as T

#: autre nom que le vrai lanceur : rien d'autre sur le PC ne peut rendre ces tests verts à la place de l'outil
FAUX = "Faux telechargeur de test.cmd"
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def _faux_telechargeur(racine: Path, sortie: Path, code: int) -> None:
    racine.mkdir(parents=True)
    (racine / FAUX).write_text(
        "@echo off\r\n"
        f'"{sys.executable}" -c "import os,sys,time,psutil; time.sleep(1.5); '
        "open(sys.argv[1],'w').write(str(int(psutil.Process().nice()))+'|'+os.environ.get('CV_NO_PAUSE',''))\" "
        f'"{sortie}"\r\n'
        f"exit /b {code}\r\n",
        encoding="ascii",
    )


def test_le_lanceur_est_telecharger_donnees_avec_son_propre_etat_et_sa_propre_tache():
    assert T.LANCEUR == "TELECHARGER_DONNEES.cmd"
    assert T.ETAT != A.ETAT and T.JOURNAUX != A.JOURNAUX and T.NOM_TACHE != A.NOM_TACHE
    assert T.NOM_TACHE == r"\Alina\Telechargements a jour"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows seulement")
def test_un_lancement_discret_sans_pause_ecrit_son_etat_sans_toucher_celui_du_coffre(tmp_path):
    racine = tmp_path / "dossier avec espace"
    sortie = tmp_path / "vu_par_le_telechargeur.txt"
    _faux_telechargeur(racine, sortie, code=2)
    etat = T.passage(racine, processus=[], memoire_disponible_o=A.SEUIL_MEMOIRE_O, pas_s=30, nom_lanceur=FAUX)
    assert etat["derniere_decision"]["raison"] == "LANCE"
    assert etat["dernier_passage"]["code"] == 2                    # « déjà en cours » : rendu tel quel, jamais caché
    nice, sans_pause = sortie.read_text(encoding="ascii").split("|")
    assert int(nice) == int(psutil.IDLE_PRIORITY_CLASS) and sans_pause == "1"   # une pause bloquerait sans fenêtre
    lu = json.loads((racine / T.ETAT).read_text(encoding="utf-8"))
    assert lu["schema"] == T.SCHEMA and lu["dernier_passage"]["code"] == 2
    journal = Path(lu["dernier_passage"]["journal"])
    assert journal.is_file() and journal.parent == racine / T.JOURNAUX
    assert not (racine / A.ETAT).exists() and not (racine / A.JOURNAUX).exists()


def test_un_passage_du_certificateur_n_empeche_pas_de_telecharger(tmp_path, monkeypatch):
    """Le .cmd reporte lui-même l'admission au coffre quand un passage tourne (étape 2/3) : télécharger reste utile."""
    lances: list[str] = []
    monkeypatch.setattr(A, "lancer_et_garder", lambda racine, **k: lances.append(k["nom_lanceur"]) or {"code": 0})
    certificateur = [("cmd.exe", r'cmd.exe /c "C:\p\Certificateur Coffre Fort.cmd"'),
                     ("python.exe", r"python.exe C:\p\tools\sceller_coffre_local.py --tout")]
    etat = T.passage(tmp_path, processus=certificateur, memoire_disponible_o=A.SEUIL_MEMOIRE_O * 2)
    assert etat["derniere_decision"]["raison"] == "LANCE" and lances == [T.LANCEUR]


def test_memoire_insuffisante_reporte_et_garde_le_dernier_lancement(tmp_path):
    chemin = tmp_path / T.ETAT
    chemin.parent.mkdir(parents=True)
    chemin.write_text(json.dumps({"dernier_passage": {"code": 0, "fin_ms": 1}}), encoding="utf-8")
    etat = T.passage(tmp_path, processus=[], memoire_disponible_o=0)
    assert etat["derniere_decision"]["raison"] == "MEMOIRE_INSUFFISANTE"
    assert etat["dernier_passage"] == {"code": 0, "fin_ms": 1}
    assert not (tmp_path / A.ETAT).exists()


def test_creneaux_decales_de_3_h_sur_ceux_du_certificateur():
    """Certificateur : 00:30, 06:30, 12:30, 18:30. Téléchargements : 03:30, 09:30, 15:30, 21:30 : chaque passage du
    Certificateur trouve des jours neufs à admettre, et les deux ne démarrent jamais ensemble."""
    soir = dt.datetime(2026, 12, 13, 23, 40)
    assert T.prochain_creneau(6, maintenant=soir) == "2026-12-14T03:30:00"
    assert T.prochain_creneau(6, maintenant=dt.datetime(2026, 12, 14, 9, 25)) == "2026-12-14T15:30:00"
    assert A._prochain_creneau(6, maintenant=soir) == "2026-12-14T00:30:00"      # le coffre ne bouge pas


def test_xml_de_la_tache_des_telechargements():
    texte = T.xml_tache(pythonw=Path(r"C:\a b\pythonw.exe"), script=Path(r"C:\a b\tools\outil.py"),
                        racine=Path(r"C:\a b"), heures=6, debut="2026-12-14T03:30:00")
    racine = ET.fromstring(texte.split("?>", 1)[1])
    assert racine.find(".//t:Repetition/t:Interval", NS).text == "PT6H"
    assert racine.find(".//t:StartBoundary", NS).text == "2026-12-14T03:30:00"
    assert racine.find(".//t:MultipleInstancesPolicy", NS).text == "IgnoreNew"
    assert racine.find(".//t:Exec/t:Arguments", NS).text == r'"C:\a b\tools\outil.py" --root "C:\a b"'
    description = racine.find(".//t:Description", NS).text
    assert "TELECHARGER_DONNEES" in description and "Certificateur" not in description.split(":")[0]


def test_installer_cree_sa_propre_tache_jamais_celle_du_coffre(tmp_path, monkeypatch):
    vus: list[list[str]] = []

    def faux_run(args, **_k):
        vus.append(list(args))
        xml = Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16")
        assert "telechargements_a_jour_automatique.py" in xml
        return subprocess.CompletedProcess(args, 0, "OK", "")

    monkeypatch.setattr(A.subprocess, "run", faux_run)
    assert T.installer(tmp_path, heures=6) == 0
    assert vus and vus[0][:4] == ["schtasks", "/Create", "/TN", T.NOM_TACHE]
