# Manthan installer for Windows (PowerShell 5.1 or newer). Installs for the current user only; no admin needed.
#
#   irm https://raw.githubusercontent.com/Utsav16/-Manthan_Ai/main/get.ps1 | iex
#
# What it does: finds (or installs) Python 3.10-3.13, installs Manthan into %LOCALAPPDATA%\Manthan,
# installs Ollama if it is missing, downloads the models that suit this computer, adds Start menu and
# desktop shortcuts and a `manthan` command, then opens Manthan.
# Options (environment variables): MANTHAN_SKIP_OLLAMA=1, MANTHAN_SKIP_MODELS=1, MANTHAN_NO_LAUNCH=1,
# MANTHAN_NO_SHORTCUTS=1, MANTHAN_SOURCE=<path or URL to install from>, MANTHAN_BRANCH=<git branch>.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Repo = 'Utsav16/-Manthan_Ai'
$Branch = if ($env:MANTHAN_BRANCH) { $env:MANTHAN_BRANCH } else { 'main' }
$AppDir = Join-Path $env:LOCALAPPDATA 'Manthan'
$Venv = Join-Path $AppDir 'venv'

function Say([string]$m) { Write-Host "    $m" }
function Step([string]$m) { Write-Host ''; Write-Host "==> $m" -ForegroundColor Cyan }

function Find-Python {
  foreach ($v in '3.12', '3.13', '3.11', '3.10') {
    try {
      $p = & py "-$v" -c "import sys; print(sys.executable)" 2>$null
      if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() }
    } catch { }
  }
  foreach ($name in 'python', 'python3') {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') {
      $ok = & $cmd.Source -c "import sys; print(1 if (3, 10) <= sys.version_info[:2] <= (3, 13) else 0)" 2>$null
      if ("$ok".Trim() -eq '1') { return $cmd.Source }
    }
  }
  return $null
}

Write-Host ''
Write-Host '  Manthan - your data, churned into answers' -ForegroundColor Yellow
Write-Host '  Everything is installed for you only and runs on this computer.'

Step 'Finding Python 3.10 - 3.13'
$py = Find-Python
if (-not $py -and (Get-Command winget -ErrorAction SilentlyContinue)) {
  Say 'Installing Python 3.12 with winget (one time)...'
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Null
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
  $py = Find-Python
}
if (-not $py) { throw 'Python 3.10-3.13 was not found. Install Python 3.12 from https://www.python.org/downloads/ and run this again.' }
Say "Using $py"

Step 'Installing Manthan'
if (-not (Test-Path (Join-Path $Venv 'Scripts\python.exe'))) { & $py -m venv $Venv }
$vpy = Join-Path $Venv 'Scripts\python.exe'
& $vpy -m pip install --upgrade --quiet --disable-pip-version-check pip
$src = if ($env:MANTHAN_SOURCE) { $env:MANTHAN_SOURCE } else { "https://github.com/$Repo/archive/refs/heads/$Branch.zip" }
& $vpy -m pip install --upgrade --quiet --disable-pip-version-check "$src"
if ($LASTEXITCODE -ne 0) { throw 'Installing Manthan with pip failed (see the messages above).' }
# Always replace Manthan's own code with the newest (pip may skip a download it thinks it already has).
& $vpy -m pip install --force-reinstall --no-deps --quiet --disable-pip-version-check "$src"
$ver = & $vpy -m manthan --version
Say "Installed $ver"

Step 'Checking Ollama (it runs the AI model on this computer)'
$ollamaExe = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
$haveOllama = (Get-Command ollama -ErrorAction SilentlyContinue) -or (Test-Path $ollamaExe)
if ($haveOllama) {
  Say 'Ollama is already installed.'
} elseif ($env:MANTHAN_SKIP_OLLAMA) {
  Say 'Skipped (MANTHAN_SKIP_OLLAMA is set). Get it later from https://ollama.com/download'
} else {
  Say 'Installing Ollama (about 1 GB, one time)...'
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Null
  }
  if (-not (Test-Path $ollamaExe)) {
    $setup = Join-Path $env:TEMP 'OllamaSetup.exe'
    Invoke-WebRequest 'https://ollama.com/download/OllamaSetup.exe' -OutFile $setup -UseBasicParsing
    # Wait for the installer only: -Wait would also wait for the Ollama tray app it starts, i.e. forever.
    $proc = Start-Process $setup -ArgumentList '/VERYSILENT', '/NORESTART', '/SUPPRESSMSGBOXES' -PassThru
    $proc.WaitForExit()
  }
  if (Test-Path $ollamaExe) { Say 'Ollama installed.' } else { Say 'Ollama could not be installed automatically. Get it from https://ollama.com/download' }
}

Step 'Downloading the AI models (one time, about 3 GB)'
if ($env:MANTHAN_SKIP_MODELS) {
  Say 'Skipped (MANTHAN_SKIP_MODELS is set). Manthan offers the download when it opens.'
} else {
  & $vpy -m manthan models --pull-recommended
  if ($LASTEXITCODE -ne 0) { Say 'Not downloaded now. Manthan offers the download in Settings > Model.' }
}

if (-not $env:MANTHAN_NO_SHORTCUTS) {
  Step 'Adding shortcuts'
  $pyw = Join-Path $Venv 'Scripts\pythonw.exe'
  $icon = & $vpy -c "import manthan, os; print(os.path.join(os.path.dirname(manthan.__file__), 'assets', 'manthan.ico'))"
  $shell = New-Object -ComObject WScript.Shell
  foreach ($dir in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) {
    if (-not $dir) { continue }
    $lnk = $shell.CreateShortcut((Join-Path $dir 'Manthan.lnk'))
    $lnk.TargetPath = $pyw
    $lnk.Arguments = '-m manthan'
    $lnk.IconLocation = "$icon"
    $lnk.WorkingDirectory = $env:USERPROFILE
    $lnk.Description = 'Manthan: your data, churned into answers'
    $lnk.Save()
  }
  $shimDir = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps'
  if (Test-Path $shimDir) {
    Set-Content -Path (Join-Path $shimDir 'manthan.cmd') -Value "@echo off`r`n`"$vpy`" -m manthan %*" -Encoding ASCII
  }
  Say 'Start menu and desktop shortcuts added. In a new terminal you can also type: manthan'
}

Step 'Done'
Say 'Open Manthan from the Start menu or the desktop icon.'
Say 'Uninstall: delete %LOCALAPPDATA%\Manthan, the two Manthan shortcuts and %USERPROFILE%\.manthan'
if (-not $env:MANTHAN_NO_LAUNCH) { Start-Process (Join-Path $Venv 'Scripts\pythonw.exe') -ArgumentList '-m', 'manthan' }
