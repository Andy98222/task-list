@echo off
cd /d "%~dp0"
rem avvia il server se e' spento, lo riavvia se l'app e' stata aggiornata
python server.py --assicura
if errorlevel 1 (
  start "" pythonw server.py
  timeout /t 2 /nobreak >nul
)
start "" http://127.0.0.1:8765/
