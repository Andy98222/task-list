param(
    [Parameter(Mandatory)][string]$Da,     # ISO, ora locale
    [Parameter(Mandatory)][string]$Out,
    [string]$Me = '',                      # email dell'utente se Outlook non la restituisce
    [string]$Casella = '',                 # indirizzo di un'altra casella aperta in Outlook (vuoto = la principale)
    [string]$Miei = ''                     # tutti gli indirizzi dell'utente, separati da |
)
# Posta inviata, sola lettura. Le mail con invio programmato stanno gia' qui, ma partono piu' tardi: valgono
# dall'ora programmata, e finche' non arriva non si leggono.
$ErrorActionPreference = 'Stop'
$PROG = 'http://schemas.microsoft.com/mapi/proptag/0x3FEF0040'     # PR_DEFERRED_SEND_TIME, in UTC
$inv = [Globalization.CultureInfo]::InvariantCulture

# cartella predefinita (6 = arrivo, 5 = inviata) della casella principale, o di quella con l'indirizzo dato
function Get-CartellaDi($ns, [string]$indirizzo, [int]$tipo) {
    if (-not $indirizzo) { return $ns.GetDefaultFolder($tipo) }
    foreach ($a in $ns.Accounts) { if ($a.SmtpAddress -eq $indirizzo) { return $a.DeliveryStore.GetDefaultFolder($tipo) } }
    foreach ($s in $ns.Stores) { if ($s.DisplayName -eq $indirizzo) { return $s.GetDefaultFolder($tipo) } }   # caselle condivise
    throw "casella non aperta in Outlook: $indirizzo"
}

try {
    $ol = New-Object -ComObject Outlook.Application
    $ns = $ol.GetNamespace('MAPI')
    $items = (Get-CartellaDi $ns $Casella 5).Items
} catch {
    Write-Error "Outlook non raggiungibile: $($_.Exception.Message)"
    exit 1
}
$mio = ''
try { $mio = $ns.CurrentUser.AddressEntry.GetExchangeUser().PrimarySmtpAddress } catch {}
if (-not $mio) { $mio = $Me }
$tuttiMiei = @($mio, $Casella) + ($Miei -split '\|') | Where-Object { $_ }

function Get-Destinatari($m) {
    foreach ($r in $m.Recipients) {
        $a = $r.Address
        if ($a -notlike '*@*') {            # indirizzo interno di Exchange: persona o lista
            try { $a = $r.PropertyAccessor.GetProperty('http://schemas.microsoft.com/mapi/proptag/0x39FE001E') } catch {}
        }
        try { $u = $r.AddressEntry.GetExchangeUser(); if ($u -and $u.PrimarySmtpAddress) { $a = $u.PrimarySmtpAddress } } catch {}
        [string]$a
    }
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
    if ($quando -lt $dataDa) { continue }
    $dest = @(Get-Destinatari $m)
    if (-not ($dest | Where-Object { $tuttiMiei -notcontains $_ })) { continue }     # promemoria a se stesso: arriva gia' dalla posta in arrivo
    $res.Add([ordered]@{
        id       = $m.EntryID
        data_iso = $quando.ToString('yyyy-MM-ddTHH:mm:ss')
        mittente = [string]$m.SenderName
        a        = [string]$m.To
        destinatari = $dest
        oggetto  = [string]$m.Subject
        corpo    = [string]$m.Body
    })
}
[IO.File]::WriteAllText($Out, (ConvertTo-Json -InputObject @($res) -Depth 3), [Text.UTF8Encoding]::new($false))
Write-Output "$($res.Count) inviate da $Da, $programmate programmate non ancora partite"
