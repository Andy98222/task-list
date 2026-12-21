@echo off
cd /d "%~dp0"
powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8765/api/contesti -TimeoutSec 2) | Out-Null; exit 0 } catch { exit 1 }"
if errorlevel 1 (
  start "" pythonw server.py
  timeout /t 2 /nobreak >nul
)
start "" http://127.0.0.1:8765/
