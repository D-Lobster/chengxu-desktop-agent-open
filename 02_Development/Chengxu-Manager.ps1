$ErrorActionPreference = "Stop"
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = (py -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
if (!$python -or !(Test-Path $python)) { throw "Python 3 not found." }
$pythonw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
if (!(Test-Path $pythonw)) { throw "pythonw.exe not found." }
. (Join-Path $base 'Chengxu-Proxy.ps1')
$logs = Join-Path $base "logs"
New-Item -ItemType Directory -Path $logs -Force | Out-Null
$managerLog = Join-Path $logs "manager.log"

function Log([string]$message) {
    Add-Content -LiteralPath $managerLog -Value ("{0} {1}" -f (Get-Date -Format s), $message) -Encoding UTF8
}
function Load-CmdEnv([string]$file) {
    if (!(Test-Path $file)) { throw "Missing credentials file: $file" }
    foreach ($line in Get-Content -LiteralPath $file) {
        if ($line -match '^\s*set\s+"?([A-Za-z_][A-Za-z0-9_]*)=(.*?)"?\s*$') {
            [Environment]::SetEnvironmentVariable($matches[1], $matches[2].Trim('"'), "Process")
        }
    }
}
function Ensure-TunnelRuntimeApiKey {
    # StartTunnel launches its child PowerShell process hidden. Collect the
    # first-use secret here in the visible manager console before that happens.
    $apiKeyFile = Join-Path $base "local-secrets\control-plane-api-key.dpapi"
    if (Test-Path -LiteralPath $apiKeyFile) { return }

    $secretDir = Split-Path -Parent $apiKeyFile
    New-Item -ItemType Directory -Path $secretDir -Force | Out-Null

    Write-Host ""
    Write-Host "First-time OpenAI Secure MCP Tunnel setup." -ForegroundColor Yellow
    Write-Host "Create a Restricted Runtime API Key with Tunnels Read + Use."
    Write-Host "The key is protected with Windows DPAPI for this Windows user."
    $secure = Read-Host "OpenAI Runtime API Key" -AsSecureString
    if ($null -eq $secure -or $secure.Length -eq 0) {
        if ($null -ne $secure) { $secure.Dispose() }
        throw "No OpenAI Runtime API Key was entered."
    }

    $tempFile = "$apiKeyFile.tmp"
    try {
        $encrypted = ConvertFrom-SecureString -SecureString $secure
        Set-Content -LiteralPath $tempFile -Value $encrypted -Encoding ASCII
        Move-Item -LiteralPath $tempFile -Destination $apiKeyFile -Force
        Log "OpenAI Runtime API Key initialized with Windows DPAPI CurrentUser."
        Write-Host "Runtime API Key saved to the local DPAPI store." -ForegroundColor Green
    }
    finally {
        $secure.Dispose()
        if (Test-Path -LiteralPath $tempFile) {
            Remove-Item -LiteralPath $tempFile -Force -ErrorAction SilentlyContinue
        }
    }
}
function HttpOk([string]$url) {
    try { $r = Invoke-WebRequest -UseBasicParsing $url -TimeoutSec 2; return ($r.StatusCode -eq 200) }
    catch { return $false }
}
function RelayProc {
    Get-CimInstance Win32_Process | Where-Object { $_.Name -eq "python.exe" -and $_.CommandLine -match "mcp_server.py --port 8765" } | Select-Object -First 1
}
function AgentProc {
    Get-CimInstance Win32_Process | Where-Object { $_.Name -eq "pythonw.exe" -and $_.CommandLine -match "agent.py.*--device device-a" } | Select-Object -First 1
}
function AgentProcStale {
    $p = AgentProc
    if (!$p) { return $false }
    $source = Join-Path $base "agent.py"
    if (!(Test-Path $source)) { return $false }
    $sourceTime = (Get-Item -LiteralPath $source).LastWriteTime
    $started = $p.CreationDate
    return ($started -lt $sourceTime.AddSeconds(-1))
}
function TunnelProc {
    Get-CimInstance Win32_Process | Where-Object { $_.Name -eq "tunnel-client.exe" -and $_.CommandLine -match "run --profile chengxu-windows" } | Select-Object -First 1
}
function ConsoleProc {
    Get-CimInstance Win32_Process | Where-Object { $_.Name -eq "pythonw.exe" -and $_.CommandLine -match "web_console.py" } | Select-Object -First 1
}
function StartConsole {
    if ((ConsoleProc) -and (HttpOk "http://127.0.0.1:8090/")) { return }
    $out = Join-Path $logs "console.stdout.log"
    $err = Join-Path $logs "console.stderr.log"
    Start-Process -FilePath $pythonw -ArgumentList @((Join-Path $base "web_console.py")) -WorkingDirectory $base -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err | Out-Null
    $ready = $false
    for ($i=0; $i -lt 20; $i++) {
        if ((ConsoleProc) -and (HttpOk "http://127.0.0.1:8090/")) { $ready = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (!$ready) { throw "Web Console startup failed. See $err" }
    Log "Web Console started at http://127.0.0.1:8090/"
}
function StartRelay {
    if (HttpOk "http://127.0.0.1:8765/healthz") { return }
    Load-CmdEnv (Join-Path $base "local-secrets\relay.cmd")
    if (!$env:DC_CLIENT_TOKEN -or !$env:DC_DEVICE_TOKENS) { throw "Relay credentials missing." }
    $out = Join-Path $logs "relay.stdout.log"
    $err = Join-Path $logs "relay.stderr.log"
    Start-Process -FilePath $python -ArgumentList @("mcp_server.py","--port","8765") -WorkingDirectory $base -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err | Out-Null
    $ready = $false
    for ($i=0; $i -lt 20; $i++) {
        if (HttpOk "http://127.0.0.1:8765/healthz") { $ready = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (!$ready) {
        $detail = if (Test-Path $err) { Get-Content $err -Tail 10 | Out-String } else { "No stderr log." }
        throw "Relay startup failed: $detail"
    }
    Log "Relay started."
}
function StartAgent {
    param([switch]$ForceRestart)
    $existing = AgentProc
    if ($existing -and !(AgentProcStale)) { return }
    if ($existing -and (AgentProcStale)) {
        if (!$ForceRestart) {
            Log ("Agent source is newer than running process; deferred restart to avoid interrupting active work. Press [2] when safe.")
            return
        }
        Log ("Operator requested restart of stale Agent PID " + $existing.ProcessId)
        Stop-Process -Id $existing.ProcessId -Force
        Start-Sleep -Milliseconds 500
    }
    Load-CmdEnv (Join-Path $base "local-secrets\agent-a.cmd")
    if (!$env:DC_AGENT_TOKEN) { throw "Agent token missing." }
    if (!$env:DC_SERVER) { $env:DC_SERVER = "http://127.0.0.1:8765" }
    if (!$env:DC_WORKSPACE) { $env:DC_WORKSPACE = Join-Path $env:USERPROFILE "Developer" }
    if (!(Test-Path -LiteralPath $env:DC_WORKSPACE)) { New-Item -ItemType Directory -Path $env:DC_WORKSPACE -Force | Out-Null }
    $log = Join-Path $logs "agent-a.log"
    Start-Process -FilePath $pythonw -ArgumentList @((Join-Path $base "agent.py"),"--device","device-a","--server",$env:DC_SERVER,"--root",$env:DC_WORKSPACE,"--log",$log) -WorkingDirectory $base -WindowStyle Hidden | Out-Null
    $ready = $false
    for ($i=0; $i -lt 20; $i++) {
        if (AgentProc) { $ready = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (!$ready) { throw "Agent A process failed to start. See $log" }
    Log "Agent A launched."
}
function StartTunnel {
    if ((TunnelProc) -and (HttpOk "http://127.0.0.1:8088/healthz")) { return }
    Ensure-TunnelRuntimeApiKey
    $ps = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $script = Join-Path $base "Start-Chengxu-Tunnel.ps1"
    $out = Join-Path $logs "tunnel.stdout.log"
    $err = Join-Path $logs "tunnel.stderr.log"
    $tunnelChild = Start-Process -PassThru -FilePath $ps -ArgumentList @("-NoLogo","-NoProfile","-ExecutionPolicy","Bypass","-File",('"' + $script + '"')) -WorkingDirectory $base -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err
    $ready = $false
    for ($i=0; $i -lt 30; $i++) {
        if ((TunnelProc) -and (HttpOk "http://127.0.0.1:8088/healthz")) { $ready = $true; break }
        if ($tunnelChild.HasExited) { break }
        Start-Sleep -Seconds 1
    }
    if (!$ready) {
        $detail = Get-Content -LiteralPath $err,$out -Tail 30 -ErrorAction SilentlyContinue | Out-String
        throw ("Tunnel failed readiness check: " + (Get-CxTunnelFailure $detail) + (Get-CxTunnelRoute))
    }
    Log "Tunnel started."
}
function StartAll { StartRelay; StartAgent; StartTunnel; StartConsole }
function StopAll {
    foreach ($p in @((ConsoleProc),(TunnelProc),(AgentProc),(RelayProc))) {
        if ($p) { try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; Log ("Stopped PID " + $p.ProcessId) } catch { Log ("Stop failed: " + $_.Exception.Message) } }
    }
}
try {
    StartAll
    Log "Manager started."
    while ($true) {
        Clear-Host
        Write-Host "============================================" -ForegroundColor Cyan
        Write-Host "       CHENGXU SERVICE MANAGER v0.8.3" -ForegroundColor Cyan
        Write-Host "============================================" -ForegroundColor Cyan
        $relayState = if (HttpOk "http://127.0.0.1:8765/healthz") { "ONLINE" } else { "OFFLINE" }
        $agentState = if (!(AgentProc)) { "OFFLINE" } elseif (AgentProcStale) { "STALE - RESTARTING" } else { "ONLINE" }
        $tunnelState = if ((TunnelProc) -and (HttpOk "http://127.0.0.1:8088/healthz")) { "ONLINE" } else { "OFFLINE" }
        $consoleState = if ((ConsoleProc) -and (HttpOk "http://127.0.0.1:8090/")) { "ONLINE" } else { "OFFLINE" }
        Write-Host ("Relay   : " + $relayState)
        Write-Host ("Agent A : " + $agentState)
        Write-Host ("Tunnel  : " + $tunnelState + (Get-CxTunnelRoute))
        Write-Host ("Console : " + $consoleState + "  http://127.0.0.1:8090/")
        Write-Host ""
        Write-Host "[R] Refresh  [L] Logs  [1] Restart Relay  [2] Restart Agent  [3] Restart Tunnel  [A] Restart All  [Q] Quit"
        Write-Host "Auto-check every 10 seconds."
        $deadline = (Get-Date).AddSeconds(10)
        $key = $null
        while ((Get-Date) -lt $deadline -and !$key) {
            try { if ([Console]::KeyAvailable) { $key = [Console]::ReadKey($true).KeyChar.ToString().ToUpperInvariant(); break } } catch { }
            if (!(HttpOk "http://127.0.0.1:8765/healthz")) { Log "Relay unhealthy; restarting."; StartRelay }
            if (!(AgentProc)) {
                Log "Agent missing; restarting."
                StartAgent
            }
            elseif (AgentProcStale) {
                if (!$script:AgentStaleNotified) {
                    Log "Agent source changed; waiting for safe operator restart with [2]."
                    $script:AgentStaleNotified = $true
                }
            }
            else {
                $script:AgentStaleNotified = $false
            }
            if (!(ConsoleProc) -or !(HttpOk "http://127.0.0.1:8090/")) {
                Log "Web Console unhealthy; restarting."
                $p = ConsoleProc
                if ($p) { Stop-Process -Id $p.ProcessId -Force }
                Start-Sleep -Milliseconds 500
                StartConsole
            }
            if (!(TunnelProc) -or !(HttpOk "http://127.0.0.1:8088/healthz")) {
                Log "Tunnel unhealthy; restarting."
                $p = TunnelProc
                if ($p) { Stop-Process -Id $p.ProcessId -Force }
                Start-Sleep -Seconds 1
                StartTunnel
            }
            Start-Sleep -Seconds 2
        }
        switch ($key) {
            "R" {}
            "L" { Clear-Host; if (Test-Path $managerLog) { Get-Content $managerLog -Tail 40 }; Read-Host "Enter to return" | Out-Null }
            "1" { $p=RelayProc; if($p){Stop-Process -Id $p.ProcessId -Force}; Start-Sleep -Seconds 1; StartRelay }
            "2" { $p=AgentProc; if($p){Stop-Process -Id $p.ProcessId -Force}; Start-Sleep -Seconds 1; StartAgent }
            "3" { $p=TunnelProc; if($p){Stop-Process -Id $p.ProcessId -Force}; Start-Sleep -Seconds 1; StartTunnel }
            "A" { StopAll; Start-Sleep -Seconds 1; StartAll }
            "Q" { StopAll; Log "Manager stopped by operator."; return }
        }
    }
} catch {
    Log ("FATAL: " + $_.Exception.Message)
    Write-Host $_.Exception.Message -ForegroundColor Red
    Read-Host "Enter to close" | Out-Null
    exit 1
}
