"""LANCER_COLLECTEURS_COPY_VAULT.cmd : TÉLÉCHARGER par défaut (CRLF gardé). À n'exécuter que fenêtre FERMÉE.

Usage : python -I patch_lanceur_collecteurs.py <racine> [--verifier]
"""
import sys
from pathlib import Path

racine = Path(sys.argv[1])
p = racine / "LANCER_COLLECTEURS_COPY_VAULT.cmd"
t = p.read_bytes().decode("utf-8")
assert "\r\n" in t and "\n" not in t.replace("\r\n", "")

ancre = 'setlocal EnableExtensions EnableDelayedExpansion\r\n'
assert t.count(ancre) == 1 and t.index(ancre) < t.index("launcher_lifecycle.cmd")
bloc = "\r\n".join([
    'rem 13/12/2026 - Florent : « je ne veux plus qu\'on collecte manuellement », « quand on va ouvrir lancer',
    'rem   collecteur, ca va telecharger ». Par defaut ce lanceur TELECHARGE donc les donnees du labo :',
    'rem   TELECHARGER_DONNEES.cmd (sources publiques verifiees, positions prouvees par les fills, couverture,',
    'rem   puis admission au coffre par le Certificateur). La collecte en direct (ancien comportement) ne',
    'rem   demarre qu\'avec --direct, ou avec une option propre a la collecte (--once, --duration,',
    'rem   --copyvault-seul). --stop, --arreter, --status et --help gardent leur sens.',
    'set "CV_DIRECT="',
    *[f'if /I "%~1"=="{o}" set "CV_DIRECT=1"' for o in ("--direct", "--once", "--duration", "--copyvault-seul",
                                                         "--stop", "--arreter", "--status", "--help", "-h")],
    'if not defined CV_DIRECT goto :cv_telecharger',
    'if /I "%~1"=="--direct" shift',
    'goto :cv_suite_collecte',
    ':cv_telecharger',
    'rem 13/12/2026 23:4x - Florent : « Lancer collecteurs cmd lancera les telechargements ». La fenetre reste',
    'rem   ouverte comme la collecte : un passage complet, puis un nouveau toutes les 6 h (30 min si un autre',
    'rem   telechargement tient deja le verrou, code 2). La fermer arrete : rien n est perdu (temporaires retires',
    'rem   et verrous repris au lancement suivant). Sans pause entre deux passages (CV_NO_PAUSE). CV_TOURS_MAX :',
    'rem   nombre de passages (tests) ; CV_PAUSE_S / CV_PAUSE_OCCUPE_S : attentes en secondes.',
    'set "CV_NO_PAUSE=1"',
    'if not defined CV_PAUSE_S set "CV_PAUSE_S=21600"',
    'if not defined CV_PAUSE_OCCUPE_S set "CV_PAUSE_OCCUPE_S=1800"',
    'set "CV_TOUR=0"',
    ':cv_tour',
    'set /a CV_TOUR+=1',
    'call "%~dp0TELECHARGER_DONNEES.cmd" %*',
    'set "CV_RC_TD=!ERRORLEVEL!"',
    'if defined CV_TOURS_MAX if !CV_TOUR! GEQ !CV_TOURS_MAX! exit /b !CV_RC_TD!',
    'set "CV_ATTENTE=!CV_PAUSE_S!"',
    'if "!CV_RC_TD!"=="2" set "CV_ATTENTE=!CV_PAUSE_OCCUPE_S!"',
    'echo.',
    'echo   ============================================================',
    'echo     Passage !CV_TOUR! termine (code !CV_RC_TD!). Les donnees du labo restent a jour tant que',
    'echo     cette fenetre est ouverte. Fermez-la pour arreter : rien n est perdu.',
    'echo   ============================================================',
    'powershell -NoProfile -Command "$f = (Get-Date).AddSeconds(!CV_ATTENTE!); Write-Host (\'  Prochain telechargement a \' + $f.ToString(\'HH:mm\') + \' le \' + $f.ToString(\'dd/MM\')); Start-Sleep -Seconds !CV_ATTENTE!"',
    'if errorlevel 1 ping -n !CV_ATTENTE! 127.0.0.1 >nul',
    'goto :cv_tour',
    ':cv_suite_collecte',
    ''])
t = t.replace(ancre, ancre + bloc, 1)

aide = 'echo Usage : LANCER_COLLECTEURS_COPY_VAULT.cmd [options]\r\necho.\r\n'
assert t.count(aide) == 1
t = t.replace(aide, aide + "\r\n".join([
    'echo  (defaut, double-clic)  TELECHARGE les donnees du labo : TELECHARGER_DONNEES.cmd, puis toutes les 6 h',
    'echo                         tant que la fenetre est ouverte ^(30 min si un autre telechargement tourne^)',
    'echo                         ^(options passees telles quelles, ex. --jobs sqd positions^)',
    'echo  --direct [options]     Collecte EN DIRECT ^(ancien comportement^), options ci-dessous',
    'echo.',
    'echo Options de la collecte en direct :',
    '']), 1)
t = t.replace('echo  (defaut)         Collecte continue + ECRAN UNIQUE temps reel ; auto-recovery.',
              'echo  --direct         Collecte continue + ECRAN UNIQUE temps reel ; auto-recovery.', 1)

if "--verifier" in sys.argv:
    print(t[:t.index("launcher_lifecycle.cmd") + 200])
else:
    p.write_bytes(t.encode("utf-8"))
    print("ecrit")
