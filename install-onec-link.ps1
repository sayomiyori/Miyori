<#
  install-onec-link.ps1 — ONE paste, run once, on the 1C machine, in an elevated PowerShell.

  After this, the 1C link comes back by itself after a power cut, a reboot, or a network
  drop. No terminal, no manual ssh, no operator.

  What it does:
    1. creates an ed25519 key with no passphrase (a SYSTEM task cannot type one);
    2. writes the reconnect loop next to the key;
    3. registers HardPro-OnecLink: starts at boot, runs as SYSTEM, restarts on failure;
    4. prints the one line that has to go into the relay's authorized_keys.

  Adjust $ReaderPort only if the reader does not listen on 18771 locally.
#>

$ErrorActionPreference = 'Stop'

$Root       = 'C:\ProgramData\HardPro'
$Key        = Join-Path $Root 'onec_tunnel'
$Loop       = Join-Path $Root 'onec-link-loop.ps1'
$Relay      = 'hp-onec-llm@195.208.123.14'
$ReaderPort = 18771
$WebPort    = 80
$TaskName   = 'HardPro-OnecLink'

if (-not (Test-Path $Root)) { New-Item -ItemType Directory -Path $Root -Force | Out-Null }

# ---------------------------------------------------------------- 1. key
if (-not (Test-Path $Key)) {
    & 'C:\Windows\System32\OpenSSH\ssh-keygen.exe' -q -t ed25519 -f $Key -N '""' -C 'hardpro-onec-link' | Out-Null
    Write-Host "key created: $Key"
} else {
    Write-Host "key already present: $Key"
}
try {
    $acl = New-Object System.Security.AccessControl.FileSecurity
    $acl.SetAccessRuleProtection($true, $false)
    $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM', 'FullControl', 'Allow')))
    $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule('BUILTIN\Administrators', 'FullControl', 'Allow')))
    Set-Acl -Path $Key -AclObject $acl
} catch {
    Write-Host "ACL: could not tighten ($($_.Exception.Message)); the key stays readable by Administrators"
}

# ---------------------------------------------------------------- 2. loop
$loopBody = @'
$ErrorActionPreference = 'Continue'
$Relay = '__RELAY__'
$Key   = '__KEY__'
$Log   = 'C:\ProgramData\HardPro\onec-link.log'
$Ssh   = 'C:\Windows\System32\OpenSSH\ssh.exe'
$Known = 'C:\ProgramData\HardPro\known_hosts'
$Forwards = @('__F1__', '__F2__')

function Write-Log([string]$m) {
    Add-Content -Path $Log -Value ('{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding UTF8
}

$attempt = 0
while ($true) {
    $attempt++
    $a = @('-N','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ExitOnForwardFailure=yes',
           '-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-o','ConnectTimeout=10',
           '-o','StrictHostKeyChecking=accept-new','-o',"UserKnownHostsFile=$Known",'-i',$Key)
    foreach ($f in $Forwards) { $a += @('-R', $f) }
    $a += $Relay
    Write-Log "connect attempt #$attempt"
    try {
        $p = Start-Process -FilePath $Ssh -ArgumentList $a -NoNewWindow -PassThru `
             -RedirectStandardError 'C:\ProgramData\HardPro\ssh.err'
        $p.WaitForExit()
        Write-Log ("ssh exited code=" + $p.ExitCode)
    } catch {
        Write-Log ("start failed: " + $_.Exception.Message)
    }
    Start-Sleep -Seconds ([Math]::Min(60, 5 * $attempt))
}
'@

$loopBody = $loopBody.Replace('__RELAY__', $Relay)
$loopBody = $loopBody.Replace('__KEY__', $Key)
$loopBody = $loopBody.Replace('__F1__', "127.0.0.1:18771:127.0.0.1:$ReaderPort")
$loopBody = $loopBody.Replace('__F2__', "127.0.0.1:18770:127.0.0.1:$WebPort")

# Write a boot marker at start. After a power cut this line is the proof that the machine
# came up by itself, without anyone pressing the button.
$boot = @'
try {
    $os = Get-CimInstance Win32_OperatingSystem
    Write-Log ("boot: last boot " + $os.LastBootUpTime + " | uptime " + ((Get-Date) - $os.LastBootUpTime).TotalMinutes.ToString('0.0') + " min")
} catch {
    Write-Log "boot: last boot time unavailable"
}
'@
$loopBody = $loopBody.Replace('$attempt = 0', $boot + "`r`n" + '$attempt = 0')

Set-Content -Path $Loop -Value $loopBody -Encoding UTF8
Write-Host "loop written: $Loop"

# ---------------------------------------------------------------- 3. task
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $Loop)
$triggers = @(
    (New-ScheduledTaskTrigger -AtStartup),
    (New-ScheduledTaskTrigger -AtLogOn)
)
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -User 'SYSTEM' -RunLevel Highest | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "task registered and started: $TaskName"

# ---------------------------------------------------------------- 4. relay line
$pub = (Get-Content "$Key.pub" -Raw).Trim()
Write-Host ''
Write-Host '=== paste this into ~/.ssh/authorized_keys on the relay (hp-onec-llm) ==='
Write-Host ('restrict,port-forwarding,permitlisten="127.0.0.1:18771",permitlisten="127.0.0.1:18770" ' + $pub)
Write-Host ''
Write-Host '=== one-time firmware settings ==='
Write-Host '  BIOS/UEFI : Restore AC Power Loss = Power On'
Write-Host '  Windows   : powercfg /h off   (no Fast Startup, so a real boot happens)'
Write-Host '  Windows   : Windows Update -> do not disable the "OpenSSH Client" feature'
Write-Host ''
Write-Host "logs: $Root\onec-link.log  and  $Root\ssh.err"
