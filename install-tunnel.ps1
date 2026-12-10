<#
  install-tunnel.ps1 — run ONCE on the 1C machine, in an elevated PowerShell.

  It does four things:
    1. creates an ed25519 key with no passphrase (a scheduled task cannot type one);
    2. registers a Scheduled Task that starts at boot, runs as SYSTEM, and survives logout;
    3. starts it immediately;
    4. prints the one line to paste into the relay's authorized_keys.

  Nothing here needs the operator to babysit it afterwards. A power cut restarts the
  machine; the task starts at boot; the loop reconnects itself.
#>

$ErrorActionPreference = 'Stop'
$Root = 'C:\ProgramData\HardPro'
$Key  = Join-Path $Root 'onec_tunnel'

if (-not (Test-Path $Root)) { New-Item -ItemType Directory -Path $Root -Force | Out-Null }

# 1. key
if (-not (Test-Path $Key)) {
    & 'C:\Windows\System32\OpenSSH\ssh-keygen.exe' -t ed25519 -f $Key -N '""' -C 'hardpro-onec-tunnel'
    Write-Host "key created: $Key"
} else {
    Write-Host "key already present: $Key"
}

# lock the key down: only SYSTEM and Administrators
$acl = New-Object System.Security.AccessControl.FileSecurity
$acl.SetAccessRuleProtection($true, $false)
$acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
    'SYSTEM', 'FullControl', 'Allow')))
$acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
    'BUILTIN\Administrators', 'FullControl', 'Allow')))
Set-Acl -Path $Key -AclObject $acl

# 2. scheduled task
$script = Join-Path $PSScriptRoot 'onec-tunnel.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $script)
$triggers = @(
    (New-ScheduledTaskTrigger -AtStartup),
    (New-ScheduledTaskTrigger -AtLogOn)
)
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew

Unregister-ScheduledTask -TaskName 'HardPro-OnecTunnel' -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName 'HardPro-OnecTunnel' `
    -Action $action -Trigger $triggers -Settings $settings `
    -User 'SYSTEM' -RunLevel Highest | Out-Null

Start-ScheduledTask -TaskName 'HardPro-OnecTunnel'
Write-Host 'task registered and started: HardPro-OnecTunnel'

# 3. the line for the relay
$pub = (Get-Content "$Key.pub" -Raw).Trim()
Write-Host ''
Write-Host '=== paste this into the relay (~/.ssh/authorized_keys on hp-onec-llm) ==='
Write-Host ('restrict,port-forwarding,permitlisten="127.0.0.1:18771",permitlisten="127.0.0.1:18770" ' + $pub)
Write-Host ''

Write-Host '=== BIOS / Windows checklist, once, by hand ==='
Write-Host '  1. BIOS: Restore AC Power Loss = Power On'
Write-Host '  2. Windows: disable Fast Startup (powercfg /h off)'
Write-Host '  3. Nothing else. No auto-login needed: the task runs as SYSTEM.'
Write-Host ''
Write-Host "log: $Root\onec-tunnel.log"
