@echo off
setlocal
chcp 65001 >nul
for %%I in ("%~dp0..") do set "CS_ROOT=%%~fI"
cd /d "%CS_ROOT%"
call "%CS_ROOT%\tools\python_env.bat" %1
if errorlevel 1 goto failed
echo Environment ready. You can now run ..\WebUI-Start.bat.
pause
exit /b 0
:failed
pause
exit /b 1
