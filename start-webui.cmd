@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  echo [IndexTTS Studio] .venv not found. Run this from the install folder.
  pause
  exit /b 1
)
title IndexTTS Studio - console mode
".venv\Scripts\python.exe" -u "scripts\dev_server.py" %*
if errorlevel 1 pause
exit /b %ERRORLEVEL%
