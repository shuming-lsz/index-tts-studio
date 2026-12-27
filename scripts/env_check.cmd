@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
title IndexTTS Studio - environment check
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  echo [env_check] .venv not found. Run this from the install folder.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" "scripts\env_check.py"
echo.
pause
exit /b %ERRORLEVEL%
