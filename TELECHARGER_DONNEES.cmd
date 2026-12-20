@echo off
setlocal enableextensions enabledelayedexpansion
call "%~dp0tools\launcher_lifecycle.cmd" --scope "TELECHARGER_DONNEES" --launcher "%~f0"
chcp 65001 >nul
title ALINA SMART FLOW - TELECHARGER LES DONNEES DU LABO
rem ===================================================================================
rem  13/12/2026 - TELECHARGER AU LIEU DE COLLECTER
rem  Florent : « J'aimerais vraiment qu'on arrete cette collecte qui fait que bugger et qui prend toute
rem  la RAM de mon PC », « il faut que on arrive a telecharger le maximum de donnees, mais attention,
rem  il faudra aussi les faire passer au certificateur », « pour chaque donnee, on doit quand meme
rem  avoir une alternative au cas ou ».
rem
rem  Ce lanceur TELECHARGE des copies publiques verifiees au lieu de collecter en direct :
rem     1/3 telechargement (tools\telecharger_donnees.py), a basse priorite, chaque fichier verifie
rem         contre l'empreinte publiee par sa source, et inscrit dans un MANIFESTE.json :
rem           - classement de tous les comptes et tous les vaults d'Hyperliquid (photo du jour)
rem           - peur et cupidite, stablecoins, volatilite implicite BTC/ETH (DVOL)
rem           - Binance : interet ouvert 5 min et ratios long/short des coins du labo
rem           - Chainticks : funding, contextes, interet ouvert, liquidations
rem           - Hydromancer : carnets, bougies, photos des comptes, liquidations (fichiers neufs)
rem           - Hydromancer : fills de TOUS les comptes -> comptes suivis gardes entiers + resume
rem             de chaque compte (recoupe ligne a ligne le 17/11 : 100 %% de nos fills, 0 ecart)
rem           - Hydromancer : fills spot, HIP-4, TWAP et journee du krach, gardes entiers
rem           - SQD Portal : fills complets des comptes suivis APRES Hydromancer (sans cle)
rem           - ProbioticFarmer : photos QUOTIDIENNES des positions, fills d'avant Hydromancer,
rem             contextes de marche (asset_ctxs), liquidations
rem           - CryptoHFTData sans compte : carnets, trades, prix mark, interet ouvert manquants
rem           - gionuibk : carnets L2 officiels du 28/07 au 28/09/2025, recompresses, relus identiques
rem           - photo des positions de tous les comptes par l'API publique (une par jour, lecture seule)
rem           - positions des jours sans photo : PROUVEES par la chaine des fills entre deux photos
rem           - couverture du labo jour par jour (runtime\history\telechargements\COUVERTURE_LABO.json)
rem     2/3 admission au coffre par le Certificateur (tools\coffre_externe_telechargements.py) :
rem         empreinte recalculee, lien dans runtime\coffre_certifie\externe, tiroir EXTERNE.
rem         Si un passage du Certificateur tourne deja, l'admission attend : elle est refaite
rem         au prochain lancement (rien n'est perdu, rien n'est admis deux fois).
rem     3/3 catalogue du labo (tools\catalogue_labo.py)
rem  Le registre des sources, avec un secours pour chaque famille : config\sources_donnees.json
rem  Un verrou interdit deux telechargements simultanes. Relancer reprend la ou on s'est arrete.
rem
rem  Options (passees au telechargeur) :
rem     --jobs stats contexte binance chainticks hydromancer sqd cryptohftdata fills fills_entiers
rem            probioticfarmer trades positions_api positions gionuibk   (defaut : tout)
rem     --max-heures-chd N / --max-heures-gionuibk N : budget en heures (defaut 3)
rem     --max-go-trades N : trades de tout le marche des jours troues, depuis les fills (defaut 30 Go lus)
rem     --max-go-fills 60   --max-go-entiers 25   --max-go-hf 15   (plafonds par lancement)
rem  PAPER / LECTURE SEULE : aucun ordre, aucune cle, aucune signature, rien de payant.
rem ===================================================================================
for %%A in (%*) do (
  if /I "%%~A"=="--help" goto :help
  if /I "%%~A"=="-h" goto :help
)
set "CV_ROOT=%~dp0"
set "CV_PYTHON="
set "CV_PY_ARGS="
set "RC=0"
if exist "%CV_ROOT%tools\python\python.exe" set "CV_PYTHON=%CV_ROOT%tools\python\python.exe"
if not defined CV_PYTHON if exist "%CV_ROOT%.venv\Scripts\python.exe" set "CV_PYTHON=%CV_ROOT%.venv\Scripts\python.exe"
if not defined CV_PYTHON (
  where py >nul 2>nul
  if not errorlevel 1 (
    set "CV_PYTHON=py"
    set "CV_PY_ARGS=-3"
  )
)
if not defined CV_PYTHON (
  where python >nul 2>nul
  if not errorlevel 1 set "CV_PYTHON=python"
)
if not defined CV_PYTHON (
  echo [NO_GO] Python 3 introuvable. Rien n'a ete telecharge.
  set "RC=30"
  goto :fin
)
set "PYTHONUNBUFFERED=1"
set "RC_DL=0"
set "RC_ADM=0"
set "RC_CAT=0"
call "%CV_ROOT%tools\launcher_log.cmd" "TELECHARGER" START preflight "telecharger-au-lieu-de-collecter" ""
echo.
echo === TELECHARGER LES DONNEES DU LABO - PAPER / LECTURE SEULE ===
echo   Copies publiques verifiees, au lieu de la collecte en direct. Aucun ordre, aucune cle, rien de payant.
echo   Registre des sources et de leurs secours : config\sources_donnees.json
echo.

echo === 1/3 : telechargement - chaque fichier verifie contre l'empreinte de sa source ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\telecharger_donnees.py" --racine "%CV_ROOT%." %*
set "RC_DL=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "TELECHARGER" RESULT telechargement "telecharger_donnees.py" "!RC_DL!"
if "!RC_DL!"=="2" (
  echo.
  echo [DEJA EN COURS] Un telechargement tourne deja : rien n'a ete lance en double.
  echo                 Relance ce fichier quand il a fini : il reprendra et admettra tout au coffre.
  set "RC=2"
  goto :fin_log
)
if not "!RC_DL!"=="0" echo [AVERTISSEMENT] Une source au moins a echoue ^(detail ci-dessus^) : le reste est garde, je l'admets.
echo.

echo === 2/3 : admission au coffre par le Certificateur ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_a_jour_automatique.py" --root "%CV_ROOT%." --en-cours
set "RC_X=!ERRORLEVEL!"
if "!RC_X!"=="3" (
  echo [ATTENTE] Un passage du Certificateur tourne ^(ci-dessus^) : je n'ecris pas le tiroir EXTERNE en meme temps.
  echo           Les fichiers telecharges sont verifies et gardes ; relance ce fichier apres son passage
  echo           pour les admettre au coffre. Rien n'est perdu.
  set "RC_ADM=3"
  goto :fin_bilan
)
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_externe_telechargements.py" --racine "%CV_ROOT%."
set "RC_ADM=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "TELECHARGER" RESULT admission "coffre_externe_telechargements.py" "!RC_ADM!"
if not "!RC_ADM!"=="0" echo [AVERTISSEMENT] Admission : code !RC_ADM! - les fichiers refuses sont nommes ci-dessus, jamais admis.
echo.

echo === 3/3 : catalogue du labo - ce qui est au coffre, pour le labo ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\catalogue_labo.py" --root "%CV_ROOT%."
set "RC_CAT=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "TELECHARGER" RESULT catalogue "catalogue_labo.py" "!RC_CAT!"
if not "!RC_CAT!"=="0" echo [ERREUR] Catalogue du labo : code !RC_CAT!.
echo.

:fin_bilan
set "RC=0"
if not "!RC_DL!"=="0" set "RC=!RC_DL!"
if not "!RC_CAT!"=="0" set "RC=!RC_CAT!"
if not "!RC_ADM!"=="0" set "RC=!RC_ADM!"
if "!RC!"=="0" (
  echo [OK] Termine : tout est telecharge, verifie, admis au coffre et inscrit au catalogue du labo.
) else if "!RC!"=="3" (
  echo [A MOITIE] Telecharge et verifie ; admission au coffre a refaire apres le passage du Certificateur.
) else (
  echo [INCOMPLET] Code !RC! : le detail est dans les etapes ci-dessus. Ce qui est verifie reste garde ;
  echo             relancer reprend la ou on s'est arrete.
)
echo   Rapport : runtime\history\telechargements\RAPPORT.json

:fin_log
call "%CV_ROOT%tools\launcher_log.cmd" "TELECHARGER" EXIT completion "telecharger-au-lieu-de-collecter" "!RC!"

:fin
echo.
echo Fermez cette fenetre, ou relancez pour continuer.
if /I not "%CV_NO_PAUSE%"=="1" pause >nul
endlocal & exit /b %RC%

:help
echo TELECHARGER_DONNEES.cmd [--jobs ...] [--max-go-fills N] [--max-go-entiers N] [--max-go-hf N]
echo   Telecharge les copies publiques verifiees, les admet au coffre par le Certificateur, puis
echo   met a jour le catalogue du labo. Sans option : toutes les sources du registre.
echo   Sources et secours : config\sources_donnees.json
echo   --jobs : stats contexte binance chainticks hydromancer sqd cryptohftdata fills fills_entiers
echo            probioticfarmer trades positions_api positions gionuibk ^(defaut : tous^)
echo   --max-heures-chd N, --max-heures-gionuibk N : budget en heures ^(defaut 3^)
echo   --max-go-trades N : trades des jours troues, deduits des fills ^(defaut 30 Go lus^)
echo   Couverture jour par jour : runtime\history\telechargements\COUVERTURE_LABO.json
endlocal & exit /b 0
