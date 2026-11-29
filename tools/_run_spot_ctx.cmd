@echo off
rem Wrapper : collecteur des prix au comptant (portage couvert) SANS fenetre.
rem Flux de recherche separe (spotMetaAndAssetCtxs, 1 releve par minute). Herite CV_* + PYTHONPATH.
rem Il boucle tout seul. PAPER / lecture seule.
"%CV_PYTHON%" %CV_PY_ARGS% "%CV_ROOT%tools\collecter_spot_ctx.py" --root "%CV_ROOT%." >> "%CV_ROOT%runtime\logs\spot-ctx.log" 2>&1
