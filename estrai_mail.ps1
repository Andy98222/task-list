param(
    [Parameter(Mandatory)][string]$Da,     # ISO, es. 2026-11-23T00:00:00
    [Parameter(Mandatory)][string]$Out,
    [string]$Allegati = '',                # cartella dove salvare le immagini (vuoto = nessuna)
    [int]$MinKB = 20,                      # sotto questa dimensione sono loghi/firme: si saltano
    [string]$Me = '',                      # email dell'utente se Outlook non la restituisce
    [string]$Cartelle = '',                # altre cartelle oltre alla posta in arrivo: Posta in arrivo/Progetti|Archivio
    [string]$Casella = '',                 # indirizzo di un'altra casella aperta in Outlook (vuoto = la principale)
    [string]$Tipi = 'png|jpg|jpeg|gif|bmp|webp',   # estensioni da salvare
    [int]$MaxMB = 20,
    [string]$Id = ''                       # rilegge solo questa mail
)
$estImg = @('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp')
$estOk = @($Tipi.ToLower() -split '\|' | ForEach-Object { '.' + $_ })
$ErrorActionPreference = 'Stop'

# cartella predefinita (6 = arrivo, 5 = inviata) della casella principale, o di quella con l'indirizzo dato
function Get-CartellaDi($ns, [string]$indirizzo, [int]$tipo) {
    if (-not $indirizzo) { return $ns.GetDefaultFolder($tipo) }
    foreach ($a in $ns.Accounts) { if ($a.SmtpAddress -eq $indirizzo) { return $a.DeliveryStore.GetDefaultFolder($tipo) } }
    foreach ($s in $ns.Stores) { if ($s.DisplayName -eq $indirizzo) { return $s.GetDefaultFolder($tipo) } }   # caselle condivise
    throw "casella non aperta in Outlook: $indirizzo"
}

function Get-SmtpMittente($m) {
    try {
        if ($m.SenderEmailType -eq 'EX') {
            $u = $m.Sender.GetExchangeUser()
            if ($u -and $u.PrimarySmtpAddress) { return $u.PrimarySmtpAddress }
            $s = $m.PropertyAccessor.GetProperty('http://schemas.microsoft.com/mapi/proptag/0x5D01001F')   # contatti esterni della rubrica
            if ($s) { return $s }
        }
    } catch {}
    return $m.SenderEmailAddress
}

try {
    $ol = New-Object -ComObject Outlook.Application
    $ns = $ol.GetNamespace('MAPI')
    $inbox = Get-CartellaDi $ns $Casella 6
} catch {
    Write-Error "Outlook non raggiungibile: $($_.Exception.Message)"
    exit 1
}

$me = ''
try { $me = $ns.CurrentUser.AddressEntry.GetExchangeUser().PrimarySmtpAddress } catch {}
if (-not $me) { $me = $Me }

$dataDa = [datetime]::Parse($Da, [Globalization.CultureInfo]::InvariantCulture)
# Restrict vuole la data nel formato locale, senza secondi: un minuto di margine, poi filtro esatto
$filtro = "[ReceivedTime] >= '" + $dataDa.AddMinutes(-1).ToString('g') + "'"

$daLeggere = @($inbox)
foreach ($percorso in ($Cartelle -split '\|' | Where-Object { $_.Trim() })) {
    try {
        $c = $inbox.Parent
        foreach ($nome in ($percorso.Trim() -split '[/\\]' | Where-Object { $_ })) { $c = $c.Folders.Item($nome) }
        $daLeggere += $c
    } catch { Write-Output "cartella non trovata: $($percorso.Trim())" }     # le altre si leggono lo stesso
}
$viste = @{}
$items = if ($Id) { @($ns.GetItemFromID($Id)) } else { @(foreach ($c in $daLeggere) { $c.Items.Restrict($filtro) }) }

$res = [System.Collections.Generic.List[object]]::new()
foreach ($m in $items) {
    try {
        if ($m.Class -ne 43) { continue }          # solo MailItem
        if ($viste[$m.EntryID]) { continue }       # stessa cartella indicata due volte
        $viste[$m.EntryID] = $true
        if ($m.ReceivedTime -lt $dataDa) { continue }
        $from = Get-SmtpMittente $m
        # le mail con mittente l'utente in posta in arrivo sono promemoria/inoltri a se stesso: si tengono
        $corpo = [string]$m.Body
        if ($corpo.Length -gt 30000) { $corpo = $corpo.Substring(0, 30000) }     # le firme e il taglio finale li fa fonti.py
        $files = @()
        $cid = @()
        $html = ''
        if ($Allegati -and $m.Attachments.Count -gt 0) {
            $dir = Join-Path $Allegati ([guid]::NewGuid().ToString('N').Substring(0, 12))
            $k = 0
            foreach ($a in $m.Attachments) {
                try {
                    $ext = [IO.Path]::GetExtension([string]$a.FileName).ToLower()
                    if ($estOk -notcontains $ext -or $a.Size -gt ($MaxMB * 1MB)) { continue }
                    if ($estImg -contains $ext -and $a.Size -lt ($MinKB * 1024)) { continue }
                    New-Item -ItemType Directory -Force $dir | Out-Null
                    $k++
                    $nome = ($k.ToString() + '_' + ([string]$a.FileName -replace '[^\w.\-]', '_'))
                    $dest = Join-Path $dir $nome
                    $a.SaveAsFile($dest)
                    $files += $dest
                    $c = ''                 # Content-ID: dice dove sta l'immagine nel corpo HTML
                    try { $c = [string]$a.PropertyAccessor.GetProperty('http://schemas.microsoft.com/mapi/proptag/0x3712001F') } catch {}
                    $cid += $c
                } catch {}
            }
        }
        if ($cid | Where-Object { $_ }) { try { $html = [string]$m.HTMLBody } catch {} }
        $res.Add([ordered]@{
            id             = $m.EntryID
            data_mail      = $m.ReceivedTime.ToString('yyyy-MM-dd HH:mm')
            data_iso       = $m.ReceivedTime.ToString('yyyy-MM-ddTHH:mm:ss')
            mittente       = [string]$m.SenderName
            mittente_email = [string]$from
            oggetto        = [string]$m.Subject
            corpo          = $corpo
            allegati       = @($files)
            cid            = @($cid)
            html           = $html
        })
    } catch {}
}

$json = ConvertTo-Json -InputObject @($res) -Depth 4
[IO.File]::WriteAllText($Out, $json, [Text.UTF8Encoding]::new($false))
Write-Output "$($res.Count) mail da $Da"
