@echo off
setlocal
cd /d "%~dp0"
set "KEYFILE=%~dp0local-secrets\control-plane-api-key.dpapi"
if exist "%KEYFILE%" (
  del /f /q "%KEYFILE%"
  if exist "%KEYFILE%" (
    echo [FAIL] Could not remove the encrypted Runtime API Key.
    pause
    exit /b 1
  )
  echo [OK] Encrypted Runtime API Key removed.
  echo The next Tunnel startup will request a new key and protect it with DPAPI.
) else (
  echo No saved Runtime API Key was found.
)
pause
