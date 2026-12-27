@echo off
chcp 65001 >nul
setlocal
cd /d D:\IndexTTS
set PYTHONUTF8=1
echo.
echo   IndexTTS 2.5 本地 WebUI
echo   打开后用浏览器访问 http://127.0.0.1:7860
echo.
start "" cmd /c "timeout /t 12 /nobreak >nul & start http://127.0.0.1:7860"
".venv\Scripts\python.exe" webui.py --host 127.0.0.1 --port 7860
pause