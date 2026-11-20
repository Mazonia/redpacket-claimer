@echo off
title Binance Auto-Claimer - Interactive Login
cd /d "%~dp0"

echo =======================================================
echo     BINANCE AUTO-CLAIMER - INTERACTIVE LOGIN
echo =======================================================
echo.
echo Stopping any running background claimers to unlock browser profile...
call stop.bat >nul 2>&1

set "PY_CMD="
if exist "%~dp0redpacket-claimer.exe" (
    set "PY_CMD=%~dp0redpacket-claimer.exe"
) else (
    where python >nul 2>&1 && set "PY_CMD=python"
    if not defined PY_CMD (
        where py >nul 2>&1 && set "PY_CMD=py"
    )
)

if not defined PY_CMD (
    echo [!] ERROR: Python executable not found.
    pause
    exit /b 1
)

"%PY_CMD%" login.py

echo.
echo =======================================================
echo [i] Tip: You can now run 'run.bat' to start claiming,
echo     or check health anytime using 'status.bat'.
echo =======================================================
echo.
pause
