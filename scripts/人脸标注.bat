@echo off
setlocal
chcp 65001 >nul
for %%I in ("%~dp0..") do set "CS_ROOT=%%~fI"
cd /d "%CS_ROOT%"
call "%CS_ROOT%\tools\python_env.bat" face
if errorlevel 1 goto env_failed
echo ============================================
echo   自拍照 -^> 云运动人脸标注 JSON
echo   （纯本地检测，照片不上传）
echo ============================================
echo.
set "PHOTO="
set /p PHOTO=把自拍照拖进来或输入路径，然后回车：
if not defined PHOTO goto end
set "PHOTO=%PHOTO:"=%"
"%CLOUDSPORT_PYTHON%" "%CS_ROOT%\tools\detect_face.py" "%PHOTO%"
echo.
echo 标注文件生成在照片旁边的 xxx.face.json
echo 跑的时候这样用：
echo   ..\.venv\Scripts\python.exe main.py --face-photo "照片" --face-detection "标注.json"
:end
pause

exit /b
:env_failed
echo 环境准备失败，程序未启动。请检查上方提示。
pause
exit /b 1
