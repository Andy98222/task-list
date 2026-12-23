param(
    [Parameter(Mandatory)][string]$Da,     # ISO, ora locale
    [Parameter(Mandatory)][string]$Out,
    [string]$Me = ''                       # email dell'utente se Outlook non la restituisce
)
# Posta inviata, sola lettura. Le mail con invio programmato stanno gia' qui, ma partono piu' tardi: valgono
# dall'ora programmata, e finche' non arriva non si leggono.
$ErrorActionPreference = 'Stop'
$PROG = 'http://schemas.microsoft.com/mapi/proptag/0x3FEF0040'     # PR_DEFERRED_SEND_TIME, in UTC
$inv = [Globalization.CultureInfo]::InvariantCulture

try {
    $ol = New-Object -ComObject Outlook.Application
    $ns = $ol.GetNamespace('MAPI')
    $items = $ns.GetDefaultFolder(5).Items
} catch {
    Write-Error "Outlook non raggiungibile: $($_.Exception.Message)"
    exit 1
}
$mio = ''
try { $mio = $ns.CurrentUser.AddressEntry.GetExchangeUser().PrimarySmtpAddress } catch {}
if (-not $mio) { $mio = $Me }

function Test-SoloAMe($m) {                 # promemoria a se stesso: arriva gia' dalla posta in arrivo
    foreach ($r in $m.Recipients) {
        $a = $r.Address
        try { $u = $r.AddressEntry.GetExchangeUser(); if ($u) { $a = $u.PrimarySmtpAddress } } catch {}
        if ($a -ne $mio) { return $false }
    }
    return $true
}

$dataDa = [datetime]::Parse($Da, $inv)
$adesso = Get-Date
$utc = $dataDa.ToUniversalTime().ToString('MM/dd/yyyy HH:mm', $inv)
$scelte = @($items.Restrict("[SentOn] >= '" + $dataDa.AddMinutes(-1).ToString('g') + "'")) +
          @($items.Restrict("@SQL=`"$PROG`" >= '$utc'"))

$viste = @{}
$programmate = 0
$res = [System.Collections.Generic.List[object]]::new()
foreach ($m in $scelte) {
    if ($null -eq $m -or $m.Class -ne 43 -or $viste[$m.EntryID]) { continue }
    $viste[$m.EntryID] = $true
    $quando = $m.SentOn
    try {
        $p = [datetime]::SpecifyKind($m.PropertyAccessor.GetProperty($PROG), 'Utc').ToLocalTime()
        if ($p -gt $quando) { $quando = $p }
    } catch {}                              # proprieta' assente: invio normale
    if ($quando -gt $adesso) { $programmate++; continue }
    if ($quando -lt $dataDa -or (Test-SoloAMe $m)) { continue }
    $res.Add([ordered]@{
        id       = $m.EntryID
        data_iso = $quando.ToString('yyyy-MM-ddTHH:mm:ss')
        mittente = [string]$m.SenderName
        a        = [string]$m.To
        oggetto  = [string]$m.Subject
        corpo    = [string]$m.Body
    })
}
[IO.File]::WriteAllText($Out, (ConvertTo-Json -InputObject @($res) -Depth 3), [Text.UTF8Encoding]::new($false))
Write-Output "$($res.Count) inviate da $Da, $programmate programmate non ancora partite"
