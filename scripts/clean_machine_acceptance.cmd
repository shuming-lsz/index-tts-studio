@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
title IndexTTS Studio 0.1.3 - clean PC acceptance
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem Portable copies need the bundled Python to re-pin .venv after extraction.
if exist "runtime\python\python.exe" (
  if exist "scripts\finalize_install.py" "runtime\python\python.exe" "scripts\finalize_install.py"
)

if not exist ".venv\Scripts\python.exe" (
  echo [acceptance] .venv not found. Run start-portable.cmd from the extracted folder first.
  if not defined INDEXTTS_NO_PAUSE pause
  exit /b 1
)

echo Running IndexTTS Studio 0.1.3 clean-machine acceptance ...
echo Pass --zip "path\to\IndexTTS-Studio-0.1.3-Portable-Windows-x64.zip" to verify the ZIP hash too.
echo.

".venv\Scripts\python.exe" "scripts\clean_machine_acceptance.py" %*
set "RC=%ERRORLEVEL%"
echo.
echo Acceptance exit code: %RC%
echo Report files are on the desktop (or use --report-dir).
if not defined INDEXTTS_NO_PAUSE pause
exit /b %RC%
