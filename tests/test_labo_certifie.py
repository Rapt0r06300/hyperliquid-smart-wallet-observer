"""Le LABO certifie (Florent, 16/12/2026 vers 02:00 : « Finalement le labo doit certifier aussi le labo doit tout faire
sauf être le moteur », « Il doit être entièrement autonome »). Retiré par Codex le 16/12 à 07:34 sur l'ancienne règle du
2/12 (« je lance le certificateur moi-même ») ; remis le 16/12 à 13:3x, Florent : « Je sais pas comme tu veux »."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tools import coffre_a_jour_automatique as A

GO = 1 << 30


class Popen:
    def __init__(self):
        self.appels = []

    def __call__(self, args, **options):
        self.appels.append((args, options))


def _demander(racine, popen, t, *, processus=(), memoire=16 * GO, poussee=False):
    return A.certifier_si_du(racine, popen=popen, maintenant=t, processus=lambda: list(processus),
                             memoire_disponible_o=memoire, poussee=lambda: poussee)


def test_le_lanceur_optin_respecte_son_delai_de_six_heures(tmp_path):
    popen, t = Popen(), 1_797_350_000.0
    assert _demander(tmp_path, popen, t) is True
    args, options = popen.appels[0]
    assert args[0] == sys.executable
    assert any(str(x).replace("\\", "/").endswith("tools/coffre_a_jour_automatique.py") for x in args)
    assert args[args.index("--root") + 1] == str(tmp_path)
    # aucune option : le MÊME passage complet que la tâche planifiée (ni --etat, ni --en-cours, ni --installer)
    assert not any(str(x).startswith("--") and x != "--root" for x in args[args.index("-I") + 2:])
    assert options["cwd"] == str(tmp_path) and options["stdin"] is not None
    import subprocess

    assert options["creationflags"] & getattr(subprocess, "CREATE_NO_WINDOW", 0) == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()
    assert _demander(tmp_path, popen, t + 5 * 3600) is False
    assert _demander(tmp_path, popen, t + 6 * 3600 + 1) is True
    assert len(popen.appels) == 2


@pytest.mark.parametrize("processus", [
    ("cmd.exe", r'C:\Windows\system32\cmd.exe /d /s /c ""C:\x y\Certificateur Coffre Fort.cmd""'),
    ("cmd.exe", r'cmd.exe /c ""C:\x y\RATTRAPAGE.cmd""'),
    ("python.exe", r"python.exe C:\x\tools\sceller_coffre_local.py --root . --tout"),
    ("python.exe", r"python.exe -u C:\x\tools\rattrapage_complet.py --root ."),
    # le gardien d'un passage déjà demandé (par le labo ou par l'ancienne tâche planifiée) : pas un second
    ("pythonw.exe", r'pythonw.exe "C:\x y\tools\coffre_a_jour_automatique.py" --root "C:\x y"'),
    ("python.exe", r"python.exe -X utf8 -I C:\x\tools\coffre_a_jour_automatique.py --root C:\x"),
])
def test_jamais_deux_passages(tmp_path, processus):
    popen = Popen()
    assert _demander(tmp_path, popen, 1_797_350_000.0, processus=[processus]) is False
    assert popen.appels == [] and not (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()


def test_le_certificateur_attend_la_lecture_directe_des_telechargements(tmp_path):
    popen = Popen()
    lecteur = ("python.exe", r'python.exe "C:\\Projet invest\\tools\\labo_deux_phases.py" --phase 1 --telechargements')
    assert _demander(tmp_path, popen, 1_797_350_000.0, processus=[lecteur]) is False
    assert popen.appels == [] and not (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()


def test_le_certificateur_attend_un_envoi_de_donnees_deja_en_cours(tmp_path):
    popen = Popen()
    envoi = ("python.exe", r'python.exe "C:\\Projet invest\\tools\\labo_envoi_github.py" --racine .')
    assert _demander(tmp_path, popen, 1_797_350_000.0, processus=[envoi]) is False
    assert popen.appels == [] and not (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()


def test_un_simple_controle_ou_une_recherche_n_est_pas_un_passage(tmp_path):
    popen = Popen()
    vus = [("python.exe", r"python.exe C:\x\tools\coffre_a_jour_automatique.py --en-cours"),
           ("python.exe", r"python.exe C:\x\tools\coffre_a_jour_automatique.py --etat"),
           ("bash.exe", "grep coffre_a_jour_automatique.py sceller_coffre_local.py")]
    assert _demander(tmp_path, popen, 1_797_350_000.0, processus=vus) is True


def test_la_memoire_qui_manque_reporte_au_tour_suivant_sans_attendre_6_h(tmp_path):
    popen, t = Popen(), 1_797_350_000.0
    assert _demander(tmp_path, popen, t, memoire=A.SEUIL_MEMOIRE_O - 1) is False
    assert popen.appels == [] and not (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()
    assert _demander(tmp_path, popen, t + 60, memoire=A.SEUIL_MEMOIRE_O) is True


def test_rien_ne_part_pendant_une_poussee_github(tmp_path):
    popen = Popen()
    assert _demander(tmp_path, popen, 1_797_350_000.0, poussee=True) is False
    assert popen.appels == [] and not (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()


def test_un_lancement_rate_ne_bloque_pas_6_h(tmp_path):
    def casse(*_a, **_k):
        raise OSError("pas de python")

    with pytest.raises(OSError):
        _demander(tmp_path, casse, 1_797_350_000.0)
    assert not (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()


def _pilote(tmp_path, appels, dits, t=(1_797_350_000.0,), **options):
    import labo_autonome as pilote

    return pilote, pilote.Pilote(tmp_path, lancer=lambda *_a, **_k: {"code": 0}, lire_les_essais=lambda _e: None,
                                 lire_le_jugement=lambda _e: None, dire=dits.append, heure=lambda: "12:00",
                                 candidats=lambda _r: [], horloge=lambda: t[0],
                                 certification=lambda r: appels.append(r) is None, **options)


def test_un_tour_du_labo_demande_le_passage_du_certificateur_et_le_dit(tmp_path):
    appels, dits = [], []
    pilote, conducteur = _pilote(tmp_path, appels, dits, observer=lambda _etat: {"poussee_en_cours": True})
    assert conducteur.un_tour()["action"] == "ATTENDRE"
    assert appels == [conducteur.racine]
    assert any("Certificateur" in d for d in dits)
    assert "CERTIFICATION_LANCEE" in (tmp_path / pilote.DOSSIER / "JOURNAL.ndjson").read_text(encoding="utf-8")


def test_le_pilote_le_demande_aussi_pendant_un_long_calcul(tmp_path):
    """Une préparation de corpus dure des jours : la certification ne doit pas attendre qu'elle finisse pour être
    demandée (c'est ``certifier_si_du`` qui sait s'il est dû et s'il doit attendre la lecture des téléchargements)."""
    appels, dits = [], []
    _p, conducteur = _pilote(tmp_path, appels, dits, observer=lambda _e: {})
    conducteur.battement_memoire(77)
    conducteur.battement_memoire(77)
    assert appels == [conducteur.racine], "au plus une fois par période"


def test_le_pilote_reel_branche_la_certification():
    texte = (Path(__file__).resolve().parents[1] / "tools" / "labo_autonome.py").read_text(encoding="utf-8")
    assert "certification=None if a.etat else lancer_la_certification" in texte


def test_une_panne_de_la_certification_n_arrete_jamais_la_recherche(monkeypatch, capsys):
    import labo_autonome as pilote

    def casse(_racine):
        raise RuntimeError("psutil absent")

    monkeypatch.setattr(A, "certifier_si_du", casse)
    monkeypatch.setitem(sys.modules, "coffre_a_jour_automatique", A)
    assert pilote.lancer_la_certification(Path(".")) is False
    assert "Certificateur" in capsys.readouterr().out


def test_le_certificateur_attend_un_envoi_vu_seulement_par_son_verrou(tmp_path):
    """17/12/2026 15:04 : un envoi lancé par un script encodé (dot) n'a pas « labo_envoi_github.py » dans sa ligne de
    commande ; seul son verrou le montre. Le passage attend qu'il soit rendu."""
    import json
    import os
    import time

    verrou = tmp_path / "runtime" / "donnees_en_ligne" / "ENVOI_EN_COURS.json"
    verrou.parent.mkdir(parents=True)
    verrou.write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
    popen = Popen()
    assert _demander(tmp_path, popen, 1_797_350_000.0) is False
    assert popen.appels == [] and not (tmp_path / A.LANCEMENT_PAR_LE_LABO).exists()
    verrou.unlink()
    assert _demander(tmp_path, popen, 1_797_350_000.0) is True
