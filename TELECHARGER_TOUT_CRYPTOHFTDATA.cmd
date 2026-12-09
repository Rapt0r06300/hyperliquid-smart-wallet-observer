@echo off
chcp 65001 >nul
setlocal EnableExtensions
call "%~dp0tools\launcher_lifecycle.cmd" --scope "TELECHARGER_TOUT_CRYPTOHFTDATA" --launcher "%~f0"
rem ===================================================================
rem   TOUT CRYPTOHFTDATA POUR HYPERLIQUID - SOURCE EXTERNE GRATUITE
rem ===================================================================
rem   Avec le compte gratuit de Florent (cle lue dans SON fichier,
rem   jamais affichee ni copiee) : perpetuels et spot, prix de marque
rem   et funding, interet ouvert, transactions, carnets complets,
rem   depuis le 29/09/2025. Fichiers gardes octet pour octet (ZIP par
rem   marche, type et jour + empreintes SHA-256), du plus utile au plus
rem   lourd, des jours recents aux anciens. Reprise sans rien refaire ;
rem   arret propre sous 120 Go libres ou au premier refus de la source.
rem   Puis certification EXTERNE : jamais SAFE, jamais comptee comme
rem   un historique recu par Alina. Aucun ordre ; collecteurs non touches.
rem
rem   --plan : affiche ce qui serait telecharge (liste publique des
rem            symboles), sans cle et sans telecharger de donnees.
rem   --plan --hors-ligne : idem depuis le catalogue deja enregistre.
rem ===================================================================
set "TC_ROOT=%~dp0"
set "TC_PLAN="
for %%A in (%*) do if /I "%%~A"=="--plan" set "TC_PLAN=1"
set "TC_PYTHON="
if exist "%TC_ROOT%tools\python\python.exe" set "TC_PYTHON=%TC_ROOT%tools\python\python.exe"
if not defined TC_PYTHON if exist "%TC_ROOT%.venv\Scripts\python.exe" set "TC_PYTHON=%TC_ROOT%.venv\Scripts\python.exe"
if not defined TC_PYTHON (
  where python >nul 2>nul
  if not errorlevel 1 set "TC_PYTHON=python"
)
if not defined TC_PYTHON (
  echo [REFUS] Aucun Python trouve : rien n est telecharge.
  endlocal
  exit /b 2
)
"%TC_PYTHON%" -I -X utf8 -W ignore "%TC_ROOT%tools\telecharger_cryptohftdata_max.py" --root "%TC_ROOT%." %* --fichier-cle "%USERPROFILE%\.alina_secrets\cryptohftdata_cle.txt"
set "RC=%ERRORLEVEL%"
if defined TC_PLAN goto :plan_done
echo.
echo  Certification EXTERNE des fichiers recus (empreintes, lecture, horodatages) : jamais SAFE.
"%TC_PYTHON%" -I -X utf8 -W ignore "%TC_ROOT%tools\certifier_externe_cryptohftdata.py" --root "%TC_ROOT%."
set "TC_CERT_RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" if "%TC_CERT_RC%"=="0" echo [OK] Telechargement et certification EXTERNE termines. Jamais SAFE.
if not "%RC%"=="0" echo [INCOMPLET] Telechargement incomplet, code %RC%. Les fichiers deja recus restent sur disque.
if not "%TC_CERT_RC%"=="0" echo [INCOMPLET] Certification EXTERNE non validee, code %TC_CERT_RC%.
if "%RC%"=="0" if not "%TC_CERT_RC%"=="0" set "RC=%TC_CERT_RC%"
goto :finish
:plan_done
if "%RC%"=="0" echo [OK] Plan affiche, aucune certification lancee.
:finish
if /I not "%CV_NO_PAUSE%"=="1" pause
endlocal & exit /b %RC%
