# Installs or updates Shorts Studio on Windows with one command, in PowerShell:
#   irm https://raw.githubusercontent.com/reshamkumar8899-droid/RRK-Short-Clip/master/install.ps1 | iex
# Running it again updates it. Your clips, sign-ins and settings are kept.

& {
  $ErrorActionPreference = 'Stop'
  $ProgressPreference = 'SilentlyContinue' # downloads are much faster without the progress bar
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

  $zipUrl = 'https://github.com/reshamkumar8899-droid/RRK-Short-Clip/archive/refs/heads/master.zip'
  $dir = if ($env:SHORTS_STUDIO_DIR) { $env:SHORTS_STUDIO_DIR } else { Join-Path $HOME 'Shorts Studio' }
  $temp = Join-Path ([IO.Path]::GetTempPath()) ('shorts-studio-' + [Guid]::NewGuid().ToString('N'))

  try {
    Write-Host 'Downloading Shorts Studio...' -ForegroundColor Cyan
    New-Item -ItemType Directory -Path $temp | Out-Null
    $zip = Join-Path $temp 'studio.zip'
    Invoke-WebRequest -Uri $zipUrl -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $temp
    $source = Get-ChildItem -Path $temp -Directory | Select-Object -First 1 -ExpandProperty FullName

    $update = Test-Path (Join-Path $dir 'run.py')
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    # Program folders are replaced, so no old files are left behind.
    # Clips (out), sign-ins (secrets), keys (.env), channels and installed parts (.venv) stay.
    foreach ($folder in 'pipeline', 'publishers', 'templates', 'integrations', 'scripts', 'backend\routes', 'frontend\dist', 'frontend\src') {
      $old = Join-Path $dir $folder
      if (Test-Path $old) { Remove-Item $old -Recurse -Force }
    }
    Get-ChildItem -Path $source -Force | ForEach-Object {
      $target = Join-Path $dir $_.Name
      if ($_.Name -eq 'config.json' -and (Test-Path $target)) { return } # may have own changes
      Copy-Item -Path $_.FullName -Destination $dir -Recurse -Force
    }
  } catch {
    Write-Host "Download failed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Check your internet connection and try again.'
    return
  } finally {
    Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
  }

  $start = Join-Path $dir 'Start Shorts Studio.cmd'
  if ($update) { Write-Host "Updated Shorts Studio in $dir. Your clips and settings are kept." -ForegroundColor Green }
  else { Write-Host "Installed Shorts Studio in $dir" -ForegroundColor Green }

  if ($env:SHORTS_STUDIO_NO_START) { return } # used by the tests

  try {
    $desktop = [Environment]::GetFolderPath('Desktop')
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path $desktop 'Shorts Studio.lnk'))
    $link.TargetPath = $start
    $link.WorkingDirectory = $dir
    $link.IconLocation = (Join-Path $dir 'assets\icon.ico')
    $link.Description = 'Open Shorts Studio'
    $link.Save()
    Write-Host 'Next time, double-click "Shorts Studio" on your desktop.'
  } catch {
    Write-Host "Next time, open Start Shorts Studio in $dir"
  }

  Write-Host 'Starting Shorts Studio. The first start takes a few minutes, then the dashboard opens.' -ForegroundColor Cyan
  Start-Process -FilePath $start -WorkingDirectory $dir
}
