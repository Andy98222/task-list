@echo off
rem Esempio di start-claude.bat di un cliente con l'aggancio della Task list.
rem Il dispatcher imposta TASKLIST_AGENTE (comando PowerShell che avvia l'agente) e, per i lavori
rem senza finestra, TASKLIST_FONDO=1, poi chiama questo bat. Avviato a mano funziona come sempre.

rem ---- preparazione del cliente (VPN, tunnel, bridge, variabili...) ----
rem call "%~dp0avvia-bridge.bat"

rem ---- menu: saltato quando parte dalla Task list ----
echo [1] Claude Code
echo [2] Altro
if not defined TASKLIST_AGENTE set /p SCELTA="Scelta [1/2]: "

rem ---- AGGANCIO TASK LIST: queste due righe prima del lancio dell'agente ----
if defined TASKLIST_FONDO ( pwsh -NoProfile -WorkingDirectory "." -Command "%TASKLIST_AGENTE%" & goto :eof )
if defined TASKLIST_AGENTE ( pwsh -NoExit -WorkingDirectory "." -Command "%TASKLIST_AGENTE%" & goto :eof )

rem ---- lancio manuale ----
if "%SCELTA%"=="2" ( echo altro & goto :eof )
claude
