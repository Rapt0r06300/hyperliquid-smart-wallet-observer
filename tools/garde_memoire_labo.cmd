@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem ===================================================================================
rem  GARDE MEMOIRE DU LABO (1/12/2026) - les collecteurs passent d'abord.
rem
rem  Appele par LANCER_LAB_QUANT_COPY_VAULT.cmd, sur le modele de launcher_lifecycle.cmd :
rem    call garde_memoire_labo.cmd "FICHIER_MARQUEUR"           lance le garde en fond
rem    call garde_memoire_labo.cmd rapport "FICHIER_MARQUEUR"   affiche ce qu'il a arrete
rem
rem  Le garde (garde_memoire_labo.py --parent) surveille LA fenetre qui l'appelle. Si la
rem  memoire libre passe sous son seuil, il arrete l'etape lourde du labo et ecrit pourquoi
rem  dans le fichier marqueur. Il ne touche a aucun autre processus, jamais aux collecteurs.
rem  Sa sortie va vers nul : il ne retient pas le tuyau de sortie du lanceur.
rem ===================================================================================
if /I "%~1"=="rapport" goto :rapport
if "%~1"=="" (endlocal & exit /b 0)
if not defined ALINA_LAB_PYTHON (endlocal & exit /b 0)
if not exist "%~dp0garde_memoire_labo.py" (endlocal & exit /b 0)
if exist "%~1" del "%~1" >nul 2>nul
start "" /B "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0garde_memoire_labo.py" --parent --marqueur "%~1" >nul 2>&1
endlocal & exit /b 0

:rapport
if "%~2"=="" (endlocal & exit /b 0)
if not exist "%~2" (endlocal & exit /b 0)
echo.
type "%~2"
del "%~2" >nul 2>nul
endlocal & exit /b 0
