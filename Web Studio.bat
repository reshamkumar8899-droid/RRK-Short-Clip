@echo off
setlocal
chcp 65001 >nul
title Shorts Studio
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv || goto :failed
)
".venv\Scripts\python.exe" -c "import yt_dlp, faster_whisper, requests, googleapiclient, google_auth_oauthlib" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :failed
)
if not exist "backend\.venv\Scripts\python.exe" (
    py -3.12 -m venv backend\.venv || goto :failed
)
"backend\.venv\Scripts\python.exe" -c "import uvicorn, fastapi, pydantic_settings, bcrypt, jose, multipart" >nul 2>&1
if errorlevel 1 (
    "backend\.venv\Scripts\python.exe" -m pip install -r backend\requirements.txt || goto :failed
)
where ffmpeg >nul 2>&1 || (echo FFmpeg is required on PATH. & goto :failed)
where ffprobe >nul 2>&1 || (echo FFprobe is required on PATH. & goto :failed)
if not exist "frontend\dist\index.html" (
    pushd frontend
    if not exist "node_modules" call npm install
    call npm run build
    if errorlevel 1 goto :failed
    popd
)
set "STUDIO_URL=http://127.0.0.1:8000"
call :ready
if not errorlevel 1 goto :open
start "Shorts Studio server" /D "%~dp0backend" cmd /k ".venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000"
for /L %%I in (1,1,25) do (
    call :ready
    if not errorlevel 1 goto :open
    timeout /t 1 /nobreak >nul
)
echo The studio did not start on port 8000. Check the server window.
goto :failed

:ready
"backend\.venv\Scripts\python.exe" -c "import json,urllib.request; d=json.load(urllib.request.urlopen('%STUDIO_URL%/api/studio/platforms',timeout=1)); assert 'youtube' in d and 'instagram' in d" >nul 2>&1
exit /b %errorlevel%

:open
if defined RRK_APP (
    start "" msedge --app="%STUDIO_URL%/app"
    exit /b 0
)
start "" "%STUDIO_URL%/studio"
exit /b 0

:failed
echo Studio setup could not finish.
pause
exit /b 1
