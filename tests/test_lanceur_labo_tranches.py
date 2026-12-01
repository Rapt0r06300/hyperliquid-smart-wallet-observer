"""Le lanceur du labo sait rejouer PAR TRANCHES (1/12/2026).

Le mode ``once`` charge tout le corpus d'un bloc (16 Go de pic) : a cote des collecteurs, le garde memoire l'arrete.
Le 1/12, ``tools/conduire_labo_par_tranches.py`` a fait tourner le MEME moteur avec 0,4 Go. Ce chemin doit etre un mode
du lanceur du labo, pas une commande a part : ``tranches`` (rejeu complet, repris par son journal) et ``tranches-plan``
(le decoupage seul, sans lancer le labo).
"""
from __future__ import annotations

from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
LANCEUR = RACINE / "LANCER_LAB_QUANT_COPY_VAULT.cmd"


def _actives() -> list[str]:
    return [x.strip() for x in LANCEUR.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.strip().lower().startswith("rem")]


def test_les_deux_modes_par_tranches_sont_dans_l_aiguillage_avant_le_mode_continu():
    actives = _actives()
    complet = actives.index(') else if /I "%ALINA_LAB_MODE%"=="tranches" (')
    plan = actives.index(') else if /I "%ALINA_LAB_MODE%"=="tranches-plan" (')
    continu = actives.index(') else if /I "%ALINA_LAB_MODE%"=="safe" (')
    assert complet < plan < continu
    assert "call :sliced_replay" in actives[complet:plan] and "call :sliced_replay --plan-seulement" in actives[plan:continu]


def test_le_rejeu_par_tranches_prend_le_dernier_espace_materialise_et_reprend_par_son_journal():
    actives = _actives()
    debut = actives.index(":sliced_replay")
    bloc = actives[debut:debut + 16]
    recherche = next(x for x in bloc if x.startswith("for /f"))
    assert 'dir /b /ad /o-n "%~dp0runtime\\labo_tranches_*"' in recherche, "le plus recent d'abord"
    assert "if not defined ALINA_LAB_WS set" in recherche, "seul le premier (le plus recent) est retenu"
    lancement = next(x for x in bloc if "conduire_labo_par_tranches.py" in x)
    assert lancement.startswith('"%ALINA_LAB_PYTHON%"') and '"%ALINA_LAB_WS%"' in lancement and "%~1" in lancement
    assert '--journal "%ALINA_LAB_TRANCHES%\\JOURNAL.jsonl"' in lancement and '--sortie "%ALINA_LAB_TRANCHES%\\AGREGAT.json"' in lancement
    assert bloc[bloc.index(lancement) + 1] == "exit /b %ERRORLEVEL%", "le verdict du moteur est rendu tel quel"


def test_sans_espace_de_travail_le_lanceur_dit_more_data_et_ne_fabrique_aucun_succes():
    actives = _actives()
    debut = actives.index(":sliced_replay")
    bloc = actives[debut:debut + 16]
    absent = bloc.index("if not defined ALINA_LAB_WS (")
    assert bloc[absent + 1].startswith("echo [MORE_DATA]") and bloc[absent + 2] == "exit /b 3"


def test_l_ecran_et_le_message_d_erreur_annoncent_le_mode_par_tranches():
    texte = LANCEUR.read_text(encoding="utf-8")
    modes = next(x for x in texte.splitlines() if x.strip().startswith("echo   Modes :"))
    assert "tranches" in modes
    inconnu = next(x for x in texte.splitlines() if "Mode inconnu" in x)
    assert "tranches" in inconnu and "tranches-plan" in inconnu
    brut = LANCEUR.read_bytes()
    assert brut.count(b"\n") == brut.count(b"\r\n"), "lanceur Windows : fins de ligne CRLF partout"
