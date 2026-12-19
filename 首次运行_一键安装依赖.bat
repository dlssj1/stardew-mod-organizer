@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   星露谷物语 Mod 自动分类与重组工具 - 首次运行一键安装依赖
echo ============================================================
echo.

set PYTHON_CMD=
where python >nul 2>nul
if %ERRORLEVEL%==0 (
    set PYTHON_CMD=python
) else (
    where py >nul 2>nul
    if %ERRORLEVEL%==0 (
        set PYTHON_CMD=py -3
    )
)

if "%PYTHON_CMD%"=="" (
    echo [错误] 未检测到 Python 环境！
    echo 请先前往 https://www.python.org/downloads/ 下载安装 Python 3.10 或更高版本。
    echo 安装时请务必勾选 "Add Python to PATH"，然后重新双击本脚本。
    echo.
    pause
    exit /b 1
)

echo [1/3] 检测到 Python 环境：
%PYTHON_CMD% --version
if errorlevel 1 (
    echo [错误] Python 执行异常，请检查系统 Python 安装是否完整。
    pause
    exit /b 1
)
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [2/3] 正在当前目录创建独立虚拟环境 .venv ...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [错误] 创建 .venv 虚拟环境失败！请检查磁盘空间或当前目录写入权限。
        pause
        exit /b 1
    )
) else (
    echo [2/3] 已检测到现有 .venv 虚拟环境，跳过创建。
)
echo.

if not exist "requirements.txt" (
    echo [错误] 未找到 requirements.txt，请确认项目文件完整。
    pause
    exit /b 1
)

echo [3/3] 正在安装 requirements.txt 中的依赖库（可能需要 1~3 分钟，请耐心等待）...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败！常见原因：网络连接超时或未连通 PyPI。
    echo 建议检查网络后重试，或手动运行：
    echo   .venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    echo.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   [安装成功] 所有依赖已准备就绪！
echo   以后直接双击「启动星露谷Mod整理工具.bat」即可启动软件。
echo   （如需排查错误，可双击「调试启动_排错用.bat」查看日志）
echo ============================================================
echo.
pause
exit /b 0
