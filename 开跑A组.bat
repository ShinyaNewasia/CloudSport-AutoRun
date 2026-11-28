@echo off
chcp 936 >nul
title A组：账户1 / 账户2 / 账户3
cd /d "%~dp0"
if not exist _run mkdir _run
echo ==================================================
echo   A组：账户1 / 账户2 / 账户3
echo     账户1  STUDENT_ID_1
echo     账户2  STUDENT_ID_2
echo     账户3  STUDENT_ID_3
echo --------------------------------------------------
echo   请先把上面三处 STUDENT_ID_* 改成自己的学号
echo   轨迹从 tasks_else 随机抽取，彼此不同
echo   日志：_run 目录下按时间戳分文件
echo ==================================================
echo.
"%~dp0.venv\Scripts\python.exe" -u "%~dp0tools\multi_run.py" --accounts STUDENT_ID_1,STUDENT_ID_2,STUDENT_ID_3 --concurrency 3 --stagger 60
echo.
echo 全部结束。不要直接关窗口，关窗口不会中断已开始的上传任务。
pause >nul