# Install GTClient (Windows, source + venv layout)
#
# NOTE: this file is intentionally kept pure ASCII. Windows PowerShell 5.1
#       reads BOM-less .ps1 files using the system ANSI codepage, so any
#       non-ASCII text would be mis-decoded (and may even break parsing).
#
# Usage (PowerShell):
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
#   .\install.ps1
#   .\install.ps1 -InstallDir D:\Apps\GTClient -ConfigDir D:\Config\GTClient
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\GTClient",
    [string]$ConfigDir  = "$env:APPDATA\GTClient",
    [string]$SourceDir  = "",
    [switch]$NoConfig,
    [switch]$NoShortcut
)

$ErrorActionPreference = 'Stop'
$AppName = 'gtclient'
# Directory name used before the rename; only used to migrate existing config.
$LegacyConfigDir = "$env:APPDATA\GreenTrackerClient"

if (-not $SourceDir) {
    # packaging\windows\install.ps1 -> repo root
    $SourceDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
}
if (-not (Test-Path (Join-Path $SourceDir 'main.py'))) {
    throw "main.py not found under $SourceDir - pass -SourceDir to point at the source tree"
}

function Write-Step($msg) { Write-Host "==> $msg" -ForegroundColor Green }

# ---------------------------------------------------------------- Python
$pythonExe = $null
$pythonArgs = @()
foreach ($candidate in @('py -3.12', 'py -3.11', 'py -3.10', 'python3.12', 'python3.11', 'python3.10', 'python', 'python3')) {
    $name, $version = $candidate.Split(' ', 2)
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    $prefix = @()
    if ($version) { $prefix = @($version) }
    try {
        $probeArgs = @($prefix) + @('-c', "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 12) and sys.maxsize > 2**32 else 1)")
        & $cmd.Source @probeArgs 2>$null
    } catch { continue }
    if ($LASTEXITCODE -eq 0) {
        $pythonExe = $cmd.Source
        $pythonArgs = @($prefix)
        break
    }
}
if (-not $pythonExe) { throw "64-bit Python 3.10 to 3.12 is required for ONNX Runtime 1.17.3 (https://www.python.org/downloads/)" }
Write-Step ("Using Python: " + (@($pythonExe) + $pythonArgs -join ' '))

# ---------------------------------------------------------------- app files
Write-Step "Installing app to: $InstallDir"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$exclude = @('.git', 'tests', 'doc', 'dist', 'build', '.pytest_cache',
             '.venv', '.cache', '__pycache__', '.env')
Get-ChildItem -Path $SourceDir -Force | Where-Object { $exclude -notcontains $_.Name } |
    ForEach-Object {
        Copy-Item -Path $_.FullName -Destination $InstallDir -Recurse -Force
    }

# ---------------------------------------------------------------- virtualenv
Write-Step "Creating virtual environment and installing dependencies"
$venvArgs = @($pythonArgs) + @('-m', 'venv', (Join-Path $InstallDir '.venv'))
& $pythonExe @venvArgs
if ($LASTEXITCODE -ne 0) { throw 'Creating the virtual environment failed' }
$venvPython = Join-Path $InstallDir '.venv\Scripts\python.exe'
& $venvPython -m pip install --upgrade pip -q
& $venvPython -m pip install -r (Join-Path $InstallDir 'requirements.txt') -q
if ($LASTEXITCODE -ne 0) { throw 'Installing GTClient dependencies failed' }

# ---------------------------------------------------------------- launcher
$launcher = Join-Path $InstallDir "$AppName.cmd"
@"
@echo off
setlocal
set "APP_DIR=$InstallDir"
if not defined GREEN_TRACKER_CONFIG_DIR set "GREEN_TRACKER_CONFIG_DIR=$ConfigDir"
if not exist "%GREEN_TRACKER_CONFIG_DIR%\.env" (
    if exist "%APP_DIR%\packaging\common\prepare_config.py" (
        python "%APP_DIR%\packaging\common\prepare_config.py" "%GREEN_TRACKER_CONFIG_DIR%"
    )
)
if not exist "%GREEN_TRACKER_CONFIG_DIR%" mkdir "%GREEN_TRACKER_CONFIG_DIR%"
cd /d "%GREEN_TRACKER_CONFIG_DIR%"
"%APP_DIR%\.venv\Scripts\python.exe" "%APP_DIR%\main.py" %*
"@ | Set-Content -Path $launcher -Encoding ASCII
Write-Step "Launcher: $launcher"

# ---------------------------------------------------------------- config
if (-not $NoConfig) {
    # Upgrade path: carry over config written before the rename.
    if ((Test-Path $LegacyConfigDir) -and -not (Test-Path $ConfigDir)) {
        Copy-Item -Path $LegacyConfigDir -Destination $ConfigDir -Recurse -Force
        Write-Step "Migrated legacy config: $LegacyConfigDir -> $ConfigDir"
    }
    Write-Step "Writing config template: $ConfigDir"
    $cfgArgs = @($pythonArgs) + @((Join-Path $InstallDir 'packaging\common\prepare_config.py'), $ConfigDir)
    & $pythonExe @cfgArgs
}

# ---------------------------------------------------------------- shortcuts
if (-not $NoShortcut) {
    $ws = New-Object -ComObject WScript.Shell
    $startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\GTClient'
    New-Item -ItemType Directory -Force -Path $startMenu | Out-Null

    foreach ($dir in @($startMenu, $ws.SpecialFolders('Desktop'))) {
        if (-not $dir) { continue }
        $shortcut = $ws.CreateShortcut((Join-Path $dir 'GTClient.lnk'))
        $shortcut.TargetPath = $launcher
        $shortcut.WorkingDirectory = $ConfigDir
        $shortcut.Description = 'GTClient - environment and agriculture data acquisition / remote device control'
        $shortcut.Save()
    }
    Write-Step "Start menu and desktop shortcuts created"
}

Write-Host ""
Write-Host "Install complete." -ForegroundColor Green
Write-Host "  App dir:     $InstallDir"
Write-Host "  Launcher:    $launcher"
Write-Host "  Config file: $ConfigDir\.env"
Write-Host "  Cmd policy:  $ConfigDir\command_policy.json"
Write-Host "Fill in .env, then start from the Start menu. Reinstall/upgrade keeps your config."
