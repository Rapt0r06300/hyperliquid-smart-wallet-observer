@echo off
setlocal enableextensions enabledelayedexpansion
call "%~dp0tools\launcher_lifecycle.cmd" --scope "CERTIFICATEUR_COFFRE" --launcher "%~f0"
chcp 65001 >nul
title ALINA SMART FLOW - CERTIFIER COFFRE-FORT
set "CV_ROOT=%~dp0"
set "ALINA_LAUNCH_RUN_ID=%DATE%_%TIME%_%RANDOM%_%RANDOM%"
set "ALINA_LAUNCH_MODE=certificate-all"
set "ALINA_LAUNCH_PYTHON=unresolved"

rem --- Resolution de Python ---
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
set "ALINA_LAUNCH_PYTHON=%CV_PYTHON% %CV_PY_ARGS%"
set "ALINA_LAUNCH_OUTPUT_LOG=runtime/coffre_certifie/CERTIF_JOURNAL.jsonl"
set "PYTHONUNBUFFERED=1"
if not defined CV_PYTHON (
  set "ALINA_LAUNCH_PYTHON=unresolved"
  call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" EXIT preflight "python-3-not-found" "30"
  echo [NO_GO] Python 3 introuvable. Aucune certification n'a ete lancee.
  endlocal & exit /b 30
)

rem --- Arguments : (defaut) zones de collecte + archives ; l'audit recense aussi les magasins physiques et le catalogue SAFE ---
rem     RATTRAPAGE (15/11/2026) : par defaut, le certificateur COMPLETE les donnees avant de les
rem     sceller. Scelle-t-on un coffre a moitie rempli alors qu'une requete publique suffisait a
rem     le remplir ? Non : certifier n'est pas qu'un tampon, c'est la garantie que le labo lira
rem     TOUT ce qui etait disponible. --sans-rattrapage retrouve l'ancien comportement.
rem
rem     FUSION DU 1/12/2026 (Florent : « le fusionner, mettre rattrapage dans certificateur ») : RATTRAPAGE.cmd n'est
rem     plus qu'un renvoi vers ce lanceur. UN SEUL lanceur, UN SEUL ordre, toujours le meme :
rem       1/5 COMPLETER    bougies et funding manquants (requetes publiques, une tache a la fois, garde memoire)
rem       1bis PUBLIER     le code sur GitHub (POUSSER-GITHUB) PUIS AlinaSync : recu SAFE frais avant de sceller
rem       2/5 CERTIFIER    verifier, sceller dans le coffre, compresser les rubans figes (sans perte, verifie)
rem       3/5 EXTERNES     CryptoHFTData : certification EXTERNE et compression sans perte (jamais SAFE)
rem       4/5 CATALOGUE    ou est chaque donnee du coffre et comment le labo la lit
rem       5/5 PLAN         decoupage du prochain rejeu du labo (lu dans l'index, le labo n'est PAS lance)
rem     Pourquoi cet ordre : on ne scelle pas avant d'avoir complete (sinon le coffre fige un trou), on ne catalogue
rem     pas avant d'avoir scelle (le scellement reconstruit l'index), on n'annonce pas un plan sur un coffre perime.
rem     Avant la fusion, un rattrapage lance seul laissait ses donnees dans runtime\data « jusqu'a leur certification
rem     manuelle » : le 1/12, les bougies du coffre s'arretaient au 28/11 et le suivi du compte PAPER n'avancait plus.
set "MODE=--tout"
set "ARCHIVES=--archives"
set "RESET="
set "RATTRAPAGE=1"
set "RATTRAPAGE_BUDGET=2400"
set "RC_RATT=0"
set "RC_CAT=0"
set "PLAN_SEUL="
set "PUBLIER=1"
set "RC_PUB=NON_DEMANDE"
set "RC_ALINA=NON_DEMANDE"
if "%CV_SANS_PUBLICATION%"=="1" set "PUBLIER="
for %%A in (%*) do (
  if /I "%%~A"=="--data" (
    set "MODE="
    set "ARCHIVES="
  )
  if /I "%%~A"=="--reset" set "RESET=--reset-affichage"
  if /I "%%~A"=="--sans-rattrapage" set "RATTRAPAGE="
  if /I "%%~A"=="--sans-publication" set "PUBLIER="
  if /I "%%~A"=="--rattrapage-long" set "RATTRAPAGE_BUDGET=21600"
  if /I "%%~A"=="--rattrapage-tres-long" set "RATTRAPAGE_BUDGET=43200"
  if /I "%%~A"=="--plan" set "PLAN_SEUL=--plan"
  if /I "%%~A"=="--help" goto :help
  if /I "%%~A"=="-h" goto :help
)

echo.
echo === Certification du coffre-fort "donnees certifiees" (tier LOCAL) ===
if defined MODE (echo   Source : zones de collecte et archives ; inventaire physique des magasins + verification du catalogue SAFE) else (echo   Source : runtime\data uniquement ; l'audit des magasins reste complet)
if defined RESET echo   ATTENTION --reset : vide les rubans vivants apres scellage verifie ; ne touche pas seulement a l'affichage.
if defined RATTRAPAGE (
  echo   Rattrapage : OUI - les donnees sont COMPLETEES avant d'etre scellees ^(budget %RATTRAPAGE_BUDGET% s^)
) else (
  echo   Rattrapage : non ^(--sans-rattrapage^) - on scelle ce qui est deja la
)
if defined PUBLIER (
  echo   Publication : OUI - code publie sur GitHub puis AlinaSync, AVANT le scellement ^(gardes : labo arrete, 4 Go libres^)
) else (
  echo   Publication : non ^(--sans-publication^) - le recu AlinaSync actuel est garde
)
echo   PAPER / LECTURE SEULE sur les marches : requetes publiques candleSnapshot et fundingHistory. L'etape 1bis publie
echo   le CODE sur GitHub ^(jamais de force, reset ni suppression^) et telecharge le SAFE ^(AlinaSync^). Aucun ordre.
echo   Ordre : 1 completer - 1bis publier le code puis AlinaSync - 2 certifier et sceller - 3 sources externes - 4 catalogue du labo - 5 plan du labo
echo.
call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" START preflight "certification-request" ""

rem Ouvre l'ecran de suivi (%% avancement, debit, ETA) dans une fenetre separee.
rem
rem Ouvre l'ecran de suivi (%% avancement, debit, ETA) dans une fenetre separee.
rem
rem CV_NO_OPEN : la MEME garde que RAPPORT-COLLECTEURS.cmd applique deja (20/11/2026). Pour
rem un humain cette fenetre est utile ; pour un harnais non interactif elle est nuisible deux
rem fois : elle s ouvre sur le bureau sans que personne l ait demandee, et la console fille
rem HERITE du tuyau de sortie, donc le lecteur du harnais attend un EOF qui tarde. Mesure du
rem jour sur RAPPORT-COLLECTEURS, qui faisait la meme chose avec notepad : la passe est restee
rem bloquee 60 MINUTES. Rien ne change pour l operateur, qui ne definit pas cette variable.
if /I not "%CV_NO_OPEN%"=="1" (
  if exist "%CV_ROOT%SUIVI_COFFRE.cmd" start "" "%CV_ROOT%SUIVI_COFFRE.cmd"
)

rem --- ETAPE 1 : COMPLETER. Une tache a la fois, garde memoire active, une ligne par coin a
rem     l'ecran. L'ordre est calcule (jours-coins gagnes par seconde de requete), pas devine. ---
if defined RATTRAPAGE (
  if exist "%CV_ROOT%tools\rattrapage_complet.py" (
    echo === ETAPE 1/5 : completer les donnees manquantes - bougies et funding ===
    "%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\rattrapage_complet.py" --root "%CV_ROOT%." --budget-s %RATTRAPAGE_BUDGET% --sans-scellement --appel-par-certificateur %PLAN_SEUL%
    set "RC_RATT=!ERRORLEVEL!"
    call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT rattrapage "rattrapage_complet.py" "!RC_RATT!"
    rem Un rattrapage incomplet n'empeche PAS de certifier : il reprendra au passage suivant, et
    rem sceller ce qui est deja la vaut toujours mieux que de ne rien sceller.
    if "!RC_RATT!"=="130" (
      echo [CTRL+C] Rattrapage arrete a ta demande. AUCUNE DONNEE PERDUE : chaque page est ecrite en lignes
      echo          entieres et l'etat est sauve apres chacune ; le prochain lancement reprend exactement ici.
      echo          On certifie maintenant ce qui est deja la.
    ) else if "!RC_RATT!"=="3" (
      echo [DEJA EN COURS] Un autre rattrapage tourne : rien n'a ete relance ici. On certifie ce qui est deja la.
    ) else if not "!RC_RATT!"=="0" (
      echo [AVERTISSEMENT] Rattrapage interrompu, code !RC_RATT! : on certifie quand meme ce qui est deja la.
    )
    echo.
  ) else (
    echo [AVERTISSEMENT] tools\rattrapage_complet.py introuvable : certification sans rattrapage.
    set "RC_RATT=2"
  )
)
if defined PLAN_SEUL (
  if not defined RATTRAPAGE goto :plan_sans_rattrapage
  if not "!RC_RATT!"=="0" goto :plan_rattrapage_echec
  echo [--plan] Plan affiche, aucune ecriture ni scellement.
  call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" EXIT completion "plan-only" "0"
  endlocal & exit /b 0
)
rem --- ETAPE 1bis (4/12/2026) : Florent, devant "le labo reste fail-closed jusqu'a actualisation AlinaSync" :
rem     "Alors modifie le certificateur pour que tout cela se fasse avant alinasync !". AlinaSync refuse de tourner tant
rem     que le code local n'est pas publie (code 2) : le certificateur PUBLIE donc le code (POUSSER-GITHUB.cmd, code seul,
rem     jamais de force ni de reset) PUIS lance AlinaSync (ALINA_SYNC_COMPLETE.cmd), AVANT de sceller : l'etape 2 lit un
rem     recu AlinaSync frais et certifie dans ce meme passage ce qu'AlinaSync a rapatrie. Gardes (tools\certif_publication.py) :
rem     labo arrete, aucune poussee ni AlinaSync deja en cours, 4 Go libres au moins, jamais depuis un test ; sinon c'est
rem     remis au passage suivant. Une poussee n'est jamais interrompue. N'echoue jamais la certification du coffre.
rem     --sans-publication (ou CV_SANS_PUBLICATION=1, pose par le harnais des lanceurs) saute cette etape.
if defined PUBLIER if exist "%CV_ROOT%tools\certif_publication.py" if exist "%CV_ROOT%POUSSER-GITHUB.cmd" (
  echo === ETAPE 1bis : publier le code sur GitHub puis AlinaSync - avant le scellement ===
  "%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\certif_publication.py" --root "%CV_ROOT%." --gardes
  set "RC_GARDES=!ERRORLEVEL!"
  if "!RC_GARDES!"=="0" (
    set "HYPERSMART_PUSH_NO_PAUSE=1"
    call "%CV_ROOT%POUSSER-GITHUB.cmd"
    set "RC_PUB=!ERRORLEVEL!"
    call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT publication "POUSSER-GITHUB.cmd" "!RC_PUB!"
    if "!RC_PUB!"=="0" (
      call "%CV_ROOT%ALINA_SYNC_COMPLETE.cmd"
      set "RC_ALINA=!ERRORLEVEL!"
      call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT alinasync "ALINA_SYNC_COMPLETE.cmd" "!RC_ALINA!"
      if "!RC_ALINA!"=="0" (
        echo [SUITE] AlinaSync termine : le Certificateur certifie ces donnees maintenant, dans ce meme passage.
      ) else (
        echo [AVERTISSEMENT] AlinaSync non termine ^(code !RC_ALINA!^) : on certifie quand meme ; il sera relance au passage suivant.
      )
    ) else (
      set "RC_ALINA=NON_LANCE"
      echo [AVERTISSEMENT] Publication du code non faite ^(code !RC_PUB!^) : AlinaSync n'est pas lance ^(il refuserait^) ; on certifie quand meme.
    )
    set "HYPERSMART_PUSH_NO_PAUSE="
  ) else (
    set "RC_PUB=REMIS"
    set "RC_ALINA=REMIS"
  )
  echo.
)
echo === ETAPE 2/5 : certifier et sceller ===
rem --recensement = zones parcourues controlees + magasins hors parcours declares (COUVERTURE_PROJET.json) ;
rem             --compresser  = rubans figes des sessions compresses SANS PERTE (gzip par blocs, verifie).
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\sceller_coffre_local.py" --root "%CV_ROOT%." %MODE% %ARCHIVES% %RESET% --recensement --compresser
set "RC=%ERRORLEVEL%"
set "RC_SCELLAGE=!RC!"
rem 4/12/2026 : LOCAL_SCELLE = le coffre LOCAL est scelle et verifie sain (0), ou seul le recu AlinaSync est
rem     ancien (5 ; un defaut d'integrite rend desormais 4 en priorite). La compression zstd (3bis) et les donnees
rem     derivees (3ter) ne touchent que le LOCAL : elles tournent dans ces deux cas, jamais sur 4 ni sur une panne.
set "LOCAL_SCELLE="
if "!RC_SCELLAGE!"=="0" set "LOCAL_SCELLE=1"
if "!RC_SCELLAGE!"=="5" set "LOCAL_SCELLE=1"
call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT certification "sceller_coffre_local.py" "%RC%"
rem --- ETAPE 3/5 (1/12/2026) : Florent : « toutes nos donnees doivent etre compressees, et ca passera via le
rem     certificateur ». Sources EXTERNES CryptoHFTData : chaque jour telecharge est certifie EXTERNE (jamais SAFE),
rem     compresse SANS PERTE au reglage maximal mesure, RELU et compare a l'identique avant le retrait de l'original ;
rem     un original deja le plus compact est garde INTACT. Si la compression tourne deja (fenetre du telechargement),
rem     elle s'en charge : rien n'est fait deux fois. N'echoue jamais la certification du coffre.
if exist "%CV_ROOT%tools\cryptohftdata_compacteur.py" (
  echo === ETAPE 3/5 : sources externes CryptoHFTData - certification EXTERNE et compression sans perte ===
  "%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\cryptohftdata_compacteur.py" --root "%CV_ROOT%."
  set "RC_EXT=!ERRORLEVEL!"
  call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT externes "cryptohftdata_compacteur.py" "!RC_EXT!"
  if not "!RC_EXT!"=="0" echo [AVERTISSEMENT] Compression externe interrompue ^(code !RC_EXT!^) : elle reprendra au passage suivant.
  echo.
)
rem --- ETAPE 3bis (4/12/2026) : Florent : « pour le ztd [...] je suis ok », puis « met le dans le certificateur ».
rem     Le coffre passe du gzip au zstd, SANS PERTE : chaque fragment est relu et compare a l'identique, inscrit dans
rem     l'index, et seulement ensuite son gzip est retire. Seulement apres un scellement reussi, sous le verrou du
rem     certificateur, 45 minutes au plus par passage (la suite au passage suivant). REFUSE tant qu'un lecteur du coffre
rem     ne sait pas lire le zstd. N'echoue jamais la certification du coffre.
if exist "%CV_ROOT%tools\coffre_zstd.py" if defined LOCAL_SCELLE (
  echo === ETAPE 3bis : compression zstd du coffre, sans perte ===
  "%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_zstd.py" --root "%CV_ROOT%." --budget-s 2700
  set "RC_ZSTD=!ERRORLEVEL!"
  call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT zstd "coffre_zstd.py" "!RC_ZSTD!"
  if not "!RC_ZSTD!"=="0" echo [AVERTISSEMENT] Compression zstd non faite ^(code !RC_ZSTD!^) : le coffre reste intact, elle reprendra au passage suivant.
  echo.
)
rem --- ETAPE 3ter (4/12/2026) : Florent : "Toutes les donnees du depot doivent passer par le certificateur afin d'etre
rem     deposees correctement dans le coffre fort" et "Le certificateur est l'outil maitre des donnees qui vont dans le
rem     coffre". DONNEES DERIVEES DU LABO (barres a la minute de nos fragments, historique externe Hyperliquid en barres,
rem     funding horaire reel, cache du banc des hypotheses) deposees DANS le coffre (runtime\coffre_certifie\derives),
rem     sous le verrou du certificateur, 45 minutes au plus par passage (la suite au passage suivant) ; les anciens
rem     emplacements hors du coffre sont adoptes (deplaces, jamais ecrases). Le labo ne fait que les LIRE.
rem     N'echoue jamais la certification du coffre.
if exist "%CV_ROOT%tools\coffre_derives.py" if defined LOCAL_SCELLE (
  echo === ETAPE 3ter : donnees derivees du labo deposees dans le coffre ===
  "%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\coffre_derives.py" --root "%CV_ROOT%." --budget-s 2700
  set "RC_DERIVES=!ERRORLEVEL!"
  call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT derives "coffre_derives.py" "!RC_DERIVES!"
  if not "!RC_DERIVES!"=="0" echo [AVERTISSEMENT] Donnees derivees non deposees ^(code !RC_DERIVES!^) : le coffre reste intact, elles le seront au passage suivant.
  echo.
)
rem --- ETAPE 4/5 (1/12/2026) : Florent : « le certificateur doit devenir le fichier maitre des donnees [...] un vrai
rem     rangement specialise pour le labo ». CATALOGUE DU LABO : pour chaque famille du coffre (SAFE, LOCAL, ticks,
rem     EXTERNE), ou elle est, son format, sa periode, son volume et son lecteur ; tiroir EXTERNE inscrit dans
rem     COFFRE_INDEX.json APRES le scellement (qui reconstruit l'index). Lecture seule sur les donnees.
if exist "%CV_ROOT%tools\catalogue_labo.py" (
  echo === ETAPE 4/5 : catalogue du labo - ou est chaque donnee et comment la lire ===
  "%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\catalogue_labo.py" --root "%CV_ROOT%."
  set "RC_CAT=!ERRORLEVEL!"
  call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT catalogue "catalogue_labo.py" "!RC_CAT!"
  if not "!RC_CAT!"=="0" echo [ERREUR] Catalogue du labo non actualise ^(code !RC_CAT!^). Le coffre est scelle, mais le parcours n'est pas complet.
  echo.
) else (
  echo [ERREUR] Catalogue du labo indisponible : tools\catalogue_labo.py introuvable.
  set "RC_CAT=2"
)
echo.
if "%RC%"=="0" if not "%RC_RATT%"=="0" set "RC=%RC_RATT%"
if "%RC%"=="0" if not "%RC_CAT%"=="0" set "RC=%RC_CAT%"
if "%RC%"=="0" (
  if not defined RATTRAPAGE (
    echo [OK] Certification locale terminee ; rattrapage non demande.
  ) else (
    echo [OK] Passe de rattrapage et certification locale terminee.
  )
  echo   Index   : runtime\coffre_certifie\COFFRE_INDEX.json
  echo   Journal : runtime\coffre_certifie\CERTIF_JOURNAL.jsonl
  echo   Couverture : runtime\coffre_certifie\COUVERTURE_PROJET.json ^(verifier les fichiers encore a prouver^)
  echo.
  rem --- ETAPE 3 (18/11/2026) : annoncer le decoupage que le prochain rejeu du labo fera.
  rem     Lu dans l'INDEX du coffre, sans ouvrir un shard (0,4 s). Ne lance PAS le labo :
  rem     un rejeu dure des heures et demande de la memoire ; le plan dit ce qui sera fait.
  rem     N'echoue JAMAIS la certification : un coffre bien scelle ne doit pas etre declare
  rem     en echec parce qu'un affichage a manque.
  echo === ETAPE 5/5 : PLAN DU PROCHAIN REJEU DU LABO ===
  "%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\conduire_labo_par_tranches.py" "%CV_ROOT%." --depuis-le-coffre --sortie "%CV_ROOT%runtime\reports\plan_tranches.json"
  set "RC_PLAN=!ERRORLEVEL!"
  if not "!RC_PLAN!"=="0" echo   [INFO] Plan indisponible pour l instant : la certification reste valide.
  call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" RESULT plan-tranches "conduire_labo_par_tranches.py" "!RC_PLAN!"
) else if "%RC_SCELLAGE%"=="5" (
  echo [INCOMPLET] Les donnees locales ont ete scellees, mais les preuves SAFE AlinaSync sont absentes, perimees ou non reconciliees.
  echo             Etape 1bis de ce passage : publication du code = !RC_PUB! ; AlinaSync = !RC_ALINA! ^(0 = fait^).
  echo             Le prochain passage du Certificateur publiera le code et relancera AlinaSync de lui-meme. Rien n'a ete supprime.
  echo   Index   : runtime\coffre_certifie\COFFRE_INDEX.json
  echo   Couverture : runtime\coffre_certifie\COUVERTURE_PROJET.json
) else if "%RC_SCELLAGE%"=="4" (
  echo [INCOMPLET] Le coffre LOCAL presente une incoherence d'integrite ou des shards absents de LOCAL_INDEX.json.
  echo             Les fichiers restent conserves sur disque ; aucun shard non indexe n'est admis comme certifie.
  echo             Voir runtime\data\rattrapage_audit_coffre.json et runtime\logs\coffre_certifie\.
  echo   Index   : runtime\coffre_certifie\LOCAL_INDEX.json
  echo   Couverture : runtime\coffre_certifie\COUVERTURE_PROJET.json
) else if "%RC_SCELLAGE%"=="0" (
  echo [INCOMPLET] Le scellement local a reussi, mais une autre etape obligatoire n'est pas confirmee.
  if not "%RC_RATT%"=="0" echo             Rattrapage non confirme ^(code %RC_RATT%^).
  if not "%RC_CAT%"=="0" echo             Catalogue du labo non actualise ^(code %RC_CAT%^).
  echo   Index   : runtime\coffre_certifie\COFFRE_INDEX.json
  echo   Couverture : runtime\coffre_certifie\COUVERTURE_PROJET.json
) else (
  echo [ERREUR] Certification interrompue ^(code %RC_SCELLAGE%^). Voir le log runtime\logs\coffre_certifie\.
)
call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" EXIT completion "certification-finished" "%RC%"
endlocal & exit /b %RC%

:plan_sans_rattrapage
echo [ERREUR] --plan exige le rattrapage ; aucun plan disponible.
call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" EXIT completion "plan-only" "2"
endlocal & exit /b 2

:plan_rattrapage_echec
echo [ERREUR] Le plan de rattrapage a echoue ^(code !RC_RATT!^). Aucun scellement execute.
call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" EXIT completion "plan-only" "!RC_RATT!"
endlocal & exit /b %RC_RATT%
:help
call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" START help "usage-request" "0"
echo Usage : Certificateur Coffre Fort.cmd [--data] [--reset] [--sans-rattrapage] [--sans-publication] [--rattrapage-long] [--rattrapage-tres-long] [--plan]
echo   Un seul lanceur, toujours dans cet ordre : 1 completer, 1bis publier le code puis AlinaSync, 2 certifier et sceller, 3 sources externes,
echo   4 catalogue du labo, 5 plan du labo. RATTRAPAGE.cmd est fusionne ici ^(il renvoie vers ce lanceur^).
echo   (defaut)            une passe manuelle sur le projet et ses archives, puis arret
echo   --data              limite la certification a runtime\data (collecte courante)
echo   --reset             vide les rubans vivants apres scellage verifie ; ce n'est PAS un simple reset d'affichage
echo   --sans-rattrapage   ne complete rien : scelle uniquement ce qui est deja la
echo   --sans-publication  ne publie pas le code et ne lance pas AlinaSync ^(le recu AlinaSync actuel est garde^)
echo   --rattrapage-long   6 h de rattrapage au lieu de 40 min (pour creuser la profondeur)
echo   --rattrapage-tres-long   12 h de rattrapage
echo   --plan              AFFICHE ce qui manque et ce que ca couterait, puis s'arrete (0 requete)
call "%CV_ROOT%tools\launcher_log.cmd" "Certificateur Coffre Fort" EXIT help "usage-returned" "0"
endlocal & exit /b 0
