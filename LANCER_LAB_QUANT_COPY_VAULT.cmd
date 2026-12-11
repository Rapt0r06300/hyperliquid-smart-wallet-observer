@echo off
setlocal EnableExtensions EnableDelayedExpansion
call "%~dp0tools\launcher_lifecycle.cmd" --scope "LANCER_LAB_QUANT_COPY_VAULT" --launcher "%~f0"
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONPATH=%~dp0src;%~dp0;%~dp0tools"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "HL_ENABLE_MAINNET_EXECUTION=0"
set "HL_ENABLE_TESTNET_EXECUTION=0"
set "REAL_MAINNET_TRADING=false"
set "TESTNET_ONLY=true"
set "ALINA_QUANT_CPU_PERCENT=60"
rem Plafond mesure: 4 workers max evite la contention disque/import sous Windows.
set "ALINA_QUANT_MAX_WORKERS=4"
rem Audit SAFE: 4 lectures SHA-256 exactes en parallele, sans reutiliser de cache metadata.
set "ALINA_QUANT_HASH_WORKERS=4"

set "ALINA_LAB_MODE=%~1"
rem 11/12/2026 - Florent : "Met le a la racine mais on avait deja un labo". UN SEUL labo a la racine : le double-clic
rem   lance le PILOTE AUTONOME (il gere tout seul et s'adapte a la RAM ; avant : safe, qui charge ~16 Go d'un bloc).
rem   Le moteur en continu reste disponible par son nom : LANCER_LAB_QUANT_COPY_VAULT.cmd safe
if not defined ALINA_LAB_MODE set "ALINA_LAB_MODE=autonome"
set "ALINA_LAUNCH_RUN_ID=%DATE%_%TIME%_%RANDOM%_%RANDOM%"
set "ALINA_LAUNCH_MODE=%ALINA_LAB_MODE%"
set "ALINA_LAUNCH_PYTHON=unresolved"
set "ALINA_LAUNCH_OUTPUT_LOG=runtime/logs/launchers/LANCER_LAB_QUANT_COPY_VAULT.log"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" START preflight "mode-selected" ""
echo.
echo ================================================================
echo   ALINA SMART FLOW - COPY-VAULT LAB
echo   Double clic : le LABO AUTONOME - il gere tout seul et s'adapte a la RAM
echo   Ou il en est : runtime\labo_autonome\OU_EN_EST_LE_LABO.txt
echo   Arret propre : creer runtime\labo_autonome\ARRET.txt (ou fermer cette fenetre)
echo   Modes : autonome (defaut, il gere tout seul) / safe (moteur en continu) / once (un passage) / deux-phases (rejeu complet, reprise automatique) / tranches / tranches-plan / copiabilite / tests / preflight / research / legacy
echo   tranches : le meme moteur, tranche par tranche - peu de memoire, tourne a cote des collecteurs, reprend par son journal
echo   copiabilite : que reste-t-il au copieur apres observation et couts ? [coffre LOCAL, exploratoire]
echo   PAPER / READ-ONLY - aucun ordre, aucune collecte
echo ================================================================
echo.

set "ALINA_LAB_PYTHON="
set "ALINA_LAB_PY_ARGS="
if exist "%~dp0tools\python\python.exe" set "ALINA_LAB_PYTHON=%~dp0tools\python\python.exe"
if not defined ALINA_LAB_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "ALINA_LAB_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined ALINA_LAB_PYTHON (
  where py >nul 2>nul
  if not errorlevel 1 (
    set "ALINA_LAB_PYTHON=py"
    set "ALINA_LAB_PY_ARGS=-3"
  )
)
if defined ALINA_LAB_PYTHON set "ALINA_LAUNCH_PYTHON=%ALINA_LAB_PYTHON% %ALINA_LAB_PY_ARGS%"
if not defined ALINA_LAB_PYTHON (
  echo [ERREUR] Python 3 introuvable; aucun telechargement automatique.
  set "RC=30"
  goto :done
)

rem --- GARDE MEMOIRE (1/12/2026). Mesure : en mode once, a cote des collecteurs, la premiere etude a pris 4,65 Go
rem     en 45 s et la memoire libre de la machine est tombee a 0,0 Go. Le garde surveille CETTE fenetre : sous son
rem     seuil de memoire libre, il arrete l'etape lourde du labo, jamais autre chose, et le lanceur le dit a la fin.
rem     2/12/2026, mode autonome : le garde s'ADAPTE (pause et memoire rendue au lieu d'un arret), ses seuils suivent la RAM.
if /I "%ALINA_LAB_MODE%"=="autonome" set "ALINA_LAB_GARDE_ADAPTE=1"
set "ALINA_LAB_GARDE_MARQUEUR=%TEMP%\alina_lab_garde_%RANDOM%%RANDOM%.txt"
call "%~dp0tools\garde_memoire_labo.cmd" "%ALINA_LAB_GARDE_MARQUEUR%"

call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" START mode-dispatch "dispatching-lab-mode" ""

"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\cmd_progress.py" start > "%TEMP%\alina_cmd_start.tmp" 2>nul
set /p ALINA_CMD_START=<"%TEMP%\alina_cmd_start.tmp"
if /I "%ALINA_LAB_MODE%"=="tests" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "tests; report=tools/alina_quant_lab_console.py" ""
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% -c "import pytest, typer" >nul 2>nul
  if errorlevel 1 (
    echo [ERREUR] Installez les dependances: py -3 -m pip install -e ".[dev]"
    set "RC=31"
    goto :done
  )
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% -c "import xdist" >nul 2>nul
  if errorlevel 1 echo [INFO] xdist absent, tests en serie.
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\alina_quant_lab_console.py"
) else if /I "%ALINA_LAB_MODE%"=="preflight" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "preflight; report=tools/alina_quant_lab_console.py" ""
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\alina_quant_lab_console.py" --preflight-only
) else if /I "%ALINA_LAB_MODE%"=="legacy" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "legacy-local-economic; report=tools/alina_quant_lab_console.py" ""
  rem Preserve the Codex/Claude local economic laboratory as explicit opt-in.
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% -c "import pydantic, pytest, typer" >nul 2>nul
  if errorlevel 1 (
    echo [NO_GO] Installez les dependances du laboratoire local : py -3 -m pip install -e ".[dev]"
    set "RC=31"
    goto :done
  )
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\alina_quant_lab_console.py" --legacy-local-economic
) else if /I "%ALINA_LAB_MODE%"=="research" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "research; workspace-path-redacted" ""
  if "%~2"=="" (
    echo [ERREUR] Indiquez le chemin du workspace FULL/COLD en deuxieme argument.
    set "RC=2"
    goto :done
  )
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\alina_quant_lab_console.py" --research --dataset-root "%~2"
) else if /I "%ALINA_LAB_MODE%"=="copiabilite" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "copiabilite; multiple-offline-studies" ""
  rem Etude hors ligne sur le coffre LOCAL : verdicts exploratoires + besoins transmis aux collecteurs.
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py"
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-base" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem Portefeuilles OBSERVES des vaults [instantanes certifies] puis historique reconstruit [backfill].
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --positions
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-positions" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --retrospectif
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-retrospectif" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem Meme etude sur 208 jours de prix horaires [douze fois plus d'histoire que les bougies 5 min].
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --retrospectif --bougies 1h
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-retrospectif-1h" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem Etude d'evenements : les ouvertures AGRESSIVES des leaders gardent-elles une valeur apres observation ?
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --ouvertures
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-openings" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem Ordres en attente des leaders : quelle part de leurs executions etait visible a l'avance ?
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --ordres
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-orders" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem Persistance des leaders : le classement passe d'un vault predit-il son rendement suivant ?
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --persistance
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-persistence" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem 26/11/2026 : portage couvert sur funding (short perp + comptant ailleurs), rouvert en recherche PAPER.
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --portage
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-portage" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem 27/11/2026 : moteur de decouverte CopyVault -- banc a verite connue (la methode ne change que si elle decouvre
  rem mieux sans faux gagnants), campagne (cellules pre-enregistrees, DSR + PBO, au plus 5 gels), suivi PAPER des gels.
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\decouverte_copyvault.py"
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-decouverte" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem Compte PAPER de 350 USD tenant le portefeuille observe d'un leader : frais, ecart, funding,
  rem ordre minimal de 10 USD, delai - et ce que coute chaque friction.
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --replication-350
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-replication-350" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
  rem Plan de recherche : quelle hypothese regarder ensuite, et combien de jours de donnees lui manquent.
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py" --plan
set "STEP_RC=!ERRORLEVEL!"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "copiabilite-plan" "!STEP_RC!"
if not "!STEP_RC!"=="0" (set "RC=!STEP_RC!" & goto :done)
) else if /I "%ALINA_LAB_MODE%"=="deux-phases" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "two-phase-replay" ""
  call :two_phase_replay
) else if /I "%ALINA_LAB_MODE%"=="tranches" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "sliced-replay" ""
  call :sliced_replay
) else if /I "%ALINA_LAB_MODE%"=="tranches-plan" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "sliced-replay-plan-only" ""
  call :sliced_replay --plan-seulement
) else if /I "%ALINA_LAB_MODE%"=="autonome" (
  rem PILOTE AUTONOME - 2/12/2026 : il enchaine seul les lots du moteur, les juges des tests en avant et la
  rem preparation d un corpus neuf quand le coffre a fini ; il dit ou il en est dans runtime\labo_autonome.
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "autonomous-pilot" ""
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\labo_autonome.py" "%~dp0."
) else if /I "%ALINA_LAB_MODE%"=="safe" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "safe-research" ""
  rem Etude consultative : son resultat est journalise sans masquer le resultat du moteur principal.
  call :optional_copiability
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\alina_quant_lab_console.py" --safe-research
) else if /I "%ALINA_LAB_MODE%"=="once" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-mode "safe-research-once" ""
  call :optional_copiability
  "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\alina_quant_lab_console.py" --safe-research --once
) else (
  echo [ERREUR] Mode inconnu: %ALINA_LAB_MODE% [safe, once, autonome, deux-phases, tranches, tranches-plan, copiabilite, tests, preflight, research, legacy]
  set "RC=2"
  goto :done
)
set "RC=%ERRORLEVEL%"
:done
if defined ALINA_LAB_GARDE_MARQUEUR call "%~dp0tools\garde_memoire_labo.cmd" rapport "%ALINA_LAB_GARDE_MARQUEUR%"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" EXIT completion "launcher-finished" "%RC%"
echo.
"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\cmd_progress.py" elapsed
if "%RC%"=="0" (
  echo [FIN] Commande executee; seuls les rapports economiques determinent le resultat.
) else if "%RC%"=="130" (
  echo [ARRET] CTRL+C pris en compte. Essais complets et candidats geles conserves; rapport final ecrit.
) else (
  echo [NO_GO] Code %RC%. Aucune rentabilite n'est prouvee.
)
if /I not "%ALINA_QUANT_NO_PAUSE%"=="1" pause
endlocal & exit /b %RC%

:optional_copiability
if /I "%ALINA_LAB_COPIABILITE%"=="0" (
  call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "optional-copiability-skipped-by-config" "0"
  exit /b 0
)
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" STEP lab-step "optional-copiability-study" ""
"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\etude_copiabilite.py"
set "OPTIONAL_RC=%ERRORLEVEL%"
call "%~dp0tools\launcher_log.cmd" "LANCER_LAB_QUANT_COPY_VAULT" RESULT lab-step "optional-copiability-study" "%OPTIONAL_RC%"
exit /b %OPTIONAL_RC%

:two_phase_replay
rem REJEU COPY-VAULT EN DEUX PHASES (1/12/2026). Le seul chemin du labo qui rend un verdict a cote des collecteurs :
rem preparer les tranches depuis le coffre (phase 1), puis explorer UNE fois l'ensemble (phase 2).
rem   - Le dossier du rejeu est choisi par l'outil : le plus recent sans resultat et de la meme demande, sinon un neuf.
rem   - ALINA_LAB_2P_DEPUIS=AAAA-MM-JJ : ne rejouer qu'a partir de ce jour UTC (corpus de replication).
rem   - ALINA_LAB_2P_NEUF=1 : toujours un dossier neuf (2/12/2026 : quand le coffre s'est rempli depuis le dernier
rem     rejeu, reprendre l'ancien dossier reprendrait aussi son ancien plan de tranches).
rem   - Quand la memoire manque, le garde arrete l'etape (code 15) ou l'outil confirme le manque de RAM (code 33) : on ATTEND que
rem     la memoire revienne et on REPREND, sans rien demander. Les collecteurs passent d'abord.
rem   - Le dossier est lu dans un fichier : un for /f couperait le chemin de python.exe au premier espace.
set "ALINA_LAB_2P_FICHIER=%TEMP%\alina_lab_2p_%RANDOM%%RANDOM%.txt"
set "ALINA_LAB_2P_OPTION_NEUF="
if "%ALINA_LAB_2P_NEUF%"=="1" set "ALINA_LAB_2P_OPTION_NEUF=--neuf"
"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\labo_deux_phases.py" "%~dp0." --dossier-du-rejeu "%ALINA_LAB_2P_FICHIER%" --depuis-utc "%ALINA_LAB_2P_DEPUIS%" %ALINA_LAB_2P_OPTION_NEUF%
if errorlevel 1 exit /b 2
set "ALINA_LAB_2P="
set /p ALINA_LAB_2P=<"%ALINA_LAB_2P_FICHIER%"
del /f /q "%ALINA_LAB_2P_FICHIER%" >nul 2>nul
if not defined ALINA_LAB_2P exit /b 2
echo   Dossier du rejeu : %ALINA_LAB_2P%
set /a ALINA_LAB_2P_TOURS=0
:two_phase_prepare
"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\garde_memoire_labo.py" --attendre-go 4.5 --max-min 15
set "ALINA_LAB_GARDE_RC=%ERRORLEVEL%"
if not "%ALINA_LAB_GARDE_RC%"=="0" (
    echo [REFUS] Garde memoire : preparation non lancee ^(code %ALINA_LAB_GARDE_RC%^).
    exit /b %ALINA_LAB_GARDE_RC%
)
if not exist "%ALINA_LAB_2P%\plan_tranches.json" "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\conduire_labo_par_tranches.py" "%~dp0." --depuis-le-coffre --depuis-utc "%ALINA_LAB_2P_DEPUIS%" --sortie "%ALINA_LAB_2P%\plan_tranches.json"
if not exist "%ALINA_LAB_2P%\plan_tranches.json" (
  echo [MORE_DATA] Plan de tranches indisponible : rien a rejouer. Pas de relance memoire.
  exit /b 34
)
set "ALINA_LAB_INDEX_OPTION="
if "%ALINA_LAB_INDEX_CARNETS%"=="1" set "ALINA_LAB_INDEX_OPTION=--index-carnets"
start "" /B /LOW /WAIT "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\labo_deux_phases.py" "%~dp0." --phase 1 --contrat-lanceur %ALINA_LAB_INDEX_OPTION% --plan "%ALINA_LAB_2P%\plan_tranches.json" --sortie "%ALINA_LAB_2P%\phase1" --journal "%ALINA_LAB_2P%\phase1.log"
set "ALINA_LAB_2P_RC=%ERRORLEVEL%"
if "%ALINA_LAB_2P_RC%"=="0" goto :two_phase_explore
if not "%ALINA_LAB_2P_RC%"=="33" if not "%ALINA_LAB_2P_RC%"=="15" exit /b %ALINA_LAB_2P_RC%
set /a ALINA_LAB_2P_TOURS+=1
if %ALINA_LAB_2P_TOURS% GEQ 6 (
  echo [MORE_DATA] Preparation interrompue 6 fois par manque de memoire : abandon. Rien n'est perdu, relancer plus tard.
  exit /b 3
)
echo [PAUSE MEMOIRE] Preparation interrompue pour proteger les collecteurs. Reprise automatique des que la memoire revient.
goto :two_phase_prepare
:two_phase_explore
set /a ALINA_LAB_2P_ESSAIS=0
:two_phase_explore_tour
"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\garde_memoire_labo.py" --attendre-go 6.0 --max-min 15
set "ALINA_LAB_GARDE_RC=%ERRORLEVEL%"
if not "%ALINA_LAB_GARDE_RC%"=="0" (
    echo [REFUS] Garde memoire : exploration non lancee ^(code %ALINA_LAB_GARDE_RC%^).
    exit /b %ALINA_LAB_GARDE_RC%
)
start "" /B /LOW /WAIT "%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\labo_deux_phases.py" "%~dp0." --phase 2 --contrat-lanceur --cerveau --plan "%ALINA_LAB_2P%\plan_tranches.json" --sortie "%ALINA_LAB_2P%\phase1" --espace "%ALINA_LAB_2P%" --resultats "%ALINA_LAB_2P%\RESULTATS_PHASE2.jsonl" --journal "%ALINA_LAB_2P%\phase2.log"
set "ALINA_LAB_2P_RC=%ERRORLEVEL%"
if not "%ALINA_LAB_2P_RC%"=="15" exit /b %ALINA_LAB_2P_RC%
set /a ALINA_LAB_2P_ESSAIS+=1
if %ALINA_LAB_2P_ESSAIS% GEQ 3 (
  echo [MORE_DATA] Exploration arretee 3 fois par le garde memoire : le corpus ne tient pas a cote des collecteurs.
  exit /b 3
)
echo [PAUSE MEMOIRE] Exploration interrompue pour proteger les collecteurs. Nouvel essai des que la memoire revient.
goto :two_phase_explore_tour

:sliced_replay
rem --- REJEU PAR TRANCHES - 1/12/2026. Le mode once charge tout le corpus d'un bloc, 16 Go de pic : a cote des
rem     collecteurs, le garde memoire l'arrete. Ce mode fait tourner le MEME moteur tranche par tranche avec
rem     conduire_labo_par_tranches.py - 0,4 Go mesures - sur le dernier espace de travail materialise, et reprend
rem     ou il s'etait arrete grace a son journal. Sans espace de travail : MORE_DATA, jamais un succes.
set "ALINA_LAB_WS="
for /f "delims=" %%D in ('dir /b /ad /o-n "%~dp0runtime\labo_tranches_*" 2^>nul') do if not defined ALINA_LAB_WS set "ALINA_LAB_WS=%~dp0runtime\%%D\workspace"
if not defined ALINA_LAB_WS (
  echo [MORE_DATA] Aucun espace de travail materialise sous runtime\labo_tranches_* : rien a rejouer par tranches.
  exit /b 3
)
set "ALINA_LAB_TRANCHES=%~dp0runtime\reports\copy_vault_quant_lab\tranches"
if not exist "%ALINA_LAB_TRANCHES%" mkdir "%ALINA_LAB_TRANCHES%"
echo Espace de travail  : %ALINA_LAB_WS%
echo Journal de reprise : %ALINA_LAB_TRANCHES%\JOURNAL.jsonl
"%ALINA_LAB_PYTHON%" %ALINA_LAB_PY_ARGS% "%~dp0tools\conduire_labo_par_tranches.py" "%ALINA_LAB_WS%" --budget 300000 %~1 --journal "%ALINA_LAB_TRANCHES%\JOURNAL.jsonl" --sortie "%ALINA_LAB_TRANCHES%\AGREGAT.json"
exit /b %ERRORLEVEL%
