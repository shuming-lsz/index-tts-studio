@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title 声笺 - 便携启动器
set "PYTHONUTF8=1"

if not exist "runtime\python\python.exe" goto :missing
if not exist "scripts\finalize_install.py" goto :missing

rem Re-pin .venv to the bundled runtime Python for this extraction path.
"runtime\python\python.exe" "scripts\finalize_install.py"
if errorlevel 1 (
  echo [声笺] 便携 Python 环境配置失败。
  pause
  exit /b 1
)

start "" "%~dp0声笺.exe"
exit /b 0

:missing
echo [声笺] 请从解压后的根目录运行 start-portable.cmd。
pause
exit /b 1
