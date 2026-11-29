@echo off
setlocal enableextensions enabledelayedexpansion
chcp 65001 >nul
title ALINA SMART FLOW - CERTIFIER COFFRE-FORT
for %%R in ("%~dp0..\..") do set "CV_ROOT=%%~fR\"

rem --- Resolution de Python ---
set "CV_PYTHON="
if exist "%CV_ROOT%.venv\Scripts\python.exe" set "CV_PYTHON=%CV_ROOT%.venv\Scripts\python.exe"
if not defined CV_PYTHON for %%P in (python.exe py.exe) do if not defined CV_PYTHON set "CV_PYTHON=%%~$PATH:P"
if not defined CV_PYTHON set "CV_PYTHON=python"
set "PYTHONUNBUFFERED=1"

rem --- Arguments : (defaut) zones de collecte + archives ; --data = runtime\data ; --reset = tronque les rubans apres preuve ---
set "MODE=--tout"
set "ARCHIVES=--archives"
set "RESET="
for %%A in (%*) do (
  if /I "%%~A"=="--data" (
    set "MODE="
    set "ARCHIVES="
  )
  if /I "%%~A"=="--reset" set "RESET=--reset-affichage"
  if /I "%%~A"=="--help" goto :help
  if /I "%%~A"=="-h" goto :help
)

echo.
echo === Certification du coffre-fort "donnees certifiees" (tier LOCAL) ===
if defined MODE (echo   Source : zones de collecte et archives ; magasins declares par recus distincts) else (echo   Source : runtime\data uniquement)
if defined RESET echo   ATTENTION --reset : vide les rubans vivants apres scellage verifie ; ne touche pas seulement a l'affichage.
echo   PAPER - aucun reseau ni ordre ; ecrit des copies locales certifiees.
echo.

rem Ouvre l'ecran de suivi (%% avancement, debit, ETA) dans une fenetre separee.
if exist "%CV_ROOT%tools\launchers\SUIVI_COFFRE.cmd" start "" "%CV_ROOT%tools\launchers\SUIVI_COFFRE.cmd"

"%CV_PYTHON%" "%CV_ROOT%tools\sceller_coffre_local.py" --root "%CV_ROOT%." %MODE% %ARCHIVES% %RESET% --recensement
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo [OK] Passe de certification locale terminee.
  echo   Index   : runtime\coffre_certifie\COFFRE_INDEX.json
  echo   Journal : runtime\coffre_certifie\CERTIF_JOURNAL.jsonl
  echo   Couverture : runtime\coffre_certifie\COUVERTURE_PROJET.json ^(verifier les fichiers encore a prouver^)
) else (
  echo [ERREUR] Certification interrompue ^(code %RC%^). Voir le log runtime\logs\coffre_certifie\.
)
endlocal & exit /b %RC%

:help
echo Usage : Certificateur Coffre Fort.cmd [--data] [--reset]
echo   (defaut)   une passe manuelle : collecte et archives ; magasins declares separement
echo   --data     limite a runtime\data (collecte courante)
echo   --reset    vide les rubans vivants apres scellage verifie ; ce n'est PAS un simple reset d'affichage
endlocal & exit /b 0
