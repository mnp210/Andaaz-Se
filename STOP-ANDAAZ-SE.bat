@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%scripts\stop.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not defined ANDAAZ_NO_PAUSE (
    set "SHOULD_PAUSE=0"
    if %EXIT_CODE% NEQ 0 set "SHOULD_PAUSE=1"
    echo "%cmdcmdline%" | find /i "/c" | find /i "%~f0" >nul
    if not errorlevel 1 set "SHOULD_PAUSE=1"
)
if "%SHOULD_PAUSE%"=="1" (
    echo.
    pause
)
exit /b %EXIT_CODE%
