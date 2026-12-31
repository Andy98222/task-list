# Crea SlopperSetup.exe con IExpress, gia' presente in Windows: contiene solo il programma, mai dati o configurazione.
#   pwsh -File crea_exe.ps1 -Exe C:\percorso\SlopperSetup.exe
param([Parameter(Mandatory)][string]$Exe)
$ErrorActionPreference = 'Stop'
$Exe = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Exe)
$work = Join-Path $env:TEMP ('slopper_exe_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
try {
    python (Join-Path $PSScriptRoot 'installa.py') pacchetto "$work\programma"
    if ($LASTEXITCODE) { throw 'pacchetto non creato' }
    Compress-Archive "$work\programma\*" "$work\programma.zip"
    Copy-Item (Join-Path $PSScriptRoot 'prepara.ps1') $work
    @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$work\SlopperSetup.exe
FriendlyName=Slopper
AppLaunched=powershell.exe -NoProfile -ExecutionPolicy Bypass -File prepara.ps1
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
SourceFiles=SourceFiles
[SourceFiles]
SourceFiles0=$work\
[SourceFiles0]
programma.zip=
prepara.ps1=
"@ | Set-Content "$work\slopper.sed" -Encoding ascii
    Start-Process "$env:WINDIR\System32\iexpress.exe" -ArgumentList '/N', '/Q', "$work\slopper.sed" -Wait
    if (-not (Test-Path "$work\SlopperSetup.exe")) { throw 'IExpress non ha creato il file' }
    # l'antivirus puo' tenere occupato per qualche secondo il file appena creato
    for ($i = 1; ; $i++) {
        try { Copy-Item "$work\SlopperSetup.exe" $Exe -Force; break }
        catch { if ($i -ge 20) { throw }; Start-Sleep 1 }
    }
    Get-Item $Exe | Select-Object FullName, Length
} finally { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }
