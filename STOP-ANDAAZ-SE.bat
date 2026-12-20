@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%scripts\stop.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not defined ANDAAZ_NO_PAUSE (
    echo %cmdcmdline% | find /i "/c ""%~f0""" >nul
    if not errorlevel 1 (
        echo.
        pause
    )
)
exit /b %EXIT_CODE%
