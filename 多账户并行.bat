@echo off
cd /d "%~dp0"
echo ============================================
echo   多账户并行跑
echo   每个账户：独立配置 + 独立轨迹 + 独立日志
echo ============================================
echo 提示：先跑一次 dry-run 看计划更稳：
echo   .venv\Scripts\python.exe tools\multi_run.py --dry-run
echo.
".venv\Scripts\python.exe" tools\multi_run.py
pause
