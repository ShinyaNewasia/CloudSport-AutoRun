@echo off
rem called by Windows Task Scheduler: YunSport-AutoRotate
cd /d "%~dp0"
if not exist _run mkdir _run
"%~dp0.venv\Scripts\python.exe" "%~dp0tools\auto_rotate.py" >> "%~dp0_run\auto_rotate.log" 2>&1
exit /b %ERRORLEVEL%
