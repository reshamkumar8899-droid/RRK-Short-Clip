@echo off
chcp 65001 >nul
title Shorts Studio - automatic clips
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run "Web Studio.bat" once first to finish the setup.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" run.py auto menu
if errorlevel 1 pause
