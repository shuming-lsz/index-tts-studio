@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title IndexTTS Studio - portable launcher
set "PYTHONUTF8=1"

if not exist "runtime\python\python.exe" goto :missing
if not exist "scripts\finalize_install.py" goto :missing

rem Re-pin .venv to the bundled runtime Python for this extraction path.
"runtime\python\python.exe" "scripts\finalize_install.py"
if errorlevel 1 (
  echo [IndexTTS Studio] Failed to prepare the portable Python environment.
  pause
  exit /b 1
)

start "" "IndexTTS 2.5.exe"
exit /b 0

:missing
echo [IndexTTS Studio] start-portable.cmd must stay in the extracted portable folder root.
pause
exit /b 1
