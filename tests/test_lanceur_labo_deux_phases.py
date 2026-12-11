"""Le lanceur du labo sait REJOUER EN DEUX PHASES et reprendre tout seul apres un arret memoire (1/12/2026).

Le mode ``tranches`` ne conclut jamais (0 candidat essaye par tranche). Le chemin qui conclut, ``tools/labo_deux_phases.py``,
n'avait pas de mode au lanceur. Et le 1/12 le garde memoire a arrete trois fois sa fenetre (machine sous 3 Go libres
pour des raisons exterieures au labo) : sans reprise automatique, le rejeu ne finit jamais.
"""
from __future__ import annotations

from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
LANCEUR = RACINE / "LANCER_LAB_QUANT_COPY_VAULT.cmd"


def _actives() -> list[str]:
    return [x.strip() for x in LANCEUR.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.strip().lower().startswith("rem")]


def _bloc() -> list[str]:
    actives = _actives()
    return actives[actives.index(":two_phase_replay"):actives.index(":sliced_replay")]


def test_le_mode_deux_phases_est_dans_l_aiguillage_et_annonce_a_l_ecran():
    actives = _actives()
    mode = actives.index(') else if /I "%ALINA_LAB_MODE%"=="deux-phases" (')
    assert mode < actives.index(') else if /I "%ALINA_LAB_MODE%"=="safe" (')
    assert actives[mode + 2] == "call :two_phase_replay"
    texte = LANCEUR.read_text(encoding="utf-8")
    assert "deux-phases" in next(x for x in texte.splitlines() if x.strip().startswith("echo   Modes :"))
    assert "deux-phases" in next(x for x in texte.splitlines() if "Mode inconnu" in x)
    brut = LANCEUR.read_bytes()
    assert brut.count(b"\n") == brut.count(b"\r\n"), "lanceur Windows : fins de ligne CRLF partout"


def test_le_dossier_du_rejeu_est_choisi_par_l_outil_et_lu_dans_un_fichier():
    bloc = _bloc()
    choix = next(x for x in bloc if "--dossier-du-rejeu" in x)
    assert choix.startswith('"%ALINA_LAB_PYTHON%"') and '--depuis-utc "%ALINA_LAB_2P_DEPUIS%"' in choix
    assert 'set /p ALINA_LAB_2P=<"%ALINA_LAB_2P_FICHIER%"' in bloc, "pas de for /f : il coupe le chemin de python au premier espace"
    assert not any(x.lower().startswith("for /f") for x in bloc)


def test_la_phase_1_attend_la_memoire_puis_reprend_seule_apres_un_arret_memoire():
    bloc = _bloc()
    boucle = bloc.index(":two_phase_prepare")
    attente = next(i for i, x in enumerate(bloc) if "garde_memoire_labo.py" in x and "--attendre-go" in x)
    phase1 = next(i for i, x in enumerate(bloc) if "--phase 1" in x)
    assert boucle < attente < phase1, "on attend la memoire AVANT chaque passage, pas apres"
    assert bloc[phase1].startswith('start "" /B /LOW /WAIT "%ALINA_LAB_PYTHON%"'), "sans fenetre (/B en tete : regle des lanceurs) et en priorite basse"
    assert '--journal "%ALINA_LAB_2P%\\phase1.log"' in bloc[phase1] and '--sortie "%ALINA_LAB_2P%\\phase1"' in bloc[phase1]
    assert bloc[phase1 + 1] == 'set "ALINA_LAB_2P_RC=%ERRORLEVEL%"'
    assert bloc[phase1 + 2] == 'if "%ALINA_LAB_2P_RC%"=="0" goto :two_phase_explore'
    assert bloc[phase1 + 3] == 'if not "%ALINA_LAB_2P_RC%"=="33" if not "%ALINA_LAB_2P_RC%"=="15" exit /b %ALINA_LAB_2P_RC%', (
        "33 = l'outil s'est arrete faute de memoire ; 15 = le garde l'a arrete ; tout autre code est une vraie erreur")
    retour = next(i for i, x in enumerate(bloc) if x == "goto :two_phase_prepare")
    assert phase1 < retour < bloc.index(":two_phase_explore")
    assert any(x.startswith("if %ALINA_LAB_2P_TOURS% GEQ ") for x in bloc[phase1:retour]), "une borne : jamais de boucle sans fin"


def test_la_phase_2_ecrit_son_manifeste_et_son_resultat_dans_le_dossier_du_rejeu():
    bloc = _bloc()
    phase2 = next(x for x in bloc if "--phase 2" in x)
    for attendu in ('--espace "%ALINA_LAB_2P%"', '--resultats "%ALINA_LAB_2P%\\RESULTATS_PHASE2.jsonl"',
                    '--journal "%ALINA_LAB_2P%\\phase2.log"', '--sortie "%ALINA_LAB_2P%\\phase1"'):
        assert attendu in phase2, attendu
    rang = bloc.index(phase2)
    assert bloc[rang + 2] == 'if not "%ALINA_LAB_2P_RC%"=="15" exit /b %ALINA_LAB_2P_RC%', "le verdict du moteur est rendu tel quel"
    assert any(x.startswith("if %ALINA_LAB_2P_ESSAIS% GEQ ") for x in bloc[rang:]), "pas de nouvel essai sans fin"


def test_le_rejeu_ne_s_arrete_jamais_sur_une_touche_a_presser():
    """Florent ferme les fenetres qui affichent « Appuyez sur une touche » : le rejeu ne doit pas y attendre."""
    assert not any(x.lower().startswith(("pause", "choice")) or "set /p alina_lab_2p_reponse" in x.lower() for x in _bloc())


def test_un_dossier_neuf_peut_etre_demande_quand_le_coffre_s_est_rempli():
    """2/12/2026 : le dossier du 1/12 n'a pas de resultat de phase 2 ; le lanceur le reprendrait donc avec son vieux
    plan (43 tranches, fin le 29/11) au lieu de relire un coffre qui contient maintenant les jours suivants.
    ALINA_LAB_2P_NEUF=1 demande un dossier neuf a l'outil ; sans la variable, rien ne change."""
    bloc = _bloc()
    choix = next(x for x in bloc if "--dossier-du-rejeu" in x)
    assert choix.endswith('--depuis-utc "%ALINA_LAB_2P_DEPUIS%" %ALINA_LAB_2P_OPTION_NEUF%')
    avant = bloc[:bloc.index(choix)]
    assert 'set "ALINA_LAB_2P_OPTION_NEUF="' in avant, "videe d'abord : une valeur restee d'un autre lancement ne compte pas"
    assert 'if "%ALINA_LAB_2P_NEUF%"=="1" set "ALINA_LAB_2P_OPTION_NEUF=--neuf"' in avant
