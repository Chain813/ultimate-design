@echo off
chcp 65001 >nul
title UltimateDESIGN Desktop Studio 启动器
color 0B

set PYTHONNOUSERSITE=1
set PYTHONUTF8=1
set REPO_ROOT=%~dp0

set PY_EXE=
if exist "%REPO_ROOT%.venv\Scripts\python.exe" (
    set "PY_EXE=%REPO_ROOT%.venv\Scripts\python.exe"
) else if exist "%REPO_ROOT%WinPython\python\python.exe" (
    set "PY_EXE=%REPO_ROOT%WinPython\python\python.exe"
)

if defined PY_EXE (
    echo [INFO] 使用 Python 环境: %PY_EXE%
    "%PY_EXE%" "%REPO_ROOT%run_desktop.py" %*
    goto :done
)

where py >nul 2>nul
if %errorLevel% equ 0 (
    py -3.13 -c "import sys" >nul 2>nul
    if %errorLevel% equ 0 (
        echo [INFO] 使用系统 Python 3.13 启动...
        py -3.13 "%REPO_ROOT%run_desktop.py" %*
        goto :done
    )
)

echo ===================================================================
echo [错误] 未检测到可用的 Python 3.13 运行环境！
echo.
echo   - 课程设计/毕设使用者：推荐直接下载离线安装包 (.exe)，双击即用。
echo   - 源码开发者：请先在 PowerShell 中运行 .\scripts\setup_dev.ps1
echo   - 详细步骤见：docs\handover\GETTING_STARTED.md
echo ===================================================================
pause
exit /b 1

:done
if %errorLevel% neq 0 (
    echo.
    echo [提示] 程序退出码: %errorLevel%，若遇到异常请查阅 docs\handover\FAQ.md
    pause
)
