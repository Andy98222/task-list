@echo off
cd /d "%~dp0"
rem avvia il server se e' spento, lo riavvia se l'app e' stata aggiornata
python server.py --assicura
if errorlevel 1 (
  start "" pythonw server.py
  timeout /t 2 /nobreak >nul
)
rem finestra propria, senza schede ne' barra degli indirizzi; senza Edge si apre il browser predefinito
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE%" set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
for /f "delims=" %%u in ('python server.py --indirizzo') do if exist "%EDGE%" (start "" "%EDGE%" --app=%%u) else (start "" %%u)
