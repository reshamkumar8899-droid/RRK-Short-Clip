@echo off
setlocal
title Shorts Studio
cd /d "%~dp0"
if "%~1"==":wait" goto waitopen
set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
set "STUDIO=http://127.0.0.1:8000"
if not exist run.py goto zip

rem Already running? Then only open the dashboard.
call :ready
if not errorlevel 1 goto open

echo.
echo   Shorts Studio is starting...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\prepare.ps1"
if errorlevel 1 goto failed

start "" /b cmd /c call "%~f0" :wait
echo.
echo   Shorts Studio runs while this window is open. Close it to stop.
echo   The dashboard opens by itself. To open it again, double-click Shorts Studio.
echo.
cd backend
"..\.venv\Scripts\python.exe" -X utf8 -m uvicorn main:app --host 127.0.0.1 --port 8000 --log-level warning
echo.
echo   Shorts Studio has stopped.
pause
exit /b 0

:ready
powershell -NoProfile -Command "try { $r = Invoke-RestMethod -TimeoutSec 2 '%STUDIO%/api/studio/platforms'; if ($r.PSObject.Properties.Name -contains 'youtube') { exit 0 } } catch { }; exit 1" >nul 2>nul
exit /b %errorlevel%

:waitopen
rem Opens the dashboard as soon as the server answers.
for /L %%I in (1,1,90) do (
    call :ready
    if not errorlevel 1 goto open
    timeout /t 1 /nobreak >nul
)
exit /b 1

:open
start "" msedge --app=%STUDIO%/app 2>nul || start "" %STUDIO%/app
exit /b 0

:failed
echo.
echo   Shorts Studio could not start. Read the message above, then try again.
pause
exit /b 1

:zip
echo This file cannot run from inside the ZIP.
echo Right-click the ZIP file, choose "Extract All", and open Start Shorts Studio in the new folder.
pause
exit /b 1
