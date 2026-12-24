@echo off
REM AirLink - one-click setup script for Windows
REM Installs dependencies and runs the test suite.

setlocal
cd /d "%~dp0"

echo.
echo  ==========================================
echo   AirLink  -  setup & verification
echo  ==========================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found on PATH.
    echo Install Python 3.10+ from https://python.org and tick "Add to PATH".
    pause
    exit /b 1
)

echo [1/3] Installing dependencies ...
python -m pip install -r requirements-dev.txt
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

echo [2/3] Running automated tests ...
python -m pytest airlink/tests -q
if errorlevel 1 (
    echo [ERROR] Tests failed. See messages above.
    pause
    exit /b 1
)

echo [3/3] Done. You can now start AirLink with:
echo         python -m airlink.launcher
echo.
echo  Or use the prebuilt  dist\AirLinkLauncher.exe
echo.
pause
