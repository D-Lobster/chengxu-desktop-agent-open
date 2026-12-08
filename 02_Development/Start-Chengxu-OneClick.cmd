@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Chengxu Service Manager
where powershell.exe >nul 2>nul
if errorlevel 1 (
  echo [FAIL] Windows PowerShell was not found.
  pause
  exit /b 1
)
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Chengxu-Manager.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Chengxu Manager exited with code %RC%.
  pause
)
exit /b %RC%
