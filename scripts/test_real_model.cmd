@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
set INDEXTTS_RUN_REAL_MODEL=1
if not defined INDEXTTS_E2E_REPORT set "INDEXTTS_E2E_REPORT=%TEMP%\indextts-studio-real-model-e2e.json"
title IndexTTS Studio - real model acceptance test
echo Running real IndexTTS 2.5 model acceptance tests (needs CUDA GPU and checkpoints)...
echo Cold start can take several minutes; tests use an isolated data directory.
".venv\Scripts\python.exe" -m pytest tests\studio\test_real_model_e2e.py -q -s -m gpu %*
set RC=%ERRORLEVEL%
echo Acceptance report JSON: %INDEXTTS_E2E_REPORT%
exit /b %RC%
