@echo off
setlocal
cd /d "%~dp0"
title Chengxu - Stop Services
echo Stopping Chengxu processes...

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$ErrorActionPreference='Continue';" ^
 "$targets=Get-CimInstance Win32_Process | Where-Object {($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and ($_.CommandLine -match 'mcp_server.py --port 8765' -or $_.CommandLine -match 'agent.py --device device-a')} ;" ^
 "foreach($p in $targets){try{Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; Write-Host ('Stopped PID '+$p.ProcessId)}catch{Write-Warning ('Could not stop PID '+$p.ProcessId)}};" ^
 "$t=Get-CimInstance Win32_Process | Where-Object {$_.Name -eq 'tunnel-client.exe' -and $_.CommandLine -match 'chengxu-windows'};" ^
 "foreach($p in $t){try{Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; Write-Host ('Stopped Tunnel PID '+$p.ProcessId)}catch{Write-Warning $_}};" ^
 "Write-Host 'Stop request completed.'"
echo.
pause
