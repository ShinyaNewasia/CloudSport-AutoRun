@echo off
setlocal
chcp 65001 >nul
rem called by Windows Task Scheduler: YunSport-AutoRotate
for %%I in ("%~dp0..") do set "CS_ROOT=%%~fI"
cd /d "%CS_ROOT%"
call "%CS_ROOT%\tools\python_env.bat" core
if errorlevel 1 goto env_failed
if not exist "%CS_ROOT%\_run" mkdir "%CS_ROOT%\_run"
"%CLOUDSPORT_PYTHON%" "%CS_ROOT%\tools\auto_rotate.py" >> "%CS_ROOT%\_run\auto_rotate.log" 2>&1
exit /b %ERRORLEVEL%

:env_failed
exit /b 1
