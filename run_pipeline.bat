@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo   AI SCOMMETTE - Pipeline Locale (Offline/Auto)
echo ========================================================

echo [1/4] Acquisizione palinsesto...
python scripts\fetch_matches.py
if errorlevel 1 goto :error

echo [2/4] Generazione e validazione pronostici AI...
python scripts\predict_ai.py
if errorlevel 1 goto :error

echo [3/4] Verifica storico e ricalcolo statistiche...
python scripts\settle_results.py
if errorlevel 1 goto :error

echo [4/4] Esportazione file statici per web/...
python scripts\build_site.py
if errorlevel 1 goto :error

echo.
echo Pipeline completata con successo!
echo Per anteprima locale: python -m http.server 8080 --directory web
echo Poi apri http://localhost:8080 nel browser.
exit /b 0

:error
echo.
echo [ERRORE] La pipeline si e' interrotta con codice %errorlevel%.
exit /b %errorlevel%
