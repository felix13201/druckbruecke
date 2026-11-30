# Druckerverteilung - Drucker entfernen (Treiber bleibt, er gehoert zum Treiberpaket).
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
    Write-PdLog ("Entferne Druckerpaket {0}" -f $cfg.productId)
    Assert-PdSpooler
    Import-Module PrintManagement -ErrorAction Stop

    $old = Get-PdMarker 'Printers' $cfg.productId
    $targets = @()
    if ($old -and $old.ContainsKey('PrinterName')) {
        $targets += [pscustomobject]@{ Name = $old['PrinterName']; Port = $old['PortName']; Owned = $true }
    }
    if (-not ($targets | Where-Object { $_.Name -eq $cfg.printer.name })) {
        # Ohne Markierung nur entfernen, wenn der Drucker eindeutig zu diesem Paket passt (gleicher Anschluss)
        $targets += [pscustomobject]@{ Name = $cfg.printer.name; Port = $cfg.port.name; Owned = $false }
    }

    foreach ($t in $targets) {
        $printer = Get-Printer -Name $t.Name -ErrorAction SilentlyContinue
        if (-not $printer) { continue }
        if (-not $t.Owned -and [string]$printer.PortName -ne [string]$t.Port) {
            Write-PdLog ("Drucker '{0}' nutzt einen anderen Anschluss ({1}) und wird nicht angetastet." -f $t.Name, $printer.PortName) 'WARN'
            continue
        }
        Write-PdLog ("Entferne Drucker '{0}'" -f $t.Name)
        Remove-Printer -Name $t.Name -ErrorAction Stop
    }
    foreach ($t in $targets) { Remove-PdPortIfUnused $t.Port }

    Remove-PdMarker 'Printers' $cfg.productId
    Write-PdLog 'Drucker entfernt.'
    Set-PdSuccess $ConfigPath
    exit 0
} catch {
    Write-PdLog $_.Exception.Message 'ERROR'
    exit 1
}
