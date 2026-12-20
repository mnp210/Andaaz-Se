@echo off
title Andaaz Se - One-Click Full Local Pipeline
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" -Mode standard %*
if errorlevel 1 pause
