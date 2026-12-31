@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist "packaging\lightweight-install.txt" if exist "runtime\bin\uv.exe" if not exist ".venv\shengjian-runtime-ready" (
  start "" "%~dp0声笺.exe"
  exit /b
)
rem Portable copies need the bundled runtime Python to re-pin .venv\pyvenv.cfg after moving.
if exist "runtime\python\python.exe" (
  if exist "scripts\finalize_install.py" "runtime\python\python.exe" "scripts\finalize_install.py" >nul 2>&1
)
if not exist ".venv\Scripts\python.exe" (
  echo [声笺] 找不到 .venv。请从安装目录运行此脚本。
  pause
  exit /b 1
)
title 声笺 - 浏览器模式
".venv\Scripts\python.exe" -u "scripts\dev_server.py" %*
if errorlevel 1 pause
exit /b %ERRORLEVEL%
