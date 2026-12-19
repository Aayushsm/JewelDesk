@echo off
title JewelDesk - Offline Jewellery Billing
setlocal

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%" || (
    echo ERROR: Could not locate JewelDesk folder.
    pause
    exit /b 1
)

set "URL=http://127.0.0.1:5001"
set "VENV_PY=%SCRIPT_DIR%.venv\Scripts\python.exe"

echo =========================================
echo   JewelDesk - Offline Jewellery Billing
echo =========================================

if not exist "%VENV_PY%" (
    echo.
    echo ERROR: Virtual environment not found (.venv).
    echo Please run the one-time setup from README.md first:
    echo   python -m venv .venv
    echo   .venv\Scripts\activate
    echo   pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

REM Check if JewelDesk is already running
powershell -NoProfile -Command "try { Invoke-WebRequest -Uri '%URL%/health' -UseBasicParsing -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
if %ERRORLEVEL%==0 (
    echo JewelDesk is already running at %URL%
    start "" "%URL%"
    exit /b 0
)

echo Starting JewelDesk at %URL% ...
echo Keep this window open while using JewelDesk.
echo Press Ctrl+C to stop the server.
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start \"\" \"%URL%\""
"%VENV_PY%" "%SCRIPT_DIR%app.py"

if %ERRORLEVEL% neq 0 (
    echo.
    echo JewelDesk stopped unexpectedly. Check logs\jeweldesk.log for details.
    pause
)
