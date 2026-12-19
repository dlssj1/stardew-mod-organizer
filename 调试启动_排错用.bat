@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    echo [调试启动] 正在使用 .venv\Scripts\python.exe 启动星露谷 Mod 整理工具...
    ".venv\Scripts\python.exe" "gui.py"
) else if exist "venv\Scripts\python.exe" (
    echo [调试启动] 正在使用 venv\Scripts\python.exe 启动星露谷 Mod 整理工具...
    "venv\Scripts\python.exe" "gui.py"
) else (
    where python >nul 2>nul
    if errorlevel 1 (
        echo [错误] 未找到 .venv 虚拟环境，也未检测到系统 python 命令！
        echo 请先安装 Python 3.10+，并双击运行「首次运行_一键安装依赖.bat」。
        pause
        exit /b 1
    )
    echo [调试启动] 未检测到虚拟环境，正在回退使用系统 python 启动星露谷 Mod 整理工具...
    python "gui.py"
)
echo.
echo 程序已退出，退出码: %ERRORLEVEL%
echo 如发生崩溃，请查看同目录下的 crash.log。
pause
