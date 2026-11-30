# Druckerverteilung - Drucker mit Herstellertreiber und Standard-TCP/IP-Anschluss einrichten.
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
    $p = $cfg.printer
    $port = $cfg.port
    Write-PdLog ("Druckerpaket {0} (Paketversion {1}): '{2}' an {3} ({4})" -f `
        $cfg.productId, $cfg.packageVersion, $p.name, $port.address, $port.name)
    Assert-PdSpooler
    Import-Module PrintManagement -ErrorAction Stop

    # 1. Druckertreiber (Modell) aus dem Treiberspeicher installieren
    $driverName = Install-PdPrinterDriver -Names @($cfg.driver.names) -InfName $cfg.driver.infName `
        -Sha256 $cfg.driver.infSha256 -DriverPackage $cfg.driver.productId

    # 2. Standard-TCP/IP-Anschluss
    Install-PdPort $port

    # 3. Drucker anlegen oder angleichen (auch nach Umbenennung im Paket)
    $old = Get-PdMarker 'Printers' $cfg.productId
    $printer = Get-Printer -Name $p.name -ErrorAction SilentlyContinue
    if (-not $printer -and $old -and $old.ContainsKey('PrinterName') -and $old['PrinterName'] -ne $p.name) {
        if (Get-Printer -Name $old['PrinterName'] -ErrorAction SilentlyContinue) {
            Write-PdLog ("Benenne Drucker '{0}' um in '{1}'" -f $old['PrinterName'], $p.name)
            Rename-Printer -Name $old['PrinterName'] -NewName $p.name -ErrorAction Stop
            $printer = Get-Printer -Name $p.name -ErrorAction SilentlyContinue
        }
    }

    $extra = @{}
    if (Test-PdValue $p.location) { $extra.Location = [string]$p.location }
    if (Test-PdValue $p.comment) { $extra.Comment = [string]$p.comment }

    if ($printer) {
        Write-PdLog ("Drucker '{0}' ist vorhanden und wird angeglichen." -f $p.name)
        Set-Printer -Name $p.name -DriverName $driverName -PortName $port.name -ErrorAction Stop
        if ($extra.Count -gt 0) { Set-Printer -Name $p.name @extra -ErrorAction Stop }
    } else {
        Write-PdLog ("Lege Drucker '{0}' an (Treiber '{1}')" -f $p.name, $driverName)
        Add-Printer -Name $p.name -DriverName $driverName -PortName $port.name @extra -ErrorAction Stop
    }

    # 4. Voreinstellungen (nur was gesetzt ist; manche Treiber lehnen einzelne Werte ab)
    $d = $cfg.defaults
    if (Test-PdValue $d.paperSize) {
        try { Set-PrintConfiguration -PrinterName $p.name -PaperSize $d.paperSize -ErrorAction Stop; Write-PdLog "Papierformat: $($d.paperSize)" }
        catch { Write-PdLog ("Papierformat nicht gesetzt: {0}" -f $_.Exception.Message) 'WARN' }
    }
    if (Test-PdValue $d.duplex) {
        try { Set-PrintConfiguration -PrinterName $p.name -DuplexingMode $d.duplex -ErrorAction Stop; Write-PdLog "Duplex: $($d.duplex)" }
        catch { Write-PdLog ("Duplex nicht gesetzt: {0}" -f $_.Exception.Message) 'WARN' }
    }
    if ($null -ne $d.color) {
        try { Set-PrintConfiguration -PrinterName $p.name -Color ([bool]$d.color) -ErrorAction Stop; Write-PdLog "Farbe: $($d.color)" }
        catch { Write-PdLog ("Farbeinstellung nicht gesetzt: {0}" -f $_.Exception.Message) 'WARN' }
    }

    # 5. Alten Anschluss aufraeumen, falls sich die Adresse geaendert hat
    if ($old -and $old.ContainsKey('PortName') -and $old['PortName'] -ne $port.name) {
        Remove-PdPortIfUnused $old['PortName']
    }

    $check = Get-Printer -Name $p.name -ErrorAction Stop
    Write-PdLog ("Ergebnis: Drucker '{0}', Treiber '{1}', Anschluss '{2}'" -f $check.Name, $check.DriverName, $check.PortName)
    Set-PdMarker 'Printers' $cfg.productId @{
        PrinterName    = $p.name
        PortName       = $port.name
        DriverName     = $driverName
        Address        = $port.address
        PackageVersion = $cfg.packageVersion
        InstalledAt    = (Get-Date -Format 's')
    }
    Write-PdLog 'Drucker erfolgreich eingerichtet.'
    Set-PdSuccess $ConfigPath
    exit 0
} catch {
    Write-PdLog $_.Exception.Message 'ERROR'
    exit 1
}
