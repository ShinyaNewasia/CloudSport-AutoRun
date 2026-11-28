@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
rem CloudSport WebUI launcher / merged build 2026-11-23
rem Port 8080 on this box belongs to llama-ui. Windows allows two sockets to
rem bind one port (SO_REUSEADDR), so web.py can "succeed" on 8080 while the
rem browser lands on llama-ui. Pick the first free port from 8082 upward.
rem Keep this file pure ASCII: cmd parses it in the OEM codepage before chcp
rem takes effect, and UTF-8 Chinese bytes break the line structure.
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [init] venv not found, creating and installing requirements...
    py -3 -m venv "%~dp0.venv"
    if errorlevel 1 goto failed
    "%~dp0.venv\Scripts\python.exe" -m pip install -q -r requirements.txt
    if errorlevel 1 goto failed
)

set "PORT=8082"
:findport
netstat -ano | findstr "LISTENING" | findstr ":!PORT! " >nul
if not errorlevel 1 (
    set /a PORT+=1
    if !PORT! gtr 8099 goto failed
    goto findport
)

echo [WebUI] started at http://127.0.0.1:!PORT!/
echo [WebUI] close this window to stop the service
"%~dp0.venv\Scripts\python.exe" -X utf8 web.py --port !PORT! %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo WebUI start failed, check the messages above.
pause
exit /b 1
