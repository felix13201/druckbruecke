# Druckerverteilung - Treiberpaket entfernen.
# Der Treiber wird nur entfernt, wenn ihn kein Drucker mehr nutzt. Fehler hier sind nie fatal.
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
    Write-PdLog ("Entferne Treiberpaket {0} ({1})" -f $cfg.productId, $cfg.infName)
    Assert-PdSpooler
    $marker = Get-PdMarker 'Drivers' $cfg.productId

    $storeInf = Find-PdStoreInf $cfg.infName $cfg.infSha256
    if (-not $storeInf) {
        Write-PdLog 'Treiber ist nicht (mehr) im Treiberspeicher.'
        Remove-PdMarker 'Drivers' $cfg.productId
        Set-PdSuccess $ConfigPath
        exit 0
    }

    $drivers = @(Get-PrinterDriver -ErrorAction SilentlyContinue | Where-Object { [string]$_.InfPath -ieq $storeInf })
    $driverNames = @($drivers | ForEach-Object { [string]$_.Name })
    $users = @(Get-Printer -ErrorAction SilentlyContinue | Where-Object { $driverNames -contains [string]$_.DriverName })
    if ($users.Count -gt 0) {
        $list = (@($users | ForEach-Object { $_.Name }) -join ', ')
        Write-PdLog "Treiber wird noch genutzt von: $list - Treiber bleibt installiert." 'WARN'
        Remove-PdMarker 'Drivers' $cfg.productId
        Set-PdSuccess $ConfigPath
        exit 0
    }

    foreach ($d in $drivers) {
        try {
            Remove-PrinterDriver -Name $d.Name -PrinterEnvironment $d.PrinterEnvironment -ErrorAction Stop
            Write-PdLog ("Druckertreiber '{0}' entfernt." -f $d.Name)
        } catch {
            Write-PdLog ("Druckertreiber '{0}' konnte nicht entfernt werden: {1}" -f $d.Name, $_.Exception.Message) 'WARN'
        }
    }

    $published = ''
    if ($marker -and $marker.ContainsKey('PublishedName')) { $published = $marker['PublishedName'] }
    if (-not $published) {
        try {
            $match = @(Get-WindowsDriver -Online -All -ErrorAction Stop | Where-Object { [string]$_.OriginalFileName -ieq $storeInf })
            if ($match.Count -gt 0) { $published = [string]$match[0].Driver }
        } catch {
            Write-PdLog ("Treiberspeicher konnte nicht abgefragt werden: {0}" -f $_.Exception.Message) 'WARN'
        }
    }
    if ($published) {
        $pnputil = Join-Path $env:SystemRoot 'System32\pnputil.exe'
        $result = Invoke-PdNative $pnputil @('/delete-driver', $published)
        if ($result.ExitCode -ne 0) {
            Write-PdLog 'Treiberpaket bleibt im Treiberspeicher (wird evtl. noch verwendet).' 'WARN'
        }
    } else {
        Write-PdLog 'Veroeffentlichter Name (oemNN.inf) unbekannt - Treiber bleibt im Treiberspeicher.' 'WARN'
    }
    Remove-PdMarker 'Drivers' $cfg.productId
    Write-PdLog 'Treiberpaket entfernt.'
    Set-PdSuccess $ConfigPath
    exit 0
} catch {
    Write-PdLog $_.Exception.Message 'ERROR'
    # Entfernen des Treibers ist nie kritisch fuer den Client
    Set-PdSuccess $ConfigPath
    exit 0
}
