@echo off
setlocal
cd /d "%~dp0"
echo.
echo ==========================================
echo       Chengxu - Service Startup
echo ==========================================
echo.

if not exist "local-secrets\relay.cmd" (
    py -3 setup.py || goto fail
)
if not exist "local-secrets\agent-a.cmd" (
    py -3 setup.py || goto fail
)

echo [1/4] Checking Relay...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue; if($p){exit 0}else{exit 1}"
if errorlevel 1 (
    echo       Starting Relay hidden in background...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$p=Start-Process -FilePath $env:ComSpec -ArgumentList '/c','Start-MCP-Server.cmd' -WorkingDirectory '%~dp0' -WindowStyle Hidden -RedirectStandardOutput '%~dp0relay-runtime.out' -RedirectStandardError '%~dp0relay-runtime.err' -PassThru; Set-Content -LiteralPath '%~dp0relay.pid' -Value $p.Id"
) else (
    echo       Relay already running.
)

echo [2/4] Waiting for Relay health...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ok=$false; for($i=0;$i -lt 40;$i++){try{$r=Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/healthz' -TimeoutSec 1; if($r.StatusCode -eq 200 -and $r.Content -match 'chengxu-mcp'){$ok=$true;break}}catch{}; Start-Sleep -Milliseconds 500}; if($ok){Write-Host '       Relay healthy.' -ForegroundColor Green; exit 0}else{Write-Host '       Relay health check failed. Inspect relay-runtime.err' -ForegroundColor Red; exit 1}"
if errorlevel 1 goto fail

echo [3/4] Checking Agent A...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p=Get-CimInstance Win32_Process | Where-Object {($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -match 'agent.py --device device-a'}; if($p){exit 0}else{exit 1}"
if errorlevel 1 (
    echo       Starting Agent A hidden...
    call "%~dp0Start-Agent-A.cmd"
    if errorlevel 1 goto fail
) else (
    echo       Agent A already running.
)

echo [4/4] Waiting for Agent registration...
timeout /t 3 /nobreak >nul
echo.
echo Chengxu local services ready.
echo Relay: hidden background process
echo Agent: hidden background process with Windows approval dialogs
echo MCP:   http://127.0.0.1:8765/mcp
echo.
exit /b 0

:fail
echo.
echo Chengxu startup failed. Check relay-runtime.err and agent-a-runtime.log.
exit /b 1
