@echo off
setlocal
chcp 65001 >nul
for %%I in ("%~dp0..") do set "CS_ROOT=%%~fI"
cd /d "%CS_ROOT%"
call "%CS_ROOT%\tools\python_env.bat" core
if errorlevel 1 goto env_failed
echo ============================================
echo   读取设备信息；确认登录后才绑定账户
echo ============================================
echo 默认先展示设备信息；选择不登录时不会写入账户或当前配置。
echo 无线连接可用：scripts\抓取设备.bat --connect 手机IP:连接端口
echo 明确登录并绑定：scripts\抓取设备.bat --bind --username 学号
echo.
"%CLOUDSPORT_PYTHON%" "%CS_ROOT%\tools\grab_device.py" %*
pause

exit /b
:env_failed
echo 环境准备失败，程序未启动。请检查上方提示。
pause
exit /b 1
