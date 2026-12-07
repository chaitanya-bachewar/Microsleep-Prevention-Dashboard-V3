@echo off
setlocal
cd /d "%~dp0"
title Microsleep Prevention Dashboard

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Project environment not found.
    echo First double-click INSTALL.bat.
    pause
    exit /b 1
)

echo Starting Microsleep Prevention Dashboard...
echo Press C in the camera window to calibrate with both eyes open.
echo Press Q in the camera window to quit.
echo.

".venv\Scripts\python.exe" "microsleep_dashboard_regional.py"
set EXITCODE=%ERRORLEVEL%

echo.
if not "%EXITCODE%"=="0" echo The dashboard stopped with exit code %EXITCODE%.
pause
exit /b %EXITCODE%
