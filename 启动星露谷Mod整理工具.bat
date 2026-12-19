@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "gui.py"
    exit /b 0
)
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "gui.py"
    exit /b %ERRORLEVEL%
)
if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "gui.py"
    exit /b 0
)
if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" "gui.py"
    exit /b %ERRORLEVEL%
)
where pythonw >nul 2>nul
if %ERRORLEVEL%==0 (
    start "" pythonw "gui.py"
    exit /b 0
)
where python >nul 2>nul
if %ERRORLEVEL%==0 (
    python "gui.py"
    exit /b %ERRORLEVEL%
)
echo [错误] 未找到虚拟环境或系统 Python！
echo 请先安装 Python 3.10+，然后双击运行「首次运行_一键安装依赖.bat」。
pause
exit /b 1
