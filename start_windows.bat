@echo off
title JewelDesk - Offline Jewellery Billing
setlocal

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
cd /d "%SCRIPT_DIR%" || (
    echo ERROR: Could not locate JewelDesk folder.
    pause
    exit /b 1
)

set "VENV_PY=%SCRIPT_DIR%\.venv\Scripts\python.exe"
set "LAUNCHER=%SCRIPT_DIR%\launch.py"

echo =========================================
echo   JewelDesk - Offline Jewellery Billing
echo =========================================

if not exist "%VENV_PY%" (
    echo.
    echo ERROR: Virtual environment not found ^(.venv^).
    echo Please run the one-time setup from README.md first:
    echo   python -m venv .venv
    echo   .venv\Scripts\activate
    echo   pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

echo Starting JewelDesk at http://127.0.0.1:5001 ...
echo Your browser will open automatically once the server is ready.
echo Keep this window open while using JewelDesk. Press Ctrl+C to stop.
echo.

if exist "%LAUNCHER%" (
    "%VENV_PY%" "%LAUNCHER%"
) else (
    "%VENV_PY%" "%SCRIPT_DIR%\app.py"
)

if %ERRORLEVEL% neq 0 (
    echo.
    echo JewelDesk stopped unexpectedly. Check logs\jeweldesk.log for details.
    pause
)
