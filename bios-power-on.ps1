<#
  bios-power-on.ps1 — try to set "power on after AC loss" from inside Windows.

  A Scheduled Task cannot start a machine that has no power; it only runs once Windows is
  up. This script attacks the other half: the firmware setting. Some business machines
  accept it through a vendor WMI interface or CLI, which means no physical visit.

  Run:  powershell -ExecutionPolicy Bypass -File bios-power-on.ps1
        powershell -ExecutionPolicy Bypass -File bios-power-on.ps1 -Apply

  Without -Apply it only reports what it found and what it would run.
#>

[CmdletBinding()]
param(
    [switch]$Apply
)

$ErrorActionPreference = 'Continue'

function Section($t) { Write-Host ''; Write-Host "=== $t ===" }

$cs = Get-CimInstance Win32_ComputerSystem
$bb = Get-CimInstance Win32_BaseBoard
Write-Host ("vendor : " + $cs.Manufacturer)
Write-Host ("model  : " + $cs.Model)
Write-Host ("board  : " + $bb.Manufacturer + ' ' + $bb.Product)
$vendor = ("$($cs.Manufacturer) $($bb.Manufacturer)").ToLower()

# ------------------------------------------------------------------ HP
Section 'HP / HPE'
$hp = $null
try {
    $hp = Get-CimInstance -Namespace root\HP\InstrumentedBIOS -ClassName HP_BIOSSetting -ErrorAction Stop
} catch {
    Write-Host 'HP InstrumentedBIOS: not present'
}
if ($hp) {
    $names = @('Power On When AC Detected', 'After Power Loss', 'AC Power Recovery')
    $found = $hp | Where-Object { $names -contains $_.Name }
    if ($found) {
        $found | Select-Object Name, Value | Format-Table -AutoSize | Out-String | Write-Host
        if ($Apply) {
            $target = $found[0]
            $iface = Get-CimInstance -Namespace root\HP\InstrumentedBIOS -ClassName HP_BIOSSettingInterface
            $res = Invoke-CimMethod -InputObject $iface -MethodName SetBIOSSetting -Arguments @{
                Name = $target.Name; Value = 'On'; Password = ''
            }
            Write-Host ("apply -> return " + $res.return + ' ' + $res.Message)
        } else {
            Write-Host ("would run: SetBIOSSetting Name='" + $found[0].Name + "' Value='On'")
        }
    } else {
        Write-Host 'no AC-loss setting exposed by name; list what is there:'
        $hp | Where-Object { $_.Name -match 'power|ac' } | Select-Object Name, Value | Format-Table -AutoSize | Out-String | Write-Host
    }
}

# ------------------------------------------------------------------ Dell
Section 'Dell'
$cctk = @(
    'C:\Program Files (x86)\Dell\Command Configure\X86_64\cctk.exe',
    'C:\Program Files\Dell\Command Configure\X86_64\cctk.exe'
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($cctk) {
    Write-Host "cctk: $cctk"
    $current = & $cctk --acpowerrecovery 2>&1
    Write-Host ("current: " + ($current -join ' '))
    if ($Apply) {
        $out = & $cctk --acpowerrecovery=on 2>&1
        Write-Host ("apply   : " + ($out -join ' '))
    } else {
        Write-Host 'would run: cctk.exe --acpowerrecovery=on'
    }
} else {
    Write-Host 'Dell Command | Configure not installed (no remote path without it)'
}
try {
    $dcim = Get-CimInstance -Namespace root\dcim\sysman -ClassName DCIM_BIOSEnumeration -Filter "AttributeName='ACPowerRecovery'" -ErrorAction Stop
    if ($dcim) { Write-Host ("DCIM ACPowerRecovery current: " + ($dcim.CurrentValue -join ',')) }
} catch {
    Write-Host 'Dell DCIM WMI: not present'
}

# ------------------------------------------------------------------ Lenovo
Section 'Lenovo'
$len = $null
try {
    $len = Get-CimInstance -Namespace root\wmi -ClassName Lenovo_SetBiosSetting -ErrorAction Stop
} catch {
    Write-Host 'Lenovo_SetBiosSetting: not present'
}
if ($len) {
    Write-Host 'would set: "PowerOnAfterPowerLoss" -> Enabled (supervisor password may be required)'
    if ($Apply) {
        $res = Invoke-CimMethod -InputObject $len -MethodName SetBiosSetting -Arguments @{
            parameter = 'PowerOnAfterPowerLoss,Enabled'; return = ''
        }
        Write-Host ("apply -> " + ($res | Out-String))
    }
}

# ------------------------------------------------------------------ generic
Section 'Generic'
$bios = Get-CimInstance Win32_BIOS
Write-Host ("bios   : " + $bios.Manufacturer + ' ' + $bios.SMBIOSBIOSVersion + ' ' + $bios.ReleaseDate)
Write-Host 'If nothing above applied: the setting exists only in setup, and it needs one'
Write-Host 'physical visit. After that visit it stays solved forever.'
Write-Host ''
Write-Host 'Always also run:  powercfg /h off   (Fast Startup off, so a real boot happens)'
