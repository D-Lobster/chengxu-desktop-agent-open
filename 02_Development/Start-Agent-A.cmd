@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "local-secrets\agent-a.cmd" (
    py -3 setup.py
    if errorlevel 1 exit /b 1
)
call "local-secrets\agent-a.cmd"
if not defined DC_SERVER set "DC_SERVER=http://127.0.0.1:8765"
if not defined DC_WORKSPACE set "DC_WORKSPACE=%USERPROFILE%\Developer"
if not exist "%DC_WORKSPACE%" mkdir "%DC_WORKSPACE%"

for /f "usebackq delims=" %%P in (`py -3 -c "import sys; print(sys.executable)"`) do set "PYEXE=%%P"
if not defined PYEXE (
    echo [FAIL] Cannot locate Python interpreter.
    exit /b 1
)
for %%P in ("%PYEXE%") do set "PYW=%%~dpPpythonw.exe"
if not exist "%PYW%" (
    echo [FAIL] pythonw.exe not found: %PYW%
    exit /b 1
)

start "Chengxu Agent A" "%PYW%" "%~dp0agent.py" --device device-a --server "%DC_SERVER%" --root "%DC_WORKSPACE%" --log "%~dp0agent-a-runtime.log"
echo Agent A launched in background. Approvals will appear as Windows dialogs.
exit /b 0
