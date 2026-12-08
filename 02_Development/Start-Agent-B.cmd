@echo off
setlocal
cd /d "%~dp0"
if not exist "local-secrets\agent-b.cmd" (
    py -3 setup.py || goto fail
)
call "local-secrets\agent-b.cmd"
if not defined DC_SERVER set "DC_SERVER=http://127.0.0.1:8765"
if not defined DC_WORKSPACE set "DC_WORKSPACE=%~dp0workspace-b"
py -3 agent.py --device device-b --server "%DC_SERVER%" --root "%DC_WORKSPACE%" --log agent-b.log
goto end
:fail
echo Failed to initialize local demo credentials.
:end
pause
