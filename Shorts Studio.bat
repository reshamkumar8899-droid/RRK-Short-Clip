@echo off
chcp 65001 >nul
title Shorts Studio
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" menu.py
) else (
    python menu.py
)
if errorlevel 1 pause
