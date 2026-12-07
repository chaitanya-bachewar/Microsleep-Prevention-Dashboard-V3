@echo off
setlocal
cd /d "%~dp0"
title Microsleep Dashboard - Installation

echo ==================================================
echo  MICROSLEEP PREVENTION DASHBOARD - INSTALLATION
echo ==================================================
echo.

where py >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python Launcher ^(py^) was not found.
    echo Install Python 3.12 for Windows, making sure the Python Launcher is included.
    echo Then reopen Command Prompt and run this file again.
    pause
    exit /b 1
)

py -3.12 --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python 3.12 was not found.
    echo This project uses MediaPipe 0.10.21 and is prepared for Python 3.12.
    echo Install Python 3.12, then run INSTALL.bat again.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating project virtual environment...
    py -3.12 -m venv .venv
    if errorlevel 1 goto failed
) else (
    echo [1/4] Existing .venv found. Reusing it...
)

echo.
echo [2/4] Updating pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed

echo.
echo [3/4] Installing pinned project libraries...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

echo.
echo [4/4] Checking imports...
".venv\Scripts\python.exe" -c "import cv2, mediapipe, numpy, serial; print('OpenCV:', cv2.__version__); print('MediaPipe:', mediapipe.__version__); print('NumPy:', numpy.__version__); print('PySerial:', serial.__version__)"
if errorlevel 1 goto failed

echo.
echo INSTALLATION COMPLETED.
echo Next: double-click RUN_PROJECT.bat
echo.
pause
exit /b 0

:failed
echo.
echo INSTALLATION FAILED. Read the error above.
echo Check that Python 3.12 is installed and that internet access is available.
echo.
pause
exit /b 1
