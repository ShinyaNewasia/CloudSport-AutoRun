@echo off
setlocal
chcp 65001 >nul
rem Interpreter discovery must not trigger a system Python installation.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
for %%I in ("%~dp0..") do set "CS_ROOT=%%~fI"
for %%I in ("%CS_ROOT%\..") do set "CS_ENV_ROOT=%%~fI"
set "CS_GROUP=%~1"
if not defined CS_GROUP set "CS_GROUP=core"
set "CS_LAUNCH="
if defined CLOUDSPORT_BOOTSTRAP_PY call :try "%CLOUDSPORT_BOOTSTRAP_PY%"
if exist "%CS_ENV_ROOT%\.venv\Scripts\python.exe" call :try "%CS_ENV_ROOT%\.venv\Scripts\python.exe"
call :try py -3.13
call :try py -3.12
call :try py -3.11
call :try py -3.10
call :try py -3
call :try python
call :try python3
if not defined CS_LAUNCH goto no_python
%CS_LAUNCH% -X utf8 "%CS_ROOT%\tools\bootstrap.py" --group "%CS_GROUP%"
if errorlevel 1 goto failed
endlocal & set "CLOUDSPORT_PYTHON=%CS_ENV_ROOT%\.venv\Scripts\python.exe"
exit /b 0

:try
if defined CS_LAUNCH exit /b 0
%* -I -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 exit /b 0
set "CS_LAUNCH=%*"
exit /b 0

:no_python
echo [ERROR] Python 3.10+ was not found. Install Python and enable its launcher or PATH option.
echo https://www.python.org/downloads/windows/
echo You can also set CLOUDSPORT_BOOTSTRAP_PY to your python.exe path.
:failed
endlocal & set "CLOUDSPORT_PYTHON="
exit /b 1
