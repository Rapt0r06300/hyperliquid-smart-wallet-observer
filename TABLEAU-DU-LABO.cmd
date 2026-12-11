@echo off
setlocal EnableExtensions
call "%~dp0tools\launcher_lifecycle.cmd" --scope "TABLEAU_DU_LABO" --launcher "%~f0" --related-pattern "tableau_du_labo"
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
title ALINA SMART FLOW - TABLEAU DU LABO

rem 9/12/2026 (Florent : "refais l'UI du labo afin de tout voir, rouge et vert pour perte et gain, simple a comprendre,
rem voir les ameliorations en direct") : page du labo dans le navigateur, reecrite environ chaque seconde tant que cette
rem fenetre reste ouverte. LECTURE SEULE, PAPER : rien n'est ecrit ailleurs que runtime\tableau_du_labo.
set "TL_PYTHON="
set "TL_PY_ARGS="
if exist "%~dp0tools\python\python.exe" set "TL_PYTHON=%~dp0tools\python\python.exe"
if not defined TL_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "TL_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined TL_PYTHON (
  where py >nul 2>nul
  if not errorlevel 1 (
    set "TL_PYTHON=py"
    set "TL_PY_ARGS=-3"
  )
)
if not defined TL_PYTHON (
  where python >nul 2>nul
  if not errorlevel 1 set "TL_PYTHON=python"
)
set "ALINA_LAUNCH_RUN_ID=%DATE%_%TIME%_%RANDOM%_%RANDOM%"
set "ALINA_LAUNCH_MODE=status-monitor"
set "ALINA_LAUNCH_PYTHON=%TL_PYTHON% %TL_PY_ARGS%"
if not defined TL_PYTHON (
  set "ALINA_LAUNCH_PYTHON=unresolved"
  call "%~dp0tools\launcher_log.cmd" "TABLEAU_DU_LABO" EXIT preflight "python-3-not-found" "30"
  echo [NO_GO] Python 3 introuvable. Le tableau n'a pas ete lance.
  pause
  endlocal & exit /b 30
)

echo.
echo ================================================================
echo   ALINA SMART FLOW - TABLEAU DU LABO
echo   La page s'ouvre dans ton navigateur et se met a jour seule.
echo   Vert = gain, rouge = perte. Lecture seule, PAPER.
echo   Fermer cette fenetre = arret de la mise a jour.
echo ================================================================
echo.

call "%~dp0tools\launcher_log.cmd" "TABLEAU_DU_LABO" START monitor "read-only-lab-dashboard" ""
"%TL_PYTHON%" %TL_PY_ARGS% "%~dp0tools\tableau_du_labo.py" --racine "%~dp0." --boucle 1 --ouvrir %*
set "RC=%ERRORLEVEL%"
call "%~dp0tools\launcher_log.cmd" "TABLEAU_DU_LABO" RESULT monitor "read-only-lab-dashboard" "%RC%"
call "%~dp0tools\launcher_log.cmd" "TABLEAU_DU_LABO" EXIT completion "monitor-stopped" "%RC%"
if not "%RC%"=="0" (
  echo.
  echo Le tableau s'est arrete ^(code %RC%^).
  pause
)
endlocal & exit /b %RC%
