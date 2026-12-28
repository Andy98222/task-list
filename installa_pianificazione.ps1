# Crea/aggiorna l'attivita' pianificata "TaskDaMail": aggiorna.py ogni -Minuti minuti, solo con utente collegato
param([ValidateRange(2, 1440)][int]$Minuti = 10, [ValidatePattern('^TaskDaMail(-\w+)?$')][string]$Nome = 'TaskDaMail')
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $env:LOCALAPPDATA 'Python\bin\pythonw.exe'
if (-not (Test-Path $py)) { $py = (Get-Command pythonw.exe).Source }

$azione = New-ScheduledTaskAction -Execute $py -Argument "`"$dir\aggiorna.py`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $Minuti)
$imp = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$chi = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $Nome -Action $azione -Trigger $trigger -Settings $imp `
    -Principal $chi -Description 'Slopper: mail Outlook e Teams raggruppati per contesto' -Force | Out-Null
Get-ScheduledTask $Nome | Select-Object TaskName, State
