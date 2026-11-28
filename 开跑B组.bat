@echo off
chcp 936 >nul
title B组：账户4 / 账户5 / 账户6
cd /d "%~dp0"
if not exist _run mkdir _run
echo ==================================================
echo   B组：账户4 / 账户5 / 账户6
echo     账户4  STUDENT_ID_4
echo     账户5  STUDENT_ID_5
echo     账户6  STUDENT_ID_6
echo --------------------------------------------------
echo   请先把上面三处 STUDENT_ID_* 改成自己的学号
echo   轨迹从 tasks_else 随机抽取，彼此不同
echo   日志：_run 目录下按时间戳分文件
echo ==================================================
echo.
"%~dp0.venv\Scripts\python.exe" -u "%~dp0tools\multi_run.py" --accounts STUDENT_ID_4,STUDENT_ID_5,STUDENT_ID_6 --concurrency 3 --stagger 60
echo.
echo 全部结束。不要直接关窗口，关窗口不会中断已开始的上传任务。
pause >nul