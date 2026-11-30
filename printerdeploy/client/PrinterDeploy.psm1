# Druckerverteilung - gemeinsame Funktionen fuer die Client-Skripte.
# Laeuft unter Windows PowerShell 5.1 als SYSTEM (gestartet von opsi-script mit /64Bit).
# Datei bewusst nur ASCII: PowerShell 5.1 liest Skripte ohne BOM als ANSI.

Set-StrictMode -Version 2.0

$script:LogFile = $null
$script:RegRoot = 'HKLM:\SOFTWARE\Druckerverteilung'

function Initialize-PdLog {
    param([string]$Path)
    $script:LogFile = $null
    if ($Path) {
        $dir = Split-Path -Parent $Path
        if ($dir -and -not (Test-Path -LiteralPath $dir)) {
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
        }
        # ANSI (Systemcodepage), damit opsi-script IncludeLog Umlaute korrekt uebernimmt
        Set-Content -LiteralPath $Path -Value @() -Encoding Default
        $script:LogFile = $Path
    }
}

function Write-PdLog {
    param([string]$Message, [string]$Level = 'INFO')
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    Write-Host $line
    if ($script:LogFile) {
        Add-Content -LiteralPath $script:LogFile -Value $line -Encoding Default
    }
}

function Get-PdResultFlag {
    param([string]$ConfigPath)
    return (Join-Path (Split-Path -Parent $ConfigPath) 'ergebnis.ok')
}

function Reset-PdResult {
    param([string]$ConfigPath)
    Remove-Item -LiteralPath (Get-PdResultFlag $ConfigPath) -Force -ErrorAction SilentlyContinue
}

function Set-PdSuccess {
    # Erfolgsdatei fuer opsi-script: install.ins/remove.ins werten sie statt nur des Exit-Codes aus.
    param([string]$ConfigPath)
    Set-Content -LiteralPath (Get-PdResultFlag $ConfigPath) -Value 'ok' -Encoding Ascii
}

function Read-PdConfig {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { throw "Konfigurationsdatei fehlt: $Path" }
    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    return ($raw | ConvertFrom-Json)
}

function Test-PdValue {
    # True, wenn ein Wert gesetzt (nicht $null und kein Leerstring) ist.
    param($Value)
    if ($null -eq $Value) { return $false }
    if ($Value -is [string] -and $Value.Trim() -eq '') { return $false }
    return $true
}

function Invoke-PdNative {
    # Fuehrt ein Konsolenprogramm mit Zeitgrenze aus, protokolliert die Ausgabe und liefert ExitCode + Text.
    # Haengt das Programm (z. B. an einer Rueckfrage), wird es nach TimeoutSeconds beendet.
    param([string]$FilePath, [string[]]$Arguments, [int]$TimeoutSeconds = 300)
    $quoted = @($Arguments | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } })
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    $psi.Arguments = ($quoted -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    Write-PdLog ('Starte: {0} {1}' -f $FilePath, $psi.Arguments)
    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdout = $proc.StandardOutput.ReadToEndAsync()
    $stderr = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
        try { $proc.Kill() } catch { }
        throw ("{0} hat nach {1} s nicht reagiert und wurde beendet (wartet es auf eine Rueckfrage?)." -f `
            [System.IO.Path]::GetFileName($FilePath), $TimeoutSeconds)
    }
    $proc.WaitForExit()
    $text = $stdout.Result + "`n" + $stderr.Result
    foreach ($l in ($text -split "`r?`n")) {
        if ($l.Trim()) { Write-PdLog ('  > ' + $l.Trim()) }
    }
    Write-PdLog ('Exit-Code: {0}' -f $proc.ExitCode)
    return [pscustomobject]@{ ExitCode = $proc.ExitCode; Output = $text }
}

function Add-PdTrustedPublisher {
    # Herstellersignierte (nicht WHQL-signierte) Treiber: Steht der Herausgeber nicht unter
    # "Vertrauenswuerdige Herausgeber", fragt Windows interaktiv nach ("Moechten Sie diese Geraetesoftware
    # installieren?") und die unbeaufsichtigte Installation bleibt haengen. Die Installer der Hersteller
    # tragen das Zertifikat ebenfalls ein. Nur bei gueltiger Signatur (Kette bis zu einer Windows-Stammzertifizierungsstelle).
    param([string]$CatalogPath)
    if (-not (Test-Path -LiteralPath $CatalogPath)) { throw "Katalogdatei fehlt: $CatalogPath" }
    $sig = Get-AuthenticodeSignature -FilePath $CatalogPath
    if ([string]$sig.Status -ne 'Valid' -or -not $sig.SignerCertificate) {
        throw ("Signatur der Katalogdatei ist nicht gueltig ({0}): {1}" -f $sig.Status, $sig.StatusMessage)
    }
    $cert = $sig.SignerCertificate
    Write-PdLog ("Katalog signiert von: {0} (Fingerabdruck {1})" -f $cert.Subject, $cert.Thumbprint)
    if ($cert.Subject -like '*Microsoft Windows Hardware Compatibility Publisher*') {
        Write-PdLog 'WHQL-signiert - kein zusaetzliches Vertrauen noetig.'
        return ''
    }
    $store = New-Object System.Security.Cryptography.X509Certificates.X509Store('TrustedPublisher', 'LocalMachine')
    $store.Open('ReadWrite')
    try {
        $present = @($store.Certificates | Where-Object { $_.Thumbprint -eq $cert.Thumbprint })
        if ($present.Count -gt 0) {
            Write-PdLog 'Herausgeber steht bereits unter "Vertrauenswuerdige Herausgeber".'
        } else {
            $store.Add($cert)
            Write-PdLog 'Herausgeber zu "Vertrauenswuerdige Herausgeber" (Computer) hinzugefuegt.'
        }
    } finally {
        $store.Close()
    }
    return $cert.Thumbprint
}

function Assert-PdSpooler {
    $svc = Get-Service -Name Spooler
    if ([string]$svc.StartType -eq 'Disabled') {
        throw 'Die Druckwarteschlange (Dienst Spooler) ist deaktiviert.'
    }
    if ($svc.Status -ne 'Running') {
        Write-PdLog 'Starte Druckwarteschlange (Spooler)'
        Start-Service -Name Spooler
        $svc.WaitForStatus('Running', [TimeSpan]::FromSeconds(30))
    }
}

function Get-PdRegPath {
    param([string]$Kind, [string]$ProductId)
    return ('{0}\{1}\{2}' -f $script:RegRoot, $Kind, $ProductId)
}

function Get-PdMarker {
    param([string]$Kind, [string]$ProductId)
    $path = Get-PdRegPath $Kind $ProductId
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    $item = Get-ItemProperty -LiteralPath $path
    $result = @{}
    foreach ($p in $item.PSObject.Properties) {
        if ($p.Name -notlike 'PS*') { $result[$p.Name] = [string]$p.Value }
    }
    return $result
}

function Set-PdMarker {
    param([string]$Kind, [string]$ProductId, [hashtable]$Values)
    $path = Get-PdRegPath $Kind $ProductId
    if (-not (Test-Path -LiteralPath $path)) { New-Item -Path $path -Force | Out-Null }
    foreach ($k in $Values.Keys) {
        New-ItemProperty -LiteralPath $path -Name $k -Value ([string]$Values[$k]) -PropertyType String -Force | Out-Null
    }
}

function Remove-PdMarker {
    param([string]$Kind, [string]$ProductId)
    $path = Get-PdRegPath $Kind $ProductId
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force }
}

function Get-PdFileSha256 {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToUpperInvariant()
}

function Find-PdStoreInf {
    # Sucht im Windows-Treiberspeicher die INF, die byte-genau (SHA-256) der mitgelieferten entspricht.
    # So wird immer genau die verteilte Treiberversion verwendet, auch wenn aeltere Versionen vorhanden sind.
    param([string]$InfName, [string]$Sha256)
    $repo = Join-Path $env:SystemRoot 'System32\DriverStore\FileRepository'
    $filter = $InfName.ToLowerInvariant() + '_*'
    $dirs = @(Get-ChildItem -LiteralPath $repo -Directory -Filter $filter -ErrorAction SilentlyContinue)
    foreach ($d in $dirs) {
        $candidate = Join-Path $d.FullName $InfName
        if (Test-Path -LiteralPath $candidate) {
            if ((Get-PdFileSha256 $candidate) -eq $Sha256.ToUpperInvariant()) { return $candidate }
        }
    }
    return $null
}

function Get-PdX64Driver {
    param([string]$Name)
    $all = @(Get-PrinterDriver -Name $Name -ErrorAction SilentlyContinue)
    foreach ($d in $all) {
        if ([string]$d.PrinterEnvironment -eq 'Windows x64') { return $d }
    }
    return $null
}

function Install-PdPrinterDriver {
    # Installiert den Druckertreiber (Modell) aus dem Treiberspeicher. Gibt den verwendeten Treibernamen zurueck.
    param([string[]]$Names, [string]$InfName, [string]$Sha256, [string]$DriverPackage)
    $storeInf = Find-PdStoreInf $InfName $Sha256
    if (-not $storeInf) {
        throw ("Treiber {0} ist nicht im Treiberspeicher. Ist das Treiberpaket '{1}' installiert?" -f $InfName, $DriverPackage)
    }
    Write-PdLog "Treiber im Treiberspeicher: $storeInf"
    $errors = @()
    foreach ($name in $Names) {
        $existing = Get-PdX64Driver $name
        if ($existing -and ([string]$existing.InfPath -ieq $storeInf)) {
            Write-PdLog "Druckertreiber '$name' ist bereits in dieser Version installiert."
            return $name
        }
        try {
            Write-PdLog "Installiere Druckertreiber '$name'"
            Add-PrinterDriver -Name $name -InfPath $storeInf -ErrorAction Stop
            return $name
        } catch {
            $errors += ("'{0}': {1}" -f $name, $_.Exception.Message)
            if ($existing) {
                Write-PdLog ("Druckertreiber '{0}' ist bereits in anderer Version vorhanden ({1}) und wird weiter genutzt: {2}" -f $name, $existing.InfPath, $_.Exception.Message) 'WARN'
                return $name
            }
        }
    }
    throw ('Druckertreiber konnte nicht installiert werden: ' + ($errors -join '; '))
}

function Test-PdPortMatches {
    param($Existing, $Port)
    try {
        $wantProtocol = 1
        if ($Port.protocol -eq 'LPR') { $wantProtocol = 2 }
        if ([string]$Existing.PrinterHostAddress -ne [string]$Port.address) { return $false }
        if ([int]$Existing.Protocol -ne $wantProtocol) { return $false }
        if ($wantProtocol -eq 1 -and [int]$Existing.PortNumber -ne [int]$Port.portNumber) { return $false }
        if ($wantProtocol -eq 2 -and [string]$Existing.LprQueueName -ne [string]$Port.lprQueue) { return $false }
        if ([bool]$Existing.SNMPEnabled -ne [bool]$Port.snmp) { return $false }
        if ($Port.snmp -and ([string]$Existing.SNMPCommunity -ne [string]$Port.snmpCommunity)) { return $false }
        return $true
    } catch {
        # z. B. gleichnamiger Anschluss, der kein Standard-TCP/IP-Anschluss ist
        Write-PdLog ("Anschluss '{0}' laesst sich nicht vergleichen: {1}" -f $Port.name, $_.Exception.Message) 'WARN'
        return $false
    }
}

function Install-PdPort {
    param($Port)
    $existing = Get-PrinterPort -Name $Port.name -ErrorAction SilentlyContinue
    if ($existing) {
        if (Test-PdPortMatches $existing $Port) {
            Write-PdLog ("Anschluss '{0}' ist vorhanden und passt." -f $Port.name)
            return
        }
        Write-PdLog ("Anschluss '{0}' weicht ab und wird angepasst." -f $Port.name)
        try {
            $filter = "Name='{0}'" -f ($Port.name -replace "'", "\'")
            $wmi = Get-CimInstance -ClassName Win32_TCPIPPrinterPort -Filter $filter -ErrorAction Stop
            $protocol = 1
            if ($Port.protocol -eq 'LPR') { $protocol = 2 }
            $props = @{
                HostAddress = [string]$Port.address
                Protocol    = [uint32]$protocol
                SNMPEnabled = [bool]$Port.snmp
            }
            if ($protocol -eq 1) { $props.PortNumber = [uint32]$Port.portNumber }
            else { $props.Queue = [string]$Port.lprQueue; $props.ByteCount = [bool]$Port.lprByteCounting }
            if ($Port.snmp) { $props.SNMPCommunity = [string]$Port.snmpCommunity }
            Set-CimInstance -InputObject $wmi -Property $props -ErrorAction Stop
        } catch {
            Write-PdLog ("Anschluss konnte nicht angepasst werden, bestehende Einstellungen bleiben: {0}" -f $_.Exception.Message) 'WARN'
        }
        return
    }
    $params = @{ Name = [string]$Port.name }
    if ($Port.protocol -eq 'LPR') {
        $params.LprHostAddress = [string]$Port.address
        $params.LprQueueName = [string]$Port.lprQueue
        if ($Port.lprByteCounting) { $params.LprByteCounting = $true }
    } else {
        $params.PrinterHostAddress = [string]$Port.address
        $params.PortNumber = [int]$Port.portNumber
    }
    if ($Port.snmp) {
        $params.SNMP = 1
        $params.SNMPCommunity = [string]$Port.snmpCommunity
    }
    Write-PdLog ("Lege Anschluss '{0}' an ({1} {2})" -f $Port.name, $Port.protocol, $Port.address)
    Add-PrinterPort @params -ErrorAction Stop
}

function Remove-PdPortIfUnused {
    param([string]$PortName)
    if (-not (Test-PdValue $PortName)) { return }
    if (-not (Get-PrinterPort -Name $PortName -ErrorAction SilentlyContinue)) { return }
    $users = @(Get-Printer -ErrorAction SilentlyContinue | Where-Object { $_.PortName -eq $PortName })
    if ($users.Count -gt 0) {
        Write-PdLog ("Anschluss '{0}' wird noch von {1} Drucker(n) genutzt und bleibt erhalten." -f $PortName, $users.Count)
        return
    }
    for ($i = 1; $i -le 3; $i++) {
        try {
            Remove-PrinterPort -Name $PortName -ErrorAction Stop
            Write-PdLog "Anschluss '$PortName' entfernt."
            return
        } catch {
            if ($i -eq 3) {
                Write-PdLog ("Anschluss '{0}' konnte nicht entfernt werden: {1}" -f $PortName, $_.Exception.Message) 'WARN'
            } else {
                Start-Sleep -Seconds 2
            }
        }
    }
}

Export-ModuleMember -Function *-Pd*
