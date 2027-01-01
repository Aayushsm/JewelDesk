@echo off
title Create JewelDesk Desktop Shortcut
setlocal

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

set "VENV_PYW=%SCRIPT_DIR%\.venv\Scripts\pythonw.exe"
set "VENV_PY=%SCRIPT_DIR%\.venv\Scripts\python.exe"
set "LAUNCHER=%SCRIPT_DIR%\launch.py"
set "ICON_PATH=%SCRIPT_DIR%\static\images\jeweldesk.ico"

if not exist "%LAUNCHER%" (
    echo ERROR: launch.py not found in "%SCRIPT_DIR%".
    pause
    exit /b 1
)

if exist "%VENV_PYW%" (
    set "JD_TARGET=%VENV_PYW%"
) else if exist "%VENV_PY%" (
    set "JD_TARGET=%VENV_PY%"
) else (
    echo.
    echo ERROR: Python virtual environment ^(.venv^) was not found in:
    echo   "%SCRIPT_DIR%"
    echo.
    echo Please complete the one-time setup from README.md first:
    echo   python -m venv .venv
    echo   .venv\Scripts\activate
    echo   pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

set "JD_ARGS="%LAUNCHER%""
set "JD_DIR=%SCRIPT_DIR%"
set "JD_ICON=%ICON_PATH%"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desktop = [Environment]::GetFolderPath('Desktop'); $lnk = $ws.CreateShortcut((Join-Path $desktop 'JewelDesk.lnk')); $lnk.TargetPath = $env:JD_TARGET; $lnk.Arguments = $env:JD_ARGS; $lnk.WorkingDirectory = $env:JD_DIR; if (Test-Path -LiteralPath $env:JD_ICON) { $lnk.IconLocation = $env:JD_ICON + ',0' }; $lnk.Description = 'JewelDesk - Offline Jewellery Billing'; $lnk.Save()"

if %ERRORLEVEL%==0 (
    echo.
    echo SUCCESS! A JewelDesk icon has been placed on your Desktop.
    echo Double-click the JewelDesk Desktop icon anytime to start the server
    echo automatically and open the app in your browser ^(no terminal needed^).
    echo.
    echo Target: "%JD_TARGET%" %JD_ARGS%
    echo.
) else (
    echo.
    echo ERROR: Could not create Desktop shortcut.
    echo.
)
pause
