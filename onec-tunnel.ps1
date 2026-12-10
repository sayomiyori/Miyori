<#
  onec-tunnel.ps1 — outbound reverse tunnel from the 1C machine to the relay.

  Runs forever. Reconnects on its own after a power cut, a network blip, or a dead
  session. Writes a log next to itself so the operator can see why it last dropped.

  Why outbound: the server cannot reach this machine (home LAN, NAT). So this machine
  dials out and asks the relay to listen on its behalf:
      18771 -> the 1C reader  (catalog feed, mutual TLS)
      18770 -> the 1C web publication (OData + HTTP service)
#>

$ErrorActionPreference = 'Continue'

$Relay      = 'hp-onec-llm@195.208.123.14'
$Key        = 'C:\ProgramData\HardPro\onec_tunnel'
$KnownHosts = 'C:\ProgramData\HardPro\known_hosts'
$Log        = 'C:\ProgramData\HardPro\onec-tunnel.log'
$Ssh        = 'C:\Windows\System32\OpenSSH\ssh.exe'

# Remote forwards. Left = port opened on the relay, right = local service on this machine.
$Forwards = @(
    '127.0.0.1:18771:127.0.0.1:18771'
    '127.0.0.1:18770:127.0.0.1:80'
)

foreach ($dir in @('C:\ProgramData\HardPro')) {
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
}

function Write-Log([string]$Message) {
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
    Write-Host $line
}

if (-not (Test-Path $Ssh)) { Write-Log "ssh.exe not found at $Ssh"; exit 1 }
if (-not (Test-Path $Key)) { Write-Log "private key missing at $Key — run install-tunnel.ps1"; exit 1 }

$attempt = 0
while ($true) {
    $attempt++
    $args = @(
        '-N'
        '-T'
        '-o', 'BatchMode=yes'
        '-o', 'IdentitiesOnly=yes'
        '-o', 'ExitOnForwardFailure=yes'
        '-o', 'ServerAliveInterval=15'
        '-o', 'ServerAliveCountMax=3'
        '-o', 'ConnectTimeout=10'
        '-o', 'StrictHostKeyChecking=accept-new'
        '-o', "UserKnownHostsFile=$KnownHosts"
        '-i', $Key
    )
    foreach ($f in $Forwards) { $args += @('-R', $f) }
    $args += $Relay

    Write-Log "connect attempt #$attempt"
    $proc = Start-Process -FilePath $Ssh -ArgumentList $args -NoNewWindow -PassThru `
                          -RedirectStandardError 'C:\ProgramData\HardPro\ssh.err'
    $proc.WaitForExit()
    $code = $proc.ExitCode
    $err = ''
    if (Test-Path 'C:\ProgramData\HardPro\ssh.err') {
        $err = ((Get-Content 'C:\ProgramData\HardPro\ssh.err' -Tail 3) -join ' | ').Trim()
    }
    Write-Log "ssh exited code=$code $err"

    # Back off gently but never for long: a long power cut is the normal case here.
    $wait = [Math]::Min(60, 5 * $attempt)
    Start-Sleep -Seconds $wait
}
