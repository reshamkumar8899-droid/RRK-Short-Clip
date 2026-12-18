# Gets everything Shorts Studio needs: Python, FFmpeg and the Python packages.
# "Start Shorts Studio.cmd" runs it. Only the first start takes a while; later starts skip every step.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Say($text) { Write-Host "  $text" }
function Stop-With($text, $link) {
  Write-Host ''
  Write-Host "  $text" -ForegroundColor Red
  if ($link) { Write-Host "  Download it here: $link"; Start-Process $link }
  exit 1
}
function Update-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
    [Environment]::GetEnvironmentVariable('Path', 'User') + ";$env:LOCALAPPDATA\Microsoft\WinGet\Links"
}
function Install-WithWinget($id, $name, $link) {
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Stop-With "Please install $name, then open Shorts Studio again." $link }
  Say "Installing $name (free). Windows may ask you to allow it..."
  winget install --exact --id $id --silent --accept-package-agreements --accept-source-agreements | Out-Host
  Update-Path
}

function Find-Python {
  foreach ($version in '3.12', '3.13', '3.11') {
    try {
      $exe = & py "-$version" -c 'import sys; print(sys.executable)' 2>$null
      if ($LASTEXITCODE -eq 0 -and $exe) { return $exe.Trim() }
    } catch { }
  }
  foreach ($version in '312', '313', '311') {
    $exe = Join-Path $env:LOCALAPPDATA "Programs\Python\Python$version\python.exe"
    if (Test-Path $exe) { return $exe }
  }
  return $null
}

# 1. Python, for the clip maker and the dashboard
$venv = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $venv)) {
  $python = Find-Python
  if (-not $python) {
    Install-WithWinget 'Python.Python.3.12' 'Python' 'https://www.python.org/downloads/'
    $python = Find-Python
    if (-not $python) { Stop-With 'Python did not install. Please install Python 3.12, then open Shorts Studio again.' 'https://www.python.org/downloads/' }
  }
  Say 'Preparing Shorts Studio (only the first time)...'
  & $python -m venv .venv
  if ($LASTEXITCODE) { Stop-With 'Could not prepare Python.' }
}

# 2. FFmpeg, which cuts and renders the videos
Update-Path
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -or -not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
  Install-WithWinget 'Gyan.FFmpeg' 'FFmpeg' 'https://www.gyan.dev/ffmpeg/builds/'
  if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Stop-With 'FFmpeg did not install. Please install it, then open Shorts Studio again.' 'https://www.gyan.dev/ffmpeg/builds/' }
}

# 3. Python packages: installed again only when the lists change
$lists = @('requirements.txt', 'backend\requirements.txt')
$wanted = ($lists | ForEach-Object { Get-Content -Raw $_ }) -join "`n"
$stamp = Join-Path $root '.venv\shorts-studio-packages.txt'
if (-not (Test-Path $stamp) -or (Get-Content -Raw $stamp) -ne $wanted) {
  Say 'Downloading the parts Shorts Studio needs. The first time takes a few minutes...'
  & $venv -m pip install --disable-pip-version-check --quiet --upgrade pip
  & $venv -m pip install --disable-pip-version-check --quiet -r requirements.txt -r backend\requirements.txt
  if ($LASTEXITCODE) { Stop-With 'Some parts could not be downloaded. Check your internet connection and open Shorts Studio again.' }
  Set-Content -Path $stamp -Value $wanted -NoNewline -Encoding utf8
}

# 4. The dashboard comes built. Only someone changing it needs Node.js.
if (-not (Test-Path 'frontend\dist\index.html')) {
  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Stop-With 'The dashboard files are missing. Install Shorts Studio again.' }
  Say 'Building the dashboard...'
  Push-Location frontend
  npm install --no-audit --no-fund | Out-Host
  npm run build | Out-Host
  Pop-Location
  if (-not (Test-Path 'frontend\dist\index.html')) { Stop-With 'The dashboard could not be built.' }
}

if (-not (Test-Path '.env') -and (Test-Path '.env.example')) { Copy-Item '.env.example' '.env' }
exit 0
