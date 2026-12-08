@echo off
setlocal
cd /d "%~dp0"
if not exist "local-secrets\relay.cmd" (
  py -3 setup.py
  if errorlevel 1 exit /b 1
)
call "local-secrets\relay.cmd"
py -3 mcp_server.py --port 8765
exit /b %ERRORLEVEL%
