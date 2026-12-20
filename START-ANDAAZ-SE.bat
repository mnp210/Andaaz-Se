@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%scripts\start.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not defined ANDAAZ_NO_PAUSE (
    set "SHOULD_PAUSE=0"
    if %EXIT_CODE% NEQ 0 set "SHOULD_PAUSE=1"
    echo "%cmdcmdline%" | find /i "/c" | find /i "%~f0" >nul
    if not errorlevel 1 set "SHOULD_PAUSE=1"
)
if "%SHOULD_PAUSE%"=="1" (
    echo.
    if %EXIT_CODE% NEQ 0 (
        echo [Andaaz Se] Startup failed with exit code %EXIT_CODE%. Review the message above.
    ) else (
        echo [Andaaz Se] Services are running in the background. You may close this window.
    )
    pause
)
exit /b %EXIT_CODE%
