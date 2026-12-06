@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo   AI SCOMMETTE - Pipeline Giornaliera (D-1 / D+1)
echo ========================================================

echo [1/4] Chiusura risultati di ieri (D-1) e ricalcolo metriche...
python scripts\settle_results.py
if errorlevel 1 goto :error

echo [2/4] Acquisizione palinsesto di domani (D+1, min 15 gare)...
python scripts\fetch_matches.py --min-matches 15
if errorlevel 1 goto :error

echo [3/4] Generazione pronostici AI in batch...
python scripts\predict_ai.py
if errorlevel 1 goto :error

echo [4/4] Esportazione file statici (web/ e docs/)...
python scripts\build_site.py
if errorlevel 1 goto :error

echo.
echo Pipeline giornaliera completata con successo!
echo Per anteprima locale esegui: preview_web.bat
exit /b 0

:error
echo.
echo [ERRORE] La pipeline si e' interrotta con codice %errorlevel%.
exit /b %errorlevel%
