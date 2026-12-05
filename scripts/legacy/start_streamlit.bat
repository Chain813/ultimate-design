@echo off
chcp 65001 >nul
title UltimateDESIGN Legacy Streamlit 启动器（维护模式）
color 0A

echo ===================================================
echo      UltimateDESIGN Legacy Streamlit 入口（冻结维护）
echo      推荐使用根目录 start.bat 启动原生桌面工作站
echo ===================================================

set PYTHONNOUSERSITE=1
set PYTHONUTF8=1
for %%I in ("%~dp0..\..") do set "REPO_ROOT=%%~fI"

set PY_EXE=
if exist "%REPO_ROOT%\.venv\Scripts\python.exe" (
    set "PY_EXE=%REPO_ROOT%\.venv\Scripts\python.exe"
) else if exist "%REPO_ROOT%\WinPython\python\python.exe" (
    set "PY_EXE=%REPO_ROOT%\WinPython\python\python.exe"
)

if not defined PY_EXE (
    echo [错误] 未找到 .venv 或 WinPython 环境！请先运行 scripts\setup_dev.ps1。
    pause
    exit /b 1
)

cd /d "%REPO_ROOT%"
"%PY_EXE%" -m streamlit run app.py
pause
