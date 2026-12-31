# Avviato da SlopperSetup.exe: trova o installa Python, apre il pacchetto e lancia l'installazione guidata.
# Solo ASCII: lo esegue Windows PowerShell 5, presente su ogni PC.
$ErrorActionPreference = 'Stop'

function Find-Python {
    $candidates = @("$env:LOCALAPPDATA\Python\bin\python.exe")
    $candidates += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | ForEach-Object FullName
    # in WindowsApps c'e' un segnaposto che apre lo Store, non Python
    $candidates += Get-Command python.exe -All -ErrorAction SilentlyContinue | Where-Object Source -notlike '*\WindowsApps\*' | ForEach-Object Source
    foreach ($c in $candidates) {
        if (-not (Test-Path $c)) { continue }
        & $c -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>$null
        if ($LASTEXITCODE -eq 0) { return $c }
    }
}

try {
    $python = Find-Python
    if (-not $python) {
        $answer = Read-Host 'Slopper usa Python, che su questo PC manca. Lo installo adesso? [S/n]'
        if ($answer -match '^\s*n') { throw 'Senza Python non si puo'' continuare. Nulla e'' stato modificato.' }
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { throw 'Su questo PC manca winget (App Installer di Microsoft). Installalo, oppure installa Python da python.org, e rilancia SlopperSetup.' }
        # solo la fonte winget: se lo Store non risponde, senza --source l'installazione si ferma
        winget install -e --id Python.Python.3.14 --source winget --scope user --accept-source-agreements --accept-package-agreements
        $python = Find-Python
        if (-not $python) { throw 'Python non e'' stato installato. Installalo da python.org e rilancia SlopperSetup.' }
    }
    # slopper.bat e il giro automatico cercano python nel PATH
    $dir = Split-Path $python
    if (-not (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Where-Object Source -notlike '*\WindowsApps\*')) {
        $user = [Environment]::GetEnvironmentVariable('Path', 'User')
        if (($user -split ';') -notcontains $dir) { [Environment]::SetEnvironmentVariable('Path', "$dir;$user", 'User') }
    }
    $env:PATH = "$dir;$env:PATH"
    $program = Join-Path $PSScriptRoot 'programma'
    # non Expand-Archive: se manca la sua traduzione nella lingua di Windows, con ErrorActionPreference Stop si ferma
    if (Test-Path $program) { Remove-Item $program -Recurse -Force }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $PSScriptRoot 'programma.zip'), $program)
    & $python (Join-Path $program 'wizard.py')
} catch {
    Write-Host "`n$($_.Exception.Message)" -ForegroundColor Yellow
}
Read-Host "`nPremi Invio per chiudere" | Out-Null
