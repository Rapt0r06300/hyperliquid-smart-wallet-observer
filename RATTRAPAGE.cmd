@echo off
setlocal enableextensions enabledelayedexpansion
if /I "%~1"=="--coffre-github" goto :coffre_github
if /I "%~1"=="--leaders-coffre-github" goto :leaders_coffre_github
if /I "%~1"=="--funding-mois-coffre-github" goto :funding_mois_coffre_github
if /I "%~1"=="--funding-coffre-github" goto :funding_coffre_github
if /I "%~1"=="--secours-coffre-github" goto :secours_coffre_github
if /I "%~1"=="--ticks-coffre-github" goto :ticks_coffre_github
if /I "%~1"=="--vague-coffre-github" goto :vague_coffre_github
if /I "%~1"=="--profondeur-coffre-github" goto :profondeur_coffre_github
if /I "%~1"=="--bougies-coffre-github" goto :bougies_coffre_github
if /I "%~1"=="--lot-campagne-coffre-github" goto :lot_campagne_coffre_github
if /I "%~1"=="--initialiser-coffre-github" goto :initialiser_coffre_github
if /I "%~1"=="--reprise-coffre-github" goto :reprise_coffre_github
if /I "%~1"=="--plan-coffre-github" goto :plan_coffre_github
if /I "%~1"=="--carnets-cibles" goto :carnets_cibles
if /I "%~1"=="--preparer-archive-locale" goto :preparer_archive_locale
if /I "%~1"=="--migrer-ticks-prive-pilote" goto :migrer_ticks_prive_pilote
if /I "%~1"=="--migrer-ticks-prive-lot" goto :migrer_ticks_prive_lot
goto :rattrapage_original
:migrer_ticks_prive_lot
"%~dp0tools\python\python.exe" -B "%~dp0tools\migrer_ticks_prive_dot.py" --lot 24
exit /b %errorlevel%
:migrer_ticks_prive_pilote
"%~dp0tools\python\python.exe" -B "%~dp0tools\migrer_ticks_prive_dot.py"
exit /b %errorlevel%
:preparer_archive_locale
"%~dp0tools\python\python.exe" -B "%~dp0tools\preparer_archive_privee_dot.py"
exit /b %errorlevel%
:carnets_cibles
if /I "%~2"=="--telecharger" goto :carnets_cibles_telecharger
if /I "%~2"=="--reapparier" goto :carnets_cibles_reapparier
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_carnets_cibles_dot.py"
exit /b %errorlevel%
:carnets_cibles_reapparier
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_carnets_cibles_dot.py" --reapparier "%~dp0runtime\diagnostics\corpus-open-add-20261128-00-dot.ndjson" "%~dp0runtime\diagnostics\corpus-open-add-20261128-00-dot.receipt.json" "%~dp0runtime\labo_deux_phases_20261215_200026\phase1\t061_1795824000000_1795831199999"
exit /b %errorlevel%
:carnets_cibles_telecharger
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_carnets_cibles_dot.py" --telecharger
exit /b %errorlevel%
:plan_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --plan
exit /b %errorlevel%
:coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py"
exit /b %errorlevel%
:reprise_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --reprise
exit /b %errorlevel%
:initialiser_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --initialiser
exit /b %errorlevel%
:lot_campagne_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --lot-campagne
exit /b %errorlevel%
:bougies_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --bougies
exit /b %errorlevel%
:profondeur_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --profondeur
exit /b %errorlevel%
:vague_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --vague
exit /b %errorlevel%
:ticks_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --ticks
exit /b %errorlevel%
:secours_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --secours
exit /b %errorlevel%
:funding_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --funding
exit /b %errorlevel%
:funding_mois_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --funding-mois
exit /b %errorlevel%
:leaders_coffre_github
"%~dp0tools\python\python.exe" -B "%~dp0tools\rattrapage_coffre_github.py" --leaders
exit /b %errorlevel%
:rattrapage_original
chcp 65001 >nul
title ALINA SMART FLOW - RATTRAPAGE (VOIE RAPIDE DU LABO)
rem ===================================================================================
rem  18/12/2026 - TOUT REPARER, TOUT RECUPERER, TOUT ENVOYER AU DEPOT PRIVE
rem  Florent : « RATTRAPAGE.cmd doit tout reparer tout recuperer et tout envoyer sur le prive pour le labo ».
rem  Le double-clic fait les 9 etapes du labo ci-dessous (inchangees : le labo n'attend rien de plus), PUIS :
rem    10/11 reparations : quarantaine (lignes ecartees a tort) et preuves de scellement (lignes absentes du coffre),
rem          puis scellement de ce qu'elles rendent ; magasins et catalogue du labo remis a jour. Elles etaient
rem          remises au passage complet du Certificateur (PERIME ci-dessous) ; la quarantaine a pris 9 h les
rem          12-13/12/2026, d'ou leur place APRES le labo.
rem    11/11 envoi au depot PRIVE GitHub (tools\labo_envoi_github.py, le meme envoi que le labo) : coffre scelle,
rem          telechargements des tiers, nos ticks. Chaque piece est verifiee par son empreinte ; rien ne part vers le
rem          depot public ; le retrait du disque n'a lieu que si une autorisation ecrite le permet, apres relecture
rem          d'un echantillon. Code 4 = un envoi tourne deja : il envoie ces memes donnees.
rem  Reste au passage complet du Certificateur : recensement de tout le projet, archives, archivage, compression.
rem ===================================================================================
rem  13/12/2026 - VOIE RAPIDE DU LABO
rem  Florent : « il faudrait que tu trouves une solution pour rattrapage cmd, Il faut vraiment que ce
rem  CMD rattrape absolument toutes les donnees qu'on a besoin pour le labo. Et on doit recuperer ces
rem  donnees ultra rapidement. Il doit forcement y avoir un moyen. »
rem
rem  MESURE sur le passage complet lance le 12/12/2026 a 14:19 : rattrapage 8 h 04, reparation de la
rem  quarantaine 9 h (pour 570 lignes TWAP), preuves 28 min, puis scellement de TOUT le projet (environ
rem  5 h pour 83 Go). Les donnees du labo attendaient donc environ 20 h avant d'entrer au coffre.
rem
rem  PAR DEFAUT, ce lanceur ne fait plus que ce qui amene des donnees au labo, dans cet ordre :
rem     1/9 rubans de collecte refaits d'un seul tenant s'ils sont trop morceles
rem     2/9 scellement TOUT DE SUITE de ce que les collecteurs ont deja pour le labo (fills, positions,
rem         carnets L2, bougies, funding...) : le labo repart sans attendre les heures de reseau
rem     3/9 rattrapage complet, jusqu'au bout : bougies, funding, contextes, trades, carnets des heures
rem         coupees, fills et mouvements des leaders, positions (sources publiques, lecture seule)
rem     4/9 sources externes gratuites
rem     5/9 scellement des familles du labo avec ce que le rattrapage a rendu
rem     6/9 scellement du reste de la collecte (cotations bbo, contextes, trades...), dans les dossiers de
rem         collecte seulement (runtime\data, runtime\history, runtime\research_lab\data), pas tout le projet
rem     7/9 telechargements (TELECHARGER_DONNEES, ajoute le 14/12/2026) et historique externe
rem     8/9 magasins du labo (derives)   9/9 catalogue du labo
rem  REMIS au passage complet du Certificateur (automatique, ou double-clic), jamais saute : reparation
rem  de la quarantaine, preuves, recensement de tout le projet, archives, archivage et compression.
rem  Le scelleur reste le seul juge : memes regles, memes identites, rien n'est scelle deux fois. Si le
rem  Certificateur scelle deja, le scelleur le dit et rend la main : c'est lui qui scellera ces donnees.
rem
rem     --complet       l'ancien comportement : le Certificateur entier (rattrapage puis tout)
rem     --plan          ce qui manque et ce que ca couterait, 0 requete, rien de scelle (inchange)
rem     --court/--long  comme avant : le Certificateur entier
rem ===================================================================================
rem  [TEXTE DU 1/12/2026 CI-DESSOUS - PERIME EN PARTIE LE 13/12/2026 : le defaut n'est plus le
rem   Certificateur entier ; le renvoi reste pour --complet, --plan, --court et --long]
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
set "A_MODE=RAPIDE"
set "A_BUDGET=--rattrapage-long"
set "A_PLAN="
for %%A in (%*) do (
  if /I "%%~A"=="--plan" (
    set "A_PLAN=--plan"
    set "A_MODE=COMPLET"
  )
  if /I "%%~A"=="--complet" set "A_MODE=COMPLET"
  if /I "%%~A"=="--court" (
    set "A_BUDGET="
    set "A_MODE=COMPLET"
  )
  if /I "%%~A"=="--long" (
    set "A_BUDGET=--rattrapage-tres-long"
    set "A_MODE=COMPLET"
  )
  if /I "%%~A"=="--help" goto :help
  if /I "%%~A"=="-h" goto :help
)
if /I "%A_MODE%"=="COMPLET" goto :complet

rem ----------------------------------------------------------------------- VOIE RAPIDE DU LABO
set "CV_ROOT=%~dp0"
set "CV_PYTHON="
set "CV_PY_ARGS="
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
  echo [NO_GO] Python 3 introuvable. Rien n'a ete lance, rien n'a ete scelle.
  set "RC=30"
  goto :fin_rapide_sortie
)
set "PYTHONUNBUFFERED=1"
rem Ce que le labo lit en premier : corpus Copy-Vault (fills_forward, position, book_l2), sorties du rattrapage
rem (fills_backfill, vault_ledger, position_rattrapee), prix et portage (candle, candle_comptant, funding_history),
rem photos des vaults et ordres des leaders (snapshot, leader_orders : magasins positions_vaults, ordres_leaders).
set "LABO_D_ABORD=fills_forward,position,book_l2,fills_backfill,vault_ledger,position_rattrapee,candle,candle_comptant,funding_history,snapshot,leader_orders"
set "RC_RATT=0"
set "RC_TEL=0"
set "RC_LABO=0"
set "RC_RESTE=0"
set "RC_DERIVES=0"
set "RC_CAT=0"
set "RC_REPAR=0"
set "RC_REPAR_SCEL=0"
set "RC_ENVOI=0"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" START preflight "voie-rapide-du-labo" ""
echo.
echo === RATTRAPAGE - VOIE RAPIDE DU LABO - PAPER / LECTURE SEULE ===
echo   Je rattrape tout ce que les sources peuvent rendre, puis je scelle d'abord ce que le labo lit.
echo   Ensuite je repare la quarantaine et les preuves, et j'envoie tout au depot PRIVE GitHub, verifie.
echo   Aucun ordre, aucune cle, aucune signature. Le reste attend le passage complet du Certificateur.
echo.

rem Jamais deux passages : un Certificateur (a la main ou celui de 6 h) ou un autre RATTRAPAGE qui tourne deja fait
rem ce travail ; en lancer un second doublerait la memoire et le disque pour rien. Si ce controle ne peut pas repondre,
rem on continue : les verrous du rattrapage, du scelleur et des magasins du labo empechent tout double ecrivain.
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_a_jour_automatique.py" --root "%CV_ROOT%." --en-cours
set "RC_X=!ERRORLEVEL!"
if "!RC_X!"=="3" (
  echo.
  echo [DEJA EN COURS] Un passage tourne deja ^(ci-dessus^) : il rattrape et scelle ces memes donnees.
  echo                 Rien n'a ete lance en double. Relance RATTRAPAGE.cmd quand il a fini.
  call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" EXIT completion "deja-en-cours" "3"
  set "RC=3"
  goto :fin_rapide_sortie
)
if not "!RC_X!"=="0" echo [AVERTISSEMENT] Controle de depart : code !RC_X! - je continue, les verrous protegent.
echo.
rem La meme fenetre de suivi que le Certificateur (barre de scellement en direct), sous la meme garde CV_NO_OPEN.
if /I not "%CV_NO_OPEN%"=="1" (
  if exist "%CV_ROOT%SUIVI_COFFRE.cmd" start "" cmd /c ""%CV_ROOT%SUIVI_COFFRE.cmd" --suivre-le-passage"
)

echo === 1/11 : rubans de collecte - refaits d'un seul tenant s'ils sont trop morceles ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\garde_morcellement.py" --root "%CV_ROOT%." --reparer
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT morcellement "garde_morcellement.py" "!RC_X!"
if not "!RC_X!"=="0" echo [AVERTISSEMENT] Garde du morcellement : code !RC_X! - on continue.
echo.

echo === 2/11 : je scelle TOUT DE SUITE ce que les collecteurs ont deja pour le labo ===
echo   Le labo n'attend pas les heures de rattrapage reseau pour repartir sur ses donnees.
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\sceller_coffre_local.py" --root "%CV_ROOT%." --famille "!LABO_D_ABORD!"
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT scellement-deja-collecte "sceller_coffre_local.py" "!RC_X!"
if not "!RC_X!"=="0" echo [AVERTISSEMENT] Premier scellement : code !RC_X! - je rattrape quand meme, puis je rescelle.
echo.

echo === 3/11 : rattrapage complet, jusqu'au bout - sources publiques, lecture seule ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\rattrapage_complet.py" --root "%CV_ROOT%." --jusqu-au-bout --sans-scellement --appel-par-certificateur
set "RC_RATT=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT rattrapage "rattrapage_complet.py" "!RC_RATT!"
if "!RC_RATT!"=="130" (
  echo [CTRL+C] Rattrapage arrete a ta demande. AUCUNE DONNEE PERDUE : l'etat est sauve apres chaque page ;
  echo          le prochain lancement reprend ici. Je scelle maintenant ce qui est deja la.
) else if "!RC_RATT!"=="3" (
  echo [DEJA EN COURS] Un autre rattrapage tourne : rien n'a ete relance ici. Je scelle ce qui est deja la.
  set "RC_RATT=0"
) else if not "!RC_RATT!"=="0" (
  echo [AVERTISSEMENT] Rattrapage incomplet, code !RC_RATT! - detail dans son bilan ci-dessus. Je scelle ce qui est la.
)
echo.

echo === 4/11 : sources externes gratuites ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_donnees_externes.py" --racine "%CV_ROOT%." --sans-scellement --appel-par-certificateur
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT donnees-externes "coffre_donnees_externes.py" "!RC_X!"
if not "!RC_X!"=="0" echo [AVERTISSEMENT] Sources externes : code !RC_X! - on continue.
echo.

echo === 5/11 : je scelle D'ABORD les familles que le labo lit - avec ce que le rattrapage a rendu ===
echo   !LABO_D_ABORD!
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\sceller_coffre_local.py" --root "%CV_ROOT%." --famille "!LABO_D_ABORD!"
set "RC_LABO=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT scellement-labo "sceller_coffre_local.py" "!RC_LABO!"
if not "!RC_LABO!"=="0" (
  echo [ARRET] Scellement des familles du labo : code !RC_LABO! - je ne scelle pas le reste ici.
  goto :catalogue_rapide
)
echo [OK] Scelleur termine sans erreur pour les familles du labo. Si une autre certification tournait deja,
echo      il l'a ecrit juste au-dessus : c'est elle qui scelle ces donnees.
echo.

echo === 6/11 : je scelle le reste de la collecte - dossiers de collecte seulement, pas tout le projet ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\sceller_coffre_local.py" --root "%CV_ROOT%."
set "RC_RESTE=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT scellement-reste "sceller_coffre_local.py" "!RC_RESTE!"
if not "!RC_RESTE!"=="0" echo [ARRET] Scellement du reste de la collecte : code !RC_RESTE!.
echo.

echo === 7/11 : telechargements et historique externe ===
rem 14/12/2026 - Florent : « tu me confirmes que rattrapage telecharge toutes les donnees manquantes ? ». Jusque-la
rem   NON : ce lanceur n'admettait que ce que TELECHARGER_DONNEES.cmd avait DEJA telecharge. Il telecharge maintenant
rem   lui-meme (tools\telecharger_donnees.py, tous les jobs, budgets par defaut : fills SQD et Hydromancer,
rem   ProbioticFarmer, carnets et trades CryptoHFTData, carnets gionuibk, photo des positions et positions prouvees
rem   par les fills, stats, contexte, Binance, Chainticks), APRES les scellements du labo (le labo n'attend pas ces
rem   heures de reseau) et AVANT l'admission au coffre ci-dessous. Code 2 = une fenetre TELECHARGER_DONNEES ou
rem   LANCER_COLLECTEURS tient deja le verrou : elle telecharge ces memes donnees, pas une deuxieme fois ici.
echo   Telechargements publics verifies - lecture seule, aucune cle : fills SQD et Hydromancer, ProbioticFarmer,
echo   carnets et trades CryptoHFTData, carnets gionuibk, photo et reconstruction des positions, contexte.
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\telecharger_donnees.py" --racine "%CV_ROOT%."
set "RC_TEL=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT telechargements "telecharger_donnees.py" "!RC_TEL!"
if "!RC_TEL!"=="2" (
  echo [DEJA EN COURS] Une fenetre de telechargement tient deja le verrou : elle telecharge ces memes donnees.
  echo                 Ce qu'elle a deja verifie entre au coffre juste apres.
  set "RC_TEL=0"
) else if not "!RC_TEL!"=="0" (
  echo [AVERTISSEMENT] Telechargements : code !RC_TEL! - les sources en echec sont nommees ci-dessus ; les autres continuent.
)
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\cryptohftdata_compacteur.py" --root "%CV_ROOT%."
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT externes "cryptohftdata_compacteur.py" "!RC_X!"
if not "!RC_X!"=="0" echo [AVERTISSEMENT] Historique externe : code !RC_X! - on continue.
rem 13/12/2026 : ce que TELECHARGER_DONNEES.cmd a telecharge et verifie (runtime\history\telechargements) entre au
rem coffre ici aussi : empreinte recalculee, lien dans le tiroir EXTERNE. Jamais pendant un passage du Certificateur :
rem le controle de depart ci-dessus a deja rendu la main si un passage tournait.
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_externe_telechargements.py" --racine "%CV_ROOT%."
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT telechargements-admis "coffre_externe_telechargements.py" "!RC_X!"
if not "!RC_X!"=="0" echo [AVERTISSEMENT] Admission des telechargements : code !RC_X! - les refus sont nommes ci-dessus.
echo.

if not "!RC_RESTE!"=="0" goto :catalogue_rapide
echo === 8/11 : magasins du labo - cotations, flux, contextes, evenements ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_derives.py" --root "%CV_ROOT%." --jusqu-au-bout
set "RC_DERIVES=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT derives "coffre_derives.py" "!RC_DERIVES!"
if not "!RC_DERIVES!"=="0" echo [AVERTISSEMENT] Magasins du labo : code !RC_DERIVES!.
echo.

:catalogue_rapide
echo === 9/11 : catalogue du labo - ce qui est au coffre, pour le labo ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\catalogue_labo.py" --root "%CV_ROOT%."
set "RC_CAT=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT catalogue "catalogue_labo.py" "!RC_CAT!"
if not "!RC_CAT!"=="0" echo [ERREUR] Catalogue du labo : code !RC_CAT!.
echo.

rem 18/12/2026 - Florent : « RATTRAPAGE.cmd doit tout reparer tout recuperer et tout envoyer sur le prive pour le
rem labo ». Les reparations du passage complet (etapes 1.2 et 1.3 du Certificateur) se font ici, APRES le labo : la
rem quarantaine a pris 9 h les 12-13/12. Elles preparent sans sceller ; le scelleur scelle juste apres, puis les
rem magasins et le catalogue du labo sont remis a jour. Si un scellement a echoue plus haut, ce qu'elles rendent
rem attend en transit le prochain passage. Jamais bloquantes : une anomalie est dite, le passage continue.
echo === 10/11 : reparations - quarantaine et preuves de scellement, puis scellement de ce qu'elles rendent ===
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\reparer_quarantaine.py" --racine "%CV_ROOT%." --sans-scellement
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT quarantaine "reparer_quarantaine.py" "!RC_X!"
if not "!RC_X!"=="0" (
  echo [AVERTISSEMENT] Quarantaine : code !RC_X! - detail ci-dessus ; on continue.
  set "RC_REPAR=!RC_X!"
)
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\prouver_scellement.py" --racine "%CV_ROOT%." --sans-scellement
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT preuves "prouver_scellement.py" "!RC_X!"
if not "!RC_X!"=="0" (
  echo [AVERTISSEMENT] Preuves de scellement : code !RC_X! - detail ci-dessus ; on continue.
  set "RC_REPAR=!RC_X!"
)
if not "!RC_LABO!"=="0" goto :reparations_en_transit
if not "!RC_RESTE!"=="0" goto :reparations_en_transit
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\sceller_coffre_local.py" --root "%CV_ROOT%."
set "RC_REPAR_SCEL=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT scellement-reparations "sceller_coffre_local.py" "!RC_REPAR_SCEL!"
if not "!RC_REPAR_SCEL!"=="0" (
  echo [ARRET] Scellement de ce que les reparations ont rendu : code !RC_REPAR_SCEL!.
  goto :envoi_prive
)
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_derives.py" --root "%CV_ROOT%." --jusqu-au-bout
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT derives-reparations "coffre_derives.py" "!RC_X!"
if not "!RC_X!"=="0" (
  echo [AVERTISSEMENT] Magasins du labo apres les reparations : code !RC_X!.
  set "RC_DERIVES=!RC_X!"
)
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\catalogue_labo.py" --root "%CV_ROOT%."
set "RC_X=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT catalogue-reparations "catalogue_labo.py" "!RC_X!"
if not "!RC_X!"=="0" (
  echo [ERREUR] Catalogue du labo apres les reparations : code !RC_X!.
  set "RC_CAT=!RC_X!"
)
goto :envoi_prive

:reparations_en_transit
echo [ARRET] Un scellement a echoue plus haut : ce que les reparations ont rendu attend en transit le prochain passage.

:envoi_prive
echo.
echo === 11/11 : envoi au depot PRIVE GitHub - coffre, telechargements des tiers, nos ticks ===
echo   Le meme envoi que le labo : chaque piece est verifiee par son empreinte, rien ne part vers le depot public.
echo   Retrait du disque seulement si une autorisation ecrite le permet, apres relecture d'un echantillon.
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\labo_envoi_github.py" --racine "%CV_ROOT%."
set "RC_ENVOI=!ERRORLEVEL!"
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" RESULT envoi-depot-prive "labo_envoi_github.py" "!RC_ENVOI!"
if "!RC_ENVOI!"=="4" (
  echo [DEJA EN COURS] Un envoi vers GitHub tourne deja : il envoie ces memes donnees au depot prive.
  set "RC_ENVOI=0"
) else if not "!RC_ENVOI!"=="0" (
  echo [AVERTISSEMENT] Envoi au depot prive : code !RC_ENVOI! - detail ci-dessus ; le prochain envoi reprend.
)
echo.

set "RC=0"
if not "!RC_ENVOI!"=="0" set "RC=!RC_ENVOI!"
if not "!RC_REPAR!"=="0" set "RC=!RC_REPAR!"
if not "!RC_TEL!"=="0" set "RC=!RC_TEL!"
if not "!RC_RATT!"=="0" set "RC=!RC_RATT!"
if not "!RC_DERIVES!"=="0" set "RC=!RC_DERIVES!"
if not "!RC_CAT!"=="0" set "RC=!RC_CAT!"
if not "!RC_REPAR_SCEL!"=="0" set "RC=!RC_REPAR_SCEL!"
if not "!RC_RESTE!"=="0" set "RC=!RC_RESTE!"
if not "!RC_LABO!"=="0" set "RC=!RC_LABO!"
if "!RC!"=="0" (
  echo [OK] Termine : tout ce que les sources rendent est rattrape et repare, les donnees du labo sont scellees
  echo      au coffre, et ce qui manquait en ligne est envoye au depot prive GitHub, chaque piece verifiee.
) else (
  echo [INCOMPLET] Code !RC! : le detail est dans les etapes ci-dessus. Ce qui a ete scelle reste valide ;
  echo             relancer reprend la ou on s'est arrete.
)
echo   Reste pour le passage complet du Certificateur : recensement de tout le projet, archives, archivage et
echo   compression. Rien n'y est perdu, c'est seulement remis a plus tard.
call "%CV_ROOT%tools\launcher_log.cmd" "RATTRAPAGE" EXIT completion "voie-rapide-du-labo" "!RC!"

:fin_rapide_sortie
echo.
echo Fermez cette fenetre, ou relancez pour continuer a creuser.
if /I not "%CV_NO_PAUSE%"=="1" pause >nul
endlocal & exit /b %RC%

:complet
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
echo Usage : RATTRAPAGE.cmd [--complet] [--plan] [--court] [--long]
echo   (defaut)  13/12/2026 : VOIE RAPIDE DU LABO - rattrapage complet, puis scellement des familles du labo
echo             d'abord, puis du reste de la collecte, magasins et catalogue du labo. Quarantaine, preuves,
echo             recensement, archivage et compression : au passage complet du Certificateur.
echo             18/12/2026 : quarantaine et preuves PERIMEES ci-dessus - le double-clic REPARE aussi
echo             ^(quarantaine, preuves^), scelle ce qui est repare, remet le labo a jour, puis ENVOIE tout
echo             au depot PRIVE GitHub ^(coffre, telechargements, nos ticks ; empreintes verifiees^).
echo             14/12/2026 : l'etape 7 TELECHARGE aussi ^(TELECHARGER_DONNEES : fills SQD et Hydromancer,
echo             CryptoHFTData, gionuibk, positions...^), puis fait entrer au coffre ce qui est verifie.
echo   Les options ci-dessous renvoient au Certificateur Coffre Fort.cmd entier, comme avant :
echo   --complet 6 h de rattrapage, puis certification du projet entier - l'ancien defaut
echo   --plan    affiche ce qui manque et ce que ca couterait, puis s'arrete (0 requete, rien de scelle)
echo   --court   40 min de rattrapage (le budget par defaut du Certificateur), puis certification
echo   --long    12 h de rattrapage, puis certification
endlocal & exit /b 0
