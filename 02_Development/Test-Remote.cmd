@echo off
setlocal
cd /d "%~dp0"
if not exist "local-secrets\client.cmd" (
    py -3 setup.py || goto fail
)
call "local-secrets\client.cmd"
py -3 client.py list_devices
py -3 client.py device_status --device device-a
py -3 client.py list_directory .
py -3 client.py read_file hello.txt
goto end
:fail
echo Local demo credentials are not available.
:end
pause
