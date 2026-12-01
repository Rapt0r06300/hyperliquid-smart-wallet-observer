@echo off
setlocal enableextensions
chcp 65001 >nul
title ALINA SMART FLOW - RATTRAPAGE (FUSIONNE DANS LE CERTIFICATEUR)
rem ===================================================================================
rem  FUSIONNE LE 1/12/2026 DANS « Certificateur Coffre Fort.cmd »
rem  (Florent : « le fusionner, mettre rattrapage dans certificateur »).
rem
rem  Ce lanceur ne lance plus le rattrapage seul : il RENVOIE vers le Certificateur, qui
rem  fait tout, toujours dans le meme ordre :
rem     1/5 completer les donnees (ce rattrapage)   2/5 certifier et sceller
rem     3/5 sources externes   4/5 catalogue du labo   5/5 plan du prochain rejeu
rem  Avant, les donnees recuperees restaient dans runtime\data « jusqu'a leur
rem  certification manuelle » : un oubli laissait le coffre, donc le labo, sans donnees
rem  fraiches. Le nom est garde pour qui a l'habitude de double-cliquer ici.
rem
rem  Correspondance des options (rien ne change pour l'operateur) :
rem     (defaut)  6 h    devient  Certificateur --rattrapage-long
rem     --court   40 min devient  Certificateur (son budget par defaut)
rem     --long    12 h   devient  Certificateur --rattrapage-tres-long
rem     --plan           devient  Certificateur --plan (0 requete, rien n'est scelle)
rem ===================================================================================
rem  [TEXTE D'ORIGINE, CONSERVE - 15/11/2026]
rem  RATTRAPAGE DES DONNEES - PAPER / LECTURE SEULE
rem
rem  A QUOI CA SERT. Le nombre d'observations INDEPENDANTES vaut
rem  `historique / duree_de_detention`. A 211 jours d'historique et 96 h de detention,
rem  cela fait 26 observations : c'est trop peu pour distinguer une strategie d'une
rem  serie chanceuse, et c'est la vraie raison pour laquelle le `t` honnete plafonne a
rem  0,54 quand il en faut 1,96. Le `t` croit en racine de `n`, donc x4 d'historique
rem  donne x2 sur le `t` - si l'effet tient sur les regimes plus anciens.
rem
rem  CE QU'IL FAIT. Il mesure ce qui manque, classe les taches par jours-coins gagnes
rem  par seconde de requete, et les execute UNE A LA FOIS avec une garde memoire.
rem  Il s'arrete tout seul si la RAM devient critique, au lieu de se faire tuer : l'etat
rem  est sauve apres chaque page, donc le passage suivant reprend exactement ou il
rem  s'etait arrete. Un verrou interdit deux rattrapages simultanes.
rem
rem  Les seules requetes sont `candleSnapshot` et `fundingHistory`, publics et en
rem  lecture seule. Aucun ordre, aucune cle, aucune signature.
rem
rem  [ANCIENNE COMMANDE, PERIMEE - remplacee par l'etape 1/5 du Certificateur]
rem     tools\rattrapage_complet.py --root . --budget-s BUDGET [--plan]
rem ===================================================================================
set "A_BUDGET=--rattrapage-long"
set "A_PLAN="
for %%A in (%*) do (
  if /I "%%~A"=="--plan" set "A_PLAN=--plan"
  if /I "%%~A"=="--court" set "A_BUDGET="
  if /I "%%~A"=="--long" set "A_BUDGET=--rattrapage-tres-long"
  if /I "%%~A"=="--help" goto :help
  if /I "%%~A"=="-h" goto :help
)
echo.
echo === RATTRAPAGE : fusionne dans le Certificateur (PAPER / LECTURE SEULE) ===
echo   Ce lanceur complete les donnees PUIS les certifie et les scelle, dans le bon ordre.
echo.
call "%~dp0Certificateur Coffre Fort.cmd" %A_BUDGET% %A_PLAN%
set "RC=%ERRORLEVEL%"
echo.
if defined A_PLAN (
  echo [PLAN] Rien n'a ete demande au reseau et rien n'a ete scelle. Code %RC%.
) else if "%RC%"=="0" (
  echo [OK] Termine : les donnees completees sont certifiees et rangees dans le coffre.
) else if "%RC%"=="130" (
  echo [CTRL+C] Arret demande. AUCUNE DONNEE PERDUE : le rattrapage sauve son etat apres chaque
  echo          page et les lots deja scelles restent valides. Relancer reprend exactement ici.
) else (
  echo [ARRET] Code %RC%. L'etat est sauve : relancer reprend ou on s'est arrete.
)
echo.
echo Fermez cette fenetre, ou relancez pour continuer a creuser.
if /I not "%CV_NO_PAUSE%"=="1" pause >nul
endlocal & exit /b %RC%

:help
echo Usage : RATTRAPAGE.cmd [--plan] [--court] [--long]
echo   Fusionne dans « Certificateur Coffre Fort.cmd » : complete les donnees PUIS certifie.
echo   (defaut)  6 h de rattrapage, puis certification
echo   --plan    affiche ce qui manque et ce que ca couterait, puis s'arrete (0 requete, rien de scelle)
echo   --court   40 min de rattrapage (le budget par defaut du Certificateur), puis certification
echo   --long    12 h de rattrapage, puis certification
endlocal & exit /b 0
