# Druckerverteilung - Treiberpaket installieren (Treiber in den Windows-Treiberspeicher uebernehmen).
# Die eigentliche Druckertreiber-Installation je Modell erfolgt im Druckerpaket.
param(
    [Parameter(Mandatory = $true)][string]$ConfigPath,
    [string]$LogPath
)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PrinterDeploy.psm1') -Force -DisableNameChecking
Initialize-PdLog $LogPath
Reset-PdResult $ConfigPath

try {
    $cfg = Read-PdConfig $ConfigPath
    $base = Split-Path -Parent $ConfigPath
    Write-PdLog ("Treiberpaket {0} (Paketversion {1}): {2} von {3}, Treiberversion {4}" -f `
        $cfg.productId, $cfg.packageVersion, $cfg.infName, $cfg.provider, $cfg.driverVersion)
    Assert-PdSpooler

    $infPath = Join-Path $base $cfg.infPath
    if (-not (Test-Path -LiteralPath $infPath)) { throw "INF-Datei nicht gefunden: $infPath" }
    if ((Get-PdFileSha256 $infPath) -ne ([string]$cfg.infSha256).ToUpperInvariant()) {
        throw 'Pruefsumme der INF-Datei stimmt nicht - Paket unvollstaendig oder veraendert.'
    }

    $published = ''
    $trusted = ''
    $storeInf = Find-PdStoreInf $cfg.infName $cfg.infSha256
    if ($storeInf) {
        Write-PdLog "Treiber ist bereits im Treiberspeicher: $storeInf"
    } else {
        if (Test-PdValue $cfg.catalogPath) {
            $trusted = Add-PdTrustedPublisher (Join-Path $base $cfg.catalogPath)
        } else {
            Write-PdLog 'Keine Katalogdatei angegeben - Treiber ist vermutlich unsigniert.' 'WARN'
        }
        $pnputil = Join-Path $env:SystemRoot 'System32\pnputil.exe'
        $result = Invoke-PdNative $pnputil @('/add-driver', $infPath) 300
        # 0 = OK, 3010/1641 = OK mit Neustart, 259 = keine Geraete aktualisiert
        if (@(0, 259, 1641, 3010) -notcontains $result.ExitCode) {
            throw ("pnputil meldet Fehler {0}. Ist der Treiber signiert und vollstaendig?" -f $result.ExitCode)
        }
        if ($result.Output -match '(oem\d+\.inf)') { $published = $Matches[1] }
        $storeInf = Find-PdStoreInf $cfg.infName $cfg.infSha256
        if (-not $storeInf) { throw 'Der Treiber wurde nicht in den Treiberspeicher uebernommen.' }
        Write-PdLog "Treiber im Treiberspeicher: $storeInf"
    }

    $old = Get-PdMarker 'Drivers' $cfg.productId
    if (-not $published -and $old -and $old.ContainsKey('PublishedName')) { $published = $old['PublishedName'] }
    Set-PdMarker 'Drivers' $cfg.productId @{
        InfName        = $cfg.infName
        InfSha256      = $cfg.infSha256
        StoreInf       = $storeInf
        PublishedName  = $published
        TrustedPublisher = $trusted
        DriverVersion  = $cfg.driverVersion
        PackageVersion = $cfg.packageVersion
        InstalledAt    = (Get-Date -Format 's')
    }
    Write-PdLog 'Treiberpaket erfolgreich installiert.'
    Set-PdSuccess $ConfigPath
    exit 0
} catch {
    Write-PdLog $_.Exception.Message 'ERROR'
    exit 1
}
