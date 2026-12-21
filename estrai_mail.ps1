param(
    [Parameter(Mandatory)][string]$Da,     # ISO, es. 2026-11-23T00:00:00
    [Parameter(Mandatory)][string]$Out,
    [string]$Allegati = '',                # cartella dove salvare le immagini (vuoto = nessuna)
    [int]$MinKB = 20,                      # sotto questa dimensione sono loghi/firme: si saltano
    [string]$Me = ''                       # email dell'utente se Outlook non la restituisce
)
$estImg = @('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp')
$ErrorActionPreference = 'Stop'

function Get-SmtpMittente($m) {
    try {
        if ($m.SenderEmailType -eq 'EX') {
            $u = $m.Sender.GetExchangeUser()
            if ($u) { return $u.PrimarySmtpAddress }
        }
    } catch {}
    return $m.SenderEmailAddress
}

try {
    $ol = New-Object -ComObject Outlook.Application
    $ns = $ol.GetNamespace('MAPI')
    $inbox = $ns.GetDefaultFolder(6)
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
$items = $inbox.Items.Restrict($filtro)

$res = [System.Collections.Generic.List[object]]::new()
foreach ($m in $items) {
    try {
        if ($m.Class -ne 43) { continue }          # solo MailItem
        if ($m.ReceivedTime -lt $dataDa) { continue }
        $from = Get-SmtpMittente $m
        # le mail con mittente l'utente in posta in arrivo sono promemoria/inoltri a se stesso: si tengono
        $corpo = [string]$m.Body
        if ($corpo.Length -gt 3000) { $corpo = $corpo.Substring(0, 3000) }
        $files = @()
        if ($Allegati -and $m.Attachments.Count -gt 0) {
            $dir = Join-Path $Allegati ([guid]::NewGuid().ToString('N').Substring(0, 12))
            $k = 0
            foreach ($a in $m.Attachments) {
                try {
                    $ext = [IO.Path]::GetExtension([string]$a.FileName).ToLower()
                    if ($estImg -notcontains $ext -or $a.Size -lt ($MinKB * 1024)) { continue }
                    New-Item -ItemType Directory -Force $dir | Out-Null
                    $k++
                    $nome = ($k.ToString() + '_' + ([string]$a.FileName -replace '[^\w.\-]', '_'))
                    $dest = Join-Path $dir $nome
                    $a.SaveAsFile($dest)
                    $files += $dest
                } catch {}
            }
        }
        $res.Add([ordered]@{
            id             = $m.EntryID
            data_mail      = $m.ReceivedTime.ToString('yyyy-MM-dd HH:mm')
            data_iso       = $m.ReceivedTime.ToString('yyyy-MM-ddTHH:mm:ss')
            mittente       = [string]$m.SenderName
            mittente_email = [string]$from
            oggetto        = [string]$m.Subject
            corpo          = $corpo
            allegati       = @($files)
        })
    } catch {}
}

$json = ConvertTo-Json -InputObject @($res) -Depth 4
[IO.File]::WriteAllText($Out, $json, [Text.UTF8Encoding]::new($false))
Write-Output "$($res.Count) mail da $Da"
