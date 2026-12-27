@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo [test] .venv\Scripts\python.exe not found. Install the project environment first.
  exit /b 1
)
if not exist ".venv\Scripts\pytest.exe" (
  echo [test] pytest is missing. Run: uv pip install --python .venv\Scripts\python.exe pytest
  exit /b 1
)
title IndexTTS Studio - tests
echo Running Studio tests (no model load, no GPU)...
".venv\Scripts\python.exe" -m pytest tests\studio -q %*
exit /b %ERRORLEVEL%
