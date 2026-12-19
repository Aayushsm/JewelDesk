@echo off
title Create JewelDesk Desktop Shortcut
setlocal

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

set "VBS_PATH=%SCRIPT_DIR%\launch_windows_silent.vbs"
set "ICON_PATH=%SCRIPT_DIR%\static\images\jeweldesk.ico"

if not exist "%VBS_PATH%" (
    echo ERROR: launch_windows_silent.vbs not found in %SCRIPT_DIR%.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$desktop = [Environment]::GetFolderPath('Desktop'); " ^
  "$lnk = $ws.CreateShortcut((Join-Path $desktop 'JewelDesk.lnk')); " ^
  "$lnk.TargetPath = 'wscript.exe'; " ^
  "$q = [char]34; " ^
  "$lnk.Arguments = $q + '%VBS_PATH%' + $q; " ^
  "$lnk.WorkingDirectory = '%SCRIPT_DIR%'; " ^
  "if (Test-Path '%ICON_PATH%') { $lnk.IconLocation = '%ICON_PATH%,0' }; " ^
  "$lnk.Description = 'JewelDesk - Offline Jewellery Billing'; " ^
  "$lnk.Save()"

if %ERRORLEVEL%==0 (
    echo.
    echo SUCCESS! A JewelDesk icon has been placed on your Desktop.
    echo Double-click the JewelDesk Desktop icon anytime to launch without commands.
    echo (You can also right-click it and choose "Pin to taskbar" or "Pin to Start".)
    echo.
) else (
    echo.
    echo ERROR: Could not create Desktop shortcut.
    echo.
)
pause
