@echo off
setlocal enableextensions
rem Nom historique conservé pour compatibilité : la certification est MANUELLE et ponctuelle.
rem Le Certificateur ne démarre plus depuis les collecteurs ni depuis une boucle périodique.
echo Ce lanceur historique effectue une seule certification manuelle puis se ferme.
call "%~dp0Certificateur Coffre Fort.cmd" %*
set "RC=%ERRORLEVEL%"
endlocal & exit /b %RC%
