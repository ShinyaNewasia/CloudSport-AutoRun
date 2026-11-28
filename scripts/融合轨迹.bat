@echo off
setlocal
chcp 65001 >nul
for %%I in ("%~dp0..") do set "CS_ROOT=%%~fI"
cd /d "%CS_ROOT%"
call "%CS_ROOT%\tools\python_env.bat" core
if errorlevel 1 goto env_failed
echo ============================================
echo   从现有轨迹里随机融合出 5 条新轨迹
echo   （每圈从不同源轨迹抽取，接缝自动校验）
echo ============================================
"%CLOUDSPORT_PYTHON%" "%CS_ROOT%\tools\fuse_track.py" --count 5
echo.
echo 生成结果在 tasks_else\tasklist_fused_*.json
echo 请在 WebUI 的轨迹页面预览并执行融合结果。
pause

exit /b
:env_failed
echo 环境准备失败，程序未启动。请检查上方提示。
pause
exit /b 1
