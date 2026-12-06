@echo off
cd /d "%~dp0"
echo Avvio anteprima locale AI SCOMMETTE su http://localhost:8090 ...
start "" http://localhost:8090
python -m http.server 8090 --directory "%~dp0web"
