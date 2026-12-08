@echo off
setlocal
cd /d "%~dp0"
if not exist "local-secrets\relay.cmd" (
    py -3 setup.py || goto fail
)
call "local-secrets\relay.cmd"
py -3 relay.py
goto end
:fail
echo Failed to initialize local demo credentials.
:end
pause
